"""Solve the same voxel hex mesh with CalculiX (C3D8, per-element moduli) for cross-checks.

`run_ccx(E, F, fixed, nu, h, active=None)` writes the grid as C3D8 elements with one material per
distinct element modulus, fixes all three dofs of the nodes the solver fixes (the caller's `fixed`
plus the nodes `trabec.fem.operator.solver_fixed_nodes` adds for `active` and E <= 0 cells, so it
builds the same system as `trabec.fem.solve.solve(..., active=active)`), applies the nodal loads
`F` (3, nx+1, ny+1, nz+1), runs a linear static step and returns the nodal displacements in the
same layout. C3D8 is the fully integrated trilinear brick, i.e. the element `trabec.fem.element`
builds.

ccx is found through $CCX (must run as is), then `ccx` on PATH, then the user-prefix install made by
tools/install_calculix.sh ($CALCULIX_PREFIX, default ~/.local/opt/calculix).

The reference must fail loudly rather than be silently wrong (a truncated number in the .dat still
parses as a float, and a .inp missing a *CLOAD line runs with exit 0 on a different load). So the
.inp is read back and its *CLOAD block compared with what was written, ccx must exit 0 and print
its normal-termination marker, and the .dat is parsed strictly: one displacement block, exactly one
line per node, each with three complete numbers in ccx's `1p,e13.6` print. Any mismatch raises
`CcxOutputError`. Its message names the ccx version that ran (`ccx -v`) and says the checks expect
ccx 2.21's format and termination marker (`CCX_FORMAT_VERSION`), which another version may have
changed: tools/install_calculix.sh does not pin the version;
a failed write (disk full, over quota) raises OSError naming the file. Work files go to a private
temporary directory, inside `workdir` if the caller passes one (to keep off a full /tmp).
ccx prints 7 significant digits, so the reference itself is rounded to ~5e-7 relative per value.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import torch

from trabec.fem.element import LOCAL_OFFSETS, hex8_ke
from trabec.fem.operator import refuse_dropped_loads, solver_fixed_nodes

# CalculiX C3D8 node order (bottom face counter-clockwise, then top) as trabec local nodes
# a = ix + 2*iy + 4*iz.
CCX_C3D8_ORDER = (0, 1, 3, 2, 4, 5, 7, 6)
_PER_LINE = 16  # ids per line in *NSET / *ELSET
# ccx's E-format, complete (a cut number does not match). Fortran drops the E for a three-digit
# exponent (1.234567-100), so that form is accepted too.
_NUM = r"[-+]?\d\.\d{6}(?:E[-+]\d{2}|[-+]\d{3})"
_DISP_LINE = re.compile(rf"^\s*(\d+)\s+({_NUM})\s+({_NUM})\s+({_NUM})\s*$")
FINISHED = "Job finished"  # ccx's normal-termination line on stdout
CCX_FORMAT_VERSION = "2.21"  # the ccx whose .dat format and stdout marker the checks expect


class CcxOutputError(RuntimeError):
    """A CalculiX input or output file is not what was written or expected."""


def _number(text: str) -> float:
    """A `_NUM` match as a float (puts back the E Fortran drops for a three-digit exponent)."""
    return float(text if "E" in text else f"{text[:-4]}E{text[-4:]}")


def ccx_version(exe: str, env: dict[str, str]) -> str:
    """The version `ccx -v` reports (it exits non-zero), or "unknown"."""
    try:
        proc = subprocess.run([exe, "-v"], env=env, capture_output=True, text=True, check=False)
    except OSError:
        return "unknown"
    m = re.search(r"Version\s+(\S+)", (proc.stdout or "") + (proc.stderr or ""))
    return m[1] if m else "unknown"


def _format_note(version: str | None) -> str:
    ran = f"ccx {version}" if version else "ccx (version not given)"
    return (
        f" [{ran}; these checks expect ccx {CCX_FORMAT_VERSION}'s output, and a different ccx"
        " version may have changed the output format]"
    )


def missing_ccx_reason() -> str | None:
    """Why ccx cannot be used, or None when `find_ccx` finds it."""
    if given := os.environ.get("CCX"):
        return None if shutil.which(given) else f"$CCX={given!r} is not an executable"
    if find_ccx() is None:
        return "ccx not found: run tools/install_calculix.sh or set $CCX"
    return None


def find_ccx() -> tuple[str, dict[str, str]] | None:
    """(executable, environment) for running ccx, or None (see `missing_ccx_reason`)."""
    env = dict(os.environ)
    env.setdefault("OMP_NUM_THREADS", "1")
    if given := os.environ.get("CCX"):
        exe = shutil.which(given)
        return (exe, env) if exe else None
    if exe := shutil.which("ccx"):
        return exe, env
    prefix = Path(os.environ.get("CALCULIX_PREFIX", Path.home() / ".local/opt/calculix"))
    exe = prefix / "usr/bin/ccx"
    if not exe.is_file():
        return None
    lib = prefix / "usr/lib/x86_64-linux-gnu"
    paths = [str(lib), str(lib / "lapack"), str(lib / "blas")]
    if old := env.get("LD_LIBRARY_PATH"):
        paths.append(old)
    env["LD_LIBRARY_PATH"] = ":".join(paths)
    return str(exe), env


def _id_lines(ids: np.ndarray) -> list[str]:
    chunks = (ids[s : s + _PER_LINE] for s in range(0, len(ids), _PER_LINE))
    return [", ".join(str(i) for i in chunk) for chunk in chunks]


def _write_checked(path: Path, text: str) -> None:
    """Write `text` and read it back; raise if the write fails or the file differs."""
    try:
        path.write_text(text)
        back = path.read_text()
    except OSError as err:
        raise OSError(
            err.errno, f"could not write {path} (disk full or over quota?): {err.strerror}"
        ) from err
    if back != text:
        raise CcxOutputError(f"{path}: read back {len(back)} characters, wrote {len(text)}")


def write_inp(
    path: Path, E: torch.Tensor, F: torch.Tensor, fixed: torch.Tensor, nu: float, h: float
) -> list[str]:
    """Write the ccx input and return its *CLOAD lines, after checking them in the file.

    Loads on `fixed` nodes are not written: they are support reactions (`run_ccx` refuses loads
    on nodes the solver fixes for the caller before getting here).
    """
    nx, ny, nz = E.shape
    nshape = (nx + 1, ny + 1, nz + 1)
    if tuple(F.shape) != (3, *nshape) or tuple(fixed.shape) != nshape:
        raise ValueError(f"F must be (3, {nshape}) and fixed {nshape}")
    E_np = E.detach().cpu().double().numpy()
    F_np = F.detach().cpu().double().numpy()
    fixed_np = fixed.detach().cpu().numpy().astype(bool)

    # Node and element ids are 1 + the C-order flat index of (i, j, k), matching np.ravel.
    def node_id(i: int, j: int, k: int) -> int:
        return 1 + int(np.ravel_multi_index((i, j, k), nshape))

    out = ["*HEADING", "trabec same-mesh check", "*NODE, NSET=NALL"]
    for n, (i, j, k) in enumerate(np.ndindex(*nshape)):
        out.append(f"{n + 1}, {float(i * h)!r}, {float(j * h)!r}, {float(k * h)!r}")

    # E = 0 cells (inactive ones) carry nothing and ccx refuses a zero modulus: not written.
    # The nodes only they touch are fixed by the solver's rule (stiffless), so u = 0 there too.
    stiff = E_np.ravel() > 0
    out.append("*ELEMENT, TYPE=C3D8, ELSET=EALL")
    offsets = [LOCAL_OFFSETS[a] for a in CCX_C3D8_ORDER]
    for e, (i, j, k) in enumerate(np.ndindex(nx, ny, nz)):
        if not stiff[e]:
            continue
        nodes = [node_id(i + dx, j + dy, k + dz) for dx, dy, dz in offsets]
        out.append(f"{e + 1}, " + ", ".join(str(n) for n in nodes))

    moduli, which = np.unique(E_np.ravel(), return_inverse=True)
    for m, modulus in enumerate(moduli):
        if not modulus > 0:
            continue
        out.append(f"*ELSET, ELSET=M{m}")
        out += _id_lines(np.flatnonzero(which == m) + 1)
        out += [f"*MATERIAL, NAME=M{m}", "*ELASTIC", f"{float(modulus)!r}, {nu!r}"]
        out.append(f"*SOLID SECTION, ELSET=M{m}, MATERIAL=M{m}")

    fixed_ids = np.flatnonzero(fixed_np.ravel()) + 1
    if len(fixed_ids):
        out.append("*NSET, NSET=NFIX")
        out += _id_lines(fixed_ids)
        out += ["*BOUNDARY", "NFIX, 1, 3"]

    cloads = [
        f"{flat + 1}, {c + 1}, {float(F_np[c].ravel()[flat])!r}"
        for c in range(3)
        for flat in np.flatnonzero((F_np[c] != 0).ravel() & ~fixed_np.ravel())
    ]
    out += ["*STEP", "*STATIC", "*CLOAD", *cloads]
    out += ["*NODE PRINT, NSET=NALL", "U", "*END STEP", ""]
    _write_checked(path, "\n".join(out))
    verify_inp(path, cloads)
    return cloads


def verify_inp(path: Path, cloads: list[str]) -> None:
    """Raise `CcxOutputError` unless the file's *CLOAD block is exactly `cloads`, in order."""
    lines = path.read_text().splitlines()
    if lines.count("*CLOAD") != 1:
        raise CcxOutputError(f"{path}: expected one *CLOAD block, found {lines.count('*CLOAD')}")
    start = lines.index("*CLOAD") + 1
    stop = next((i for i in range(start, len(lines)) if lines[i].startswith("*")), len(lines))
    found = lines[start:stop]
    if found != cloads:
        raise CcxOutputError(
            f"{path}: *CLOAD block has {len(found)} line(s), {len(cloads)} were written"
            + ("" if len(found) != len(cloads) else " (contents differ)")
        )


