"""A tiny CPU ensemble that predicts the robust sensitivity, and its learning curve (P0.5, Task 9).

The spec's P0.5 exit asks for a small surrogate trained on about 50 trajectories, judged by its
cosine and its disagreement-error rank correlation on the states it drives itself. The numbers
set P1's data budget and architecture; they are a data-efficiency trend, not P1's model.

Target: dJ/drho / |J| of one fixed `RunSettings` family (`trabec.surrogate.data`), predicted
directly. P1's state-field head (spec, "surrogate") is too heavy for the CPU here, so this is a
trend measurement only.

Inputs: the physical density and the static fields of `data.input_fields` (masks, distances to
supports and loads, volume fraction); the model is fully convolutional (or spectral), so one
model runs on any grid. Two architectures:

* "patch_cnn": dilated 3x3x3 convolutions (dilations 1, 2, 4, 1: a 17-cell receptive field), a
  local patch model;
* "fno_lite": a small Fourier neural operator (lift, 3 spectral + pointwise layers with the
  lowest `modes` frequencies per axis, project), zero-padded on the high side so the
  non-periodic box is not wrapped.

Loss, over design cells per state: (1 - cos(p, t)) + |p - t|^2 / |t|^2, i.e. the direction (the
spec's sensitivity-direction loss) plus the relative error. Targets are divided by one
dataset scale (their rms over design cells of the training states), kept with the ensemble.

Members differ by their initialisation and data order (seed). Validation holds out whole
trajectories, never steps of a training trajectory, chosen by key hash (`split_validation`).
The training budget is a fixed number of gradient steps, the same for every trajectory count,
and the validation set selects nothing (no early stopping, no best epoch), so the reported
learning-curve points are not tuned on the set they are reported on.

`TinyEnsemble` implements `Evaluator`: the mean of the members on the design cells (0 elsewhere),
times |J| of the last FEM anchor (`on_fem` or `finetune`; 1.0 before any, so that J0 = 1 and the
objective is self-consistent). Like the noisy oracle it never knows the true J: J is the
first-order estimate from the anchor, and G is NaN. info:

* "disagreement": 1 - mean pairwise cosine of the members' predictions over design cells (0 for
  one member; in [0, 2]);
* "cos_true", with the constant-field floor "cos_constant" and the centred "cos_centred" next to
  it (`trabec.surrogate.metrics`), and "truth_seconds" (diagnostics only, when a truth evaluator
  is given; the truth's time is never charged: "charge" is "surrogate");
* "verified": False, always: "converged" only lets the session run, a surrogate step never
  verifies a shape;
* "seconds": {"solve": 0, "sensitivity": inference seconds}.
"""

from __future__ import annotations

import copy
import hashlib
import math
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

import numpy as np
import torch
import torch.nn.functional as Fn
from scipy.stats import spearmanr
from torch import nn

from trabec import runtime
from trabec.problem.problem import Problem
from trabec.surrogate.data import (
    IN_CHANNELS,
    input_fields,
    load_manifest,
    load_trajectory,
    model_input,
    plain,
    sensitivity_target,
)
from trabec.surrogate.metrics import cosine_report
from trabec.topopt.optimize import Evaluation, Evaluator

ARCHS = ("patch_cnn", "fno_lite")
FINETUNE_LR = 1e-3