def read_dat_displacements(
    path: Path, nshape: tuple[int, int, int], version: str | None = None
) -> torch.Tensor:
    """Nodal displacements (3, *nshape) from the `*NODE PRINT ... U` block of a .dat file.

    Strict: one displacement block, exactly one well-formed line per node, nothing after it;
    anything else raises `CcxOutputError`, naming `version` (of the ccx that wrote the file).
    """

    def fail(message: str) -> CcxOutputError:
        return CcxOutputError(message + _format_note(version))

    n_nodes = int(np.prod(nshape))
    lines = path.read_text().splitlines()
    heads = [i for i, line in enumerate(lines) if line.strip().startswith("displacements")]
    if len(heads) != 1:
        raise fail(f"{path}: expected one displacement block, found {len(heads)}")
    u = np.zeros((n_nodes, 3))
    seen = np.zeros(n_nodes, dtype=bool)
    rows, end = 0, len(lines)
    for k in range(heads[0] + 1, len(lines)):
        line = lines[k]
        if not line.strip():
            if rows:
                end = k
                break
            continue
        m = _DISP_LINE.match(line)
        if m is None:
            raise fail(f"{path}:{k + 1}: malformed displacement line {line!r}")
        node = int(m[1]) - 1
        if not 0 <= node < n_nodes or seen[node]:
            raise fail(f"{path}:{k + 1}: unexpected or repeated node {node + 1}")
        seen[node] = True
        u[node] = [_number(m[2]), _number(m[3]), _number(m[4])]
        rows += 1
    if rows != n_nodes:
        raise fail(f"{path}: {rows} displacement line(s) for {n_nodes} nodes")
    if any(line.strip() for line in lines[end:]):
        raise fail(f"{path}: unexpected content after the displacement block")
    return torch.from_numpy(u.T.reshape(3, *nshape).copy())


@contextlib.contextmanager
def _work_dir(workdir: str | Path | None):
    """A private temporary directory, inside `workdir` if given; removed afterwards."""
    if workdir is not None:
        Path(workdir).mkdir(parents=True, exist_ok=True)
    try:
        tmp = tempfile.TemporaryDirectory(prefix="trabec-ccx-", dir=workdir)
    except OSError as err:
        where = workdir or tempfile.gettempdir()
        raise OSError(err.errno, f"could not create a ccx work dir in {where}: {err}") from err
    with tmp as path:
        yield Path(path)


def run_ccx(
    E: torch.Tensor,
    F: torch.Tensor,
    fixed: torch.Tensor,
    nu: float,
    h: float,
    active: torch.Tensor | None = None,
    workdir: str | Path | None = None,
) -> torch.Tensor:
    """CalculiX nodal displacements (3, nx+1, ny+1, nz+1), float64 on the CPU.

    `fixed` and `active` are those of `solve`; the nodes fixed are the solver's, and a load on a
    node the solver fixes for the caller raises ValueError, as in `solve` (module docstring).
    """
    E = E.detach().cpu().double()
    active = None if active is None else active.detach().cpu()
    fixed, added = solver_fixed_nodes(E, hex8_ke(nu), h, fixed.detach().cpu(), active)
    refuse_dropped_loads(F.detach().cpu()[None], added)
    found = find_ccx()
    if found is None:
        raise FileNotFoundError(missing_ccx_reason())
    exe, env = found
    version = ccx_version(exe, env)  # named in every error below
    nshape = tuple(s + 1 for s in E.shape)
    with _work_dir(workdir) as work:
        write_inp(work / "job.inp", E, F, fixed, nu, h)
        proc = subprocess.run(
            [exe, "-i", "job"], cwd=work, env=env, capture_output=True, text=True, check=False
        )
        dat = work / "job.dat"
        finished = any(line.strip() == FINISHED for line in proc.stdout.splitlines())
        if proc.returncode != 0 or not finished or not dat.is_file():
            tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-20:])
            raise CcxOutputError(
                f"ccx failed (exit {proc.returncode}, finished={finished}) in {work}"
                f"{_format_note(version)}:\n{tail}"
            )
        return read_dat_displacements(dat, nshape, version)