class PatchCNN(nn.Module):
    def __init__(self, in_ch: int = IN_CHANNELS, width: int = 16,
                 dilations: Sequence[int] = (1, 2, 4, 1)):  # fmt: skip
        super().__init__()
        layers: list[nn.Module] = []
        c = in_ch
        for d in dilations:
            layers += [nn.Conv3d(c, width, 3, padding=d, dilation=d), nn.GELU()]
            c = width
        layers.append(nn.Conv3d(width, 1, 1))
        self.net = nn.Sequential(*layers)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class SpectralConv3d(nn.Module):
    """Pointwise product with learned weights on the lowest `modes` frequencies of each axis (the
    four sign blocks of the two full axes; the last axis is the rfft half). Grids too small for
    `modes` use the frequencies they have."""

    def __init__(self, cin: int, cout: int, modes: int):
        super().__init__()
        self.cout, self.modes = cout, modes
        scale = 1.0 / (cin * cout)
        self.w = nn.Parameter(scale * torch.randn(4, cin, cout, modes, modes, modes, 2))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        B, _, nx, ny, nz = x.shape
        xf = torch.fft.rfftn(x, dim=(-3, -2, -1))
        m = self.modes
        mx, my, mz = min(m, nx // 2), min(m, ny // 2), min(m, nz // 2 + 1)
        w = torch.view_as_complex(self.w)[..., :mx, :my, :mz]
        out = torch.zeros(B, self.cout, nx, ny, nz // 2 + 1, dtype=xf.dtype, device=x.device)

        def mul(a: torch.Tensor, wi: torch.Tensor) -> torch.Tensor:
            return torch.einsum("bixyz,ioxyz->boxyz", a, wi)

        out[:, :, :mx, :my, :mz] = mul(xf[:, :, :mx, :my, :mz], w[0])
        out[:, :, -mx:, :my, :mz] = mul(xf[:, :, -mx:, :my, :mz], w[1])
        out[:, :, :mx, -my:, :mz] = mul(xf[:, :, :mx, -my:, :mz], w[2])
        out[:, :, -mx:, -my:, :mz] = mul(xf[:, :, -mx:, -my:, :mz], w[3])
        return torch.fft.irfftn(out, s=(nx, ny, nz), dim=(-3, -2, -1))


class FNOLite(nn.Module):
    def __init__(self, in_ch: int = IN_CHANNELS, width: int = 12, modes: int = 4,
                 layers: int = 3, pad: int = 4):  # fmt: skip
        super().__init__()
        self.pad = pad
        self.lift = nn.Conv3d(in_ch, width, 1)
        self.spectral = nn.ModuleList(SpectralConv3d(width, width, modes) for _ in range(layers))
        self.local = nn.ModuleList(nn.Conv3d(width, width, 1) for _ in range(layers))
        self.proj = nn.Sequential(nn.Conv3d(width, 2 * width, 1), nn.GELU(),
                                  nn.Conv3d(2 * width, 1, 1))  # fmt: skip

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        nx, ny, nz = x.shape[-3:]
        p = self.pad
        h = Fn.pad(self.lift(x), (0, p, 0, p, 0, p))
        for i, (s, c) in enumerate(zip(self.spectral, self.local, strict=True)):
            h = s(h) + c(h)
            if i < len(self.spectral) - 1:
                h = Fn.gelu(h)
        return self.proj(h[..., :nx, :ny, :nz])


def build_member(arch: str, seed: int, **kwargs) -> nn.Module:
    if arch not in ARCHS:
        raise ValueError(f"arch must be one of {ARCHS}, got {arch!r}")
    torch.manual_seed(seed)
    model = PatchCNN(**kwargs) if arch == "patch_cnn" else FNOLite(**kwargs)
    return model.float().eval()


def _cosines(P: torch.Tensor, T: torch.Tensor) -> torch.Tensor:
    """Row-wise cosine of (B, N) tensors (1 where both rows are 0, 0 where one is)."""
    dot = (P * T).sum(1)
    n = P.norm(dim=1) * T.norm(dim=1)
    both0 = (P.norm(dim=1) == 0) & (T.norm(dim=1) == 0)
    cos = torch.where(n > 0, dot / n.clamp_min(1e-30), torch.zeros_like(dot))
    return torch.where(both0, torch.ones_like(cos), cos)


def loss_fn(pred: torch.Tensor, target: torch.Tensor, design: torch.Tensor) -> torch.Tensor:
    """(1 - cos) + |p - t|^2 / |t|^2 over design cells, mean over the batch; pred, target
    (B, nx, ny, nz). (A log(|p| / |t|)^2 magnitude term instead learned far slower on the
    smallest example's toy set.) Needs targets of order one: divide them by the dataset scale."""
    p, t = pred[:, design], target[:, design]
    rel = ((p - t) ** 2).sum(1) / (t * t).sum(1).clamp_min(1e-30)
    return (1.0 - _cosines(p, t) + rel).mean()


def disagreement(P: torch.Tensor) -> float:
    """1 - mean pairwise cosine of member rows P (M, N); 0 for one member."""
    M = P.shape[0]
    if M < 2:
        return 0.0
    i, j = torch.triu_indices(M, M, offset=1)
    return float(1.0 - _cosines(P[i], P[j]).mean())


def _predict(members: Sequence[nn.Module], x: torch.Tensor, t_scale: float) -> torch.Tensor:
    """(M, B, nx, ny, nz) float64 predictions of dJ/drho / |J| for inputs x (B, C, ...)."""
    with torch.no_grad():
        return torch.stack([m(x)[:, 0] for m in members]).double() * t_scale


class TinyEnsemble:
    """Evaluator from trained members (module docstring). `problem` may be None for an ensemble
    straight out of `train_tiny`; `bind` gives one for a problem (with its own copy of the
    members, so fine-tuning in one run never leaks into another)."""

    def __init__(
        self,
        members: Sequence[nn.Module],
        problem: Problem | None,
        truth: Evaluator | None = None,
        *,
        arch: str | None = None,
        arch_kwargs: dict | None = None,
        t_scale: float = 1.0,
        history: list | None = None,
        meta: dict | None = None,
    ):
        if not members:
            raise ValueError("an ensemble needs at least one member")
        if not (math.isfinite(t_scale) and t_scale > 0.0):
            raise ValueError(f"t_scale must be positive, got {t_scale}")
        self.members = list(members)
        self.arch, self.arch_kwargs = arch, dict(arch_kwargs or {})
        self.t_scale = float(t_scale)
        self.history, self.meta = list(history or []), dict(meta or {})
        self.problem, self._truth = problem, truth
        self.settings = None if problem is None else problem.settings
        self._static = None if problem is None else input_fields(problem)
        self._anchor: tuple[torch.Tensor, float] | None = None
        self._opts: list[torch.optim.Optimizer] | None = None
        self.n_anchor = 0
        self.calls = 0

    def bind(self, problem: Problem, truth: Evaluator | None = None) -> TinyEnsemble:
        return TinyEnsemble([copy.deepcopy(m) for m in self.members], problem, truth,
                            arch=self.arch, arch_kwargs=self.arch_kwargs, t_scale=self.t_scale,
                            history=self.history, meta=self.meta)  # fmt: skip

    def _members_on_design(self, rho: torch.Tensor) -> torch.Tensor:
        if self.problem is None:
            raise RuntimeError("the ensemble is not bound to a problem; use bind(problem)")
        x = model_input(rho.cpu(), self._static)
        P = _predict(self.members, x, self.t_scale)[:, 0]  # (M, nx, ny, nz)
        return P[:, self.problem.domain.design.cpu()]

    def evaluate(self, rho: torch.Tensor, iteration: int) -> Evaluation:
        t0 = time.perf_counter()
        design = self.problem.domain.design if self.problem is not None else None
        P = self._members_on_design(rho)
        mean = P.mean(0)
        scale = 1.0 if self._anchor is None else abs(self._anchor[1])
        dJ = torch.zeros(rho.shape, dtype=torch.float64)
        dJ[design.cpu()] = mean * scale
        if self._anchor is None:
            J = torch.tensor(1.0, dtype=torch.float64)
        else:
            rho_a, J_a = self._anchor
            J = J_a + (dJ * (rho.detach().cpu().double() - rho_a)).sum()
        info = {
            "converged": True,
            "charge": "surrogate",
            "verified": False,  # a surrogate step never verifies a shape (only FEM does)
            "disagreement": disagreement(P),
            "anchored": self._anchor is not None,
            "n_anchor": self.n_anchor,
        }
        t_inf = time.perf_counter() - t0
        info["inference_seconds"] = t_inf
        if self._truth is not None:
            t1 = time.perf_counter()
            truth = self._truth.evaluate(rho, iteration)
            info["truth_seconds"] = time.perf_counter() - t1
            g = truth.dJ_drho.detach().cpu().double()[design.cpu()]
            r = cosine_report(mean.numpy(), g.numpy())
            info["cos_true"] = r["cos"]
            info["cos_constant"], info["cos_centred"] = r["cos_constant"], r["cos_centred"]
            if "scales" in truth.info:
                info["scales"] = truth.info["scales"]
        info["seconds"] = {"solve": 0.0, "sensitivity": t_inf}
        self.calls += 1
        R = self.problem.basis.F.shape[0]
        G = torch.full((R, R), math.nan, dtype=torch.float64)
        return Evaluation(J=J.to(rho.dtype), dJ_drho=dJ.to(device=rho.device, dtype=rho.dtype),
                          G=G, info=info)  # fmt: skip

    def on_fem(self, rho: torch.Tensor, J: float | torch.Tensor) -> None:
        """A FEM evaluation checked `rho` with objective `J`: the new anchor of J and its scale."""
        self._anchor = (rho.detach().cpu().double().clone(), float(J))
        self.n_anchor += 1

    def finetune(self, rho: torch.Tensor, ev: Evaluation, steps: int = 3) -> None:
        """`steps` Adam steps per member on the FEM evaluation `ev` at `rho` (lr FINETUNE_LR,
        one optimiser per member kept across calls), then `on_fem(rho, ev.J)`."""
        if self.problem is None:
            raise RuntimeError("the ensemble is not bound to a problem; use bind(problem)")
        if self._opts is None:
            self._opts = [torch.optim.Adam(m.parameters(), lr=FINETUNE_LR) for m in self.members]
        x = model_input(rho.cpu(), self._static)
        t = (sensitivity_target(ev) / self.t_scale)[None]
        design = self.problem.domain.design.cpu()
        for m, opt in zip(self.members, self._opts, strict=True):
            m.train()
            for _ in range(steps):
                opt.zero_grad()
                loss_fn(m(x)[:, 0], t, design).backward()
                opt.step()
            m.eval()
        self.on_fem(rho, ev.J)

    def save(self, path: Path) -> None:
        torch.save({"arch": self.arch, "arch_kwargs": self.arch_kwargs, "t_scale": self.t_scale,
                    "members": [m.state_dict() for m in self.members],
                    "history": self.history, "meta": self.meta}, path)  # fmt: skip


def load_ensemble(path: Path, problem: Problem | None = None,
                  truth: Evaluator | None = None) -> TinyEnsemble:  # fmt: skip
    raw = torch.load(path, weights_only=True)
    members = []
    for sd in raw["members"]:
        m = build_member(raw["arch"], 0, **raw["arch_kwargs"])
        m.load_state_dict(sd)
        members.append(m.eval())
    return TinyEnsemble(members, problem, truth, arch=raw["arch"],
                        arch_kwargs=raw["arch_kwargs"], t_scale=raw["t_scale"],
                        history=raw["history"], meta=raw["meta"])  # fmt: skip


def _states(data: Path, entries: Sequence[dict]) -> list[dict]:
    """Per trajectory: model inputs (T, C, ...), targets (T, ...) and the design mask."""
    out = []
    for e in entries:
        tr = load_trajectory(data, e)
        out.append({
            "key": e["key"],
            "x": model_input(tr["rho"].float(), tr["static"]),
            "t": tr["target"].float(),
            "design": tr["design"].bool(),
        })  # fmt: skip
    return out


def _spearman(dis: Sequence[float], err: Sequence[float]) -> tuple[float | None, str]:
    """(Spearman of disagreement against error, "ok") or (None, why it is undefined)."""
    if len(err) < 2:
        return None, "undefined: fewer than two states"
    if np.ptp(dis) == 0:
        return None, "undefined: the disagreement is constant (one member or identical members)"
    if np.ptp(err) == 0:
        return None, "undefined: the error is constant"
    return float(spearmanr(dis, err).statistic), "ok"


def score_states(members: Sequence[nn.Module], t_scale: float, states: Sequence[dict]) -> dict:
    """Ensemble-mean cosine with the target and member disagreement on every state, their medians
    and the Spearman rank correlation of disagreement with the error 1 - cos, pooled over all
    states (as the decision reads it) and, as a diagnostic, the median of the per-trajectory
    values. Every cosine median comes with the constant-field floor and the centred cosine
    (`trabec.surrogate.metrics`). An undefined Spearman is None with the reason in
    "spearman_status" (a stop check counts it as failing, `spec_stop_check`)."""
    cos, flat, centred, dis, per_traj = [], [], [], [], []
    for s in states:
        P = _predict(members, s["x"], t_scale)  # (M, T, ...)
        d = s["design"]
        c_t, e_t = [], []
        for k in range(P.shape[1]):
            Pk = P[:, k][:, d]
            r = cosine_report(Pk.mean(0).numpy(), s["t"][k][d].double().numpy())
            cos.append(r["cos"])
            flat.append(r["cos_constant"])
            centred.append(r["cos_centred"])
            dis.append(disagreement(Pk))
            c_t.append(dis[-1])
            e_t.append(1.0 - r["cos"])
        per_traj.append(_spearman(c_t, e_t)[0])
    err = [1.0 - c for c in cos]
    rho_s, status = _spearman(dis, err)
    defined = [v for v in per_traj if v is not None]
    return {"n_states": len(cos), "cos_median": float(np.median(cos)),
            "one_minus_cos_median": float(np.median(err)),
            "cos_constant_median": float(np.median(flat)),
            "cos_centred_median": float(np.median(centred)),
            "disagreement_median": float(np.median(dis)),
            "spearman": rho_s, "spearman_status": status,
            "spearman_per_trajectory_median": float(np.median(defined)) if defined else None,
            }  # fmt: skip


def spec_stop_check(cos_median: float, cos_required: float, spearman: float | None,
                    spearman_min: float = 0.5) -> dict:  # fmt: skip
    """The spec's P0.5 stop rule: stop if the cosine median is below `cos_required` (cos*) or
    the disagreement-error Spearman is below `spearman_min`. A missing or non-finite Spearman
    fails (recorded as "undefined"), so an undefined signal never passes silently."""
    reasons = []
    if not (math.isfinite(cos_median) and cos_median >= cos_required):
        reasons.append(f"cosine median {cos_median} < cos* {cos_required}")
    if spearman is None or not math.isfinite(spearman):
        reasons.append("spearman undefined")
    elif spearman < spearman_min:
        reasons.append(f"spearman {spearman} < {spearman_min}")
    ok = spearman is not None and math.isfinite(spearman)
    return {"stop": bool(reasons), "reasons": reasons,
            "spearman": spearman if ok else "undefined"}  # fmt: skip


def split_validation(entries: Sequence[dict], val_traj: int) -> tuple[list[dict], list[dict]]:
    """(the rest in manifest order, validation): validation is the `val_traj` entries with the
    smallest sha256 of their key, so it does not depend on how the list is ordered."""
    ranked = sorted(entries, key=lambda e: hashlib.sha256(e["key"].encode()).hexdigest())
    val_keys = {e["key"] for e in ranked[:val_traj]}
    return [e for e in entries if e["key"] not in val_keys], ranked[:val_traj]


def train_tiny(
    data: Path,
    *,
    n_traj: int,
    arch: Literal["patch_cnn", "fno_lite"],
    members: int = 3,
    seed: int = 0,
    max_minutes: float = 30.0,
    steps: int = 2000,
    val_traj: int = 4,
    batch: int = 4,
    lr: float = 3e-3,
    eval_every: int = 0,
    arch_kwargs: dict | None = None,
) -> TinyEnsemble:
    """Train `members` models of `arch` for exactly `steps` gradient steps each (the same budget
    for every `n_traj`; batches of `batch` states of one trajectory, epochs reshuffled) on the
    first `n_traj` non-validation trajectories of the manifest. Validation is `split_validation`
    (`val_traj` trajectories, the same for every `n_traj`).

    No selection: the members after the last step are returned (unbound, see
    `TinyEnsemble.bind`), and their validation score (`meta["val"]`) is the reported point; the
    validation set never chooses an epoch or stops training. `history` holds validation rows at
    step 0, every `eval_every` steps (0: none in between) and at the end, for monitoring only.
    `max_minutes` is a runaway guard: a run past it stops early with `meta["stopped_by"] ==
    "max_minutes"`, and such a point must not enter a learning curve (wall time is recorded, it
    is never the budget)."""
    if members < 1 or n_traj < 1 or val_traj < 1 or steps < 1:
        raise ValueError("members, n_traj, val_traj and steps must be >= 1")
    record = plain(runtime.record())
    entries = load_manifest(data)["trajectories"]
    if n_traj + val_traj > len(entries):
        raise ValueError(f"{data}: {len(entries)} trajectories, need n_traj + val_traj = "
                         f"{n_traj + val_traj}")  # fmt: skip
    rest, val_e = split_validation(entries, val_traj)
    train_e = rest[:n_traj]
    train, val = _states(data, train_e), _states(data, val_e)
    sq = torch.cat([(s["t"][:, s["design"]].double() ** 2).flatten() for s in train])
    t_scale = float(sq.mean().sqrt())
    if not t_scale > 0.0:
        raise ValueError("the training targets are all zero")
    kw = dict(arch_kwargs or {})
    models = [build_member(arch, seed * 1000 + i, **kw) for i in range(members)]
    opts = [torch.optim.Adam(m.parameters(), lr=lr) for m in models]
    rngs = [np.random.default_rng([seed, i]) for i in range(members)]

    def batches(rng: np.random.Generator):
        while True:  # one epoch per pass, reshuffled
            todo = []
            for ti in range(len(train)):
                order = torch.from_numpy(rng.permutation(train[ti]["x"].shape[0]))
                todo += [(ti, b) for b in order.split(batch)]
            for j in rng.permutation(len(todo)):
                yield todo[j]

    streams = [batches(r) for r in rngs]
    t0 = time.perf_counter()
    history = [{"step": 0, "train_loss": None, "seconds": 0.0,
                **score_states(models, t_scale, val)}]  # fmt: skip
    stopped_by, done, losses = "steps", 0, []
    limit = 60.0 * max_minutes
    while done < steps and stopped_by == "steps":
        chunk = steps - done if eval_every <= 0 else min(eval_every, steps - done)
        for m, opt, stream in zip(models, opts, streams, strict=True):
            m.train()
            for _ in range(chunk):
                if time.perf_counter() - t0 > limit:
                    stopped_by = "max_minutes"
                    break
                ti, b = next(stream)
                s = train[ti]
                opt.zero_grad()
                loss = loss_fn(m(s["x"][b])[:, 0], s["t"][b] / t_scale, s["design"])
                loss.backward()
                opt.step()
                losses.append(float(loss.detach()))
            m.eval()
        done += chunk
        elapsed = time.perf_counter() - t0
        loss = float(np.mean(losses)) if losses else None
        history.append({"step": done, "train_loss": loss, "seconds": elapsed,
                        **score_states(models, t_scale, val)})  # fmt: skip
        losses = []
        if done < steps and elapsed > limit:
            stopped_by = "max_minutes"
    meta = {
        "arch": arch, "n_traj": n_traj, "members": members, "seed": seed,
        "steps": done if stopped_by == "steps" else None,  # members may differ when cut
        "steps_planned": steps, "batch": batch, "lr": lr,
        "train_keys": [e["key"] for e in train_e], "val_keys": [e["key"] for e in val_e],
        "train_sha256": [e["sha256"] for e in train_e],
        "val_sha256": [e["sha256"] for e in val_e],
        "val": history[-1], "val_one_minus_cos": history[-1]["one_minus_cos_median"],
        "stopped_by": stopped_by, "seconds": time.perf_counter() - t0, "runtime": record,
    }  # fmt: skip
    return TinyEnsemble(models, None, arch=arch, arch_kwargs=kw, t_scale=t_scale,
                        history=history, meta=meta)  # fmt: skip


def fit_learning_curve(n: Sequence[int], one_minus_cos: Sequence[float]) -> tuple[float, float]:
    """(a, alpha) of 1 - cos = a * n ** -alpha, least squares in log-log."""
    if len(n) != len(one_minus_cos) or len(set(n)) < 2:
        raise ValueError("need at least two distinct n with one value each")
    x, y = np.asarray(n, dtype=float), np.asarray(one_minus_cos, dtype=float)
    if (x <= 0).any() or (y <= 0).any() or not np.isfinite(y).all():
        raise ValueError("n and 1 - cos must be positive and finite")
    slope, intercept = np.polyfit(np.log(x), np.log(y), 1)
    return float(math.exp(intercept)), float(-slope)


def trajectories_needed(a: float, alpha: float, cos_required: float) -> float:
    """n with a * n ** -alpha = 1 - cos_required (inf if the curve does not fall, alpha <= 0)."""
    gap = 1.0 - cos_required
    if not (a > 0.0 and gap > 0.0):
        raise ValueError(f"need a > 0 and cos_required < 1, got a={a}, cos={cos_required}")
    if alpha <= 0.0:
        return math.inf
    return (a / gap) ** (1.0 / alpha)
