"""An agent picks the physics of a described part and drafts its scene (`trabec.scene/1`).

`draft_scene` sends the description, the format's JSON Schema (built from the code's own
constants) and two sample scenes read at run time to an agent, and accepts its answer only when
the engine's loader builds it; a refusal goes back with the error, up to `max_attempts` times.
The answer is one YAML document: a scene plus `reason`, one line on why this physics, which is
taken out and kept as the file's first comment. A draft always says `provenance.author: agent`
and never carries a `confirmation`: a person confirms it before it runs. It lists what the agent
assumed, and the engine adds the grid and every region with its role and dimensions (lines
starting with `ENGINE`), so no size goes unlisted.

`run_agent` picks who answers: the Claude API (`trabec.agent.api`) when a key is set, else the
headless Claude Code (`run_claude`). `trabec.agent.edit` changes an existing scene with the same
parts: the runners, the refuse-and-retry loop (`ask_until_accepted`) and the checks of an answer.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from trabec.agent.heat import HeatCheck
from trabec.problem.scene import SceneBuild, SceneError, build_scene, parse_yaml
from trabec.problem.scene_schema import PHYSICS, scene_json_schema

__all__ = ["DraftError", "DraftResult", "draft_scene", "run_agent", "run_claude"]

DEFAULT_MODEL = "claude-opus-5-5"
TIMEOUT_S = 600.0
MAX_CELLS = 200_000  # a draft is a first look, and a slip in h_mm must not fill the memory
ENGINE = "[engine] "  # starts every line the engine adds to `assumed`
PHOTO_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
SCENE_DIRS = (Path(__file__).resolve().parents[3] / "problems" / "scenes",
              Path("problems/scenes"))  # fmt: skip
# when to pick each physics; a test keeps the keys equal to PHYSICS
PHYSICS_WHEN = {
    "elasticity": "the part only carries force or moment; heat is not part of the question",
    "conduction": "the part only moves heat from a source to a cooled place; no load matters",
    "thermoelastic": "the part carries a load and is heated too, so expansion adds to the stress",
}
RUNNERS = ("api", "claude-code")  # TRABEC_AGENT_RUNNER
KEY_VAR = "ANTHROPIC_API_KEY"
Runner = Callable[[str, Path | None], str]
SYSTEM = "You write scene files for a topology-optimisation engine. Answer with one YAML document."


class DraftError(RuntimeError):
    """No draft: the agent could not be run, or every attempt was refused (`errors`, in order)."""

    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = errors or []


@dataclass(frozen=True)
class DraftResult:
    yaml_text: str  # a scene the loader accepts, author agent, no confirmation block
    physics: str  # one of PHYSICS
    reason: str  # one line: why this physics
    assumed: list[str]  # every assumed value
    attempts: int  # 1..max_attempts


# what every answer must keep to, drafted or edited
FORMAT_RULES = f"""\
- Follow the JSON Schema and the conventions in its description exactly; no other keys.
- No YAML anchors or aliases.
- Never write a `confirmation` block: only a person confirms a scene.
- `provenance.author` is agent. Never start an entry of `provenance.assumed` with
  "{ENGINE.strip()}": the engine adds the grid and the regions itself.
- Write numbers with a decimal point also before an exponent (2.4e-5, not 24e-6)."""


def sample_scenes() -> dict[str, str]:
    """The smallest sample scene of each physics, by physics, smallest first."""
    folder = next((p for p in SCENE_DIRS if p.is_dir()), None)
    if folder is None:
        raise DraftError("no sample scenes found (problems/scenes/); run from the repository")
    out: dict[str, str] = {}
    for path in sorted(folder.glob("*.yaml"), key=lambda p: (p.stat().st_size, p.name)):
        text = path.read_text(encoding="utf-8")
        raw = yaml.safe_load(text)
        if raw["geometry"]["source"]["kind"] != "mesh":
            out.setdefault(raw["physics"][0], text)
    return out


def example_scenes() -> list[str]:
    """The two smallest sample scenes of different physics, as format examples."""
    return list(sample_scenes().values())[:2]


def physics_guide() -> str:
    return "\n".join(f"- {k}: {v}" for k, v in PHYSICS_WHEN.items())


def schema_text() -> str:
    """The scene's JSON Schema without `confirmation`, which only a person writes."""
    schema = scene_json_schema()
    del schema["properties"]["confirmation"]
    return json.dumps(schema, ensure_ascii=False)


def _prompt(description: str, photo: Path | None) -> str:
    samples = "\n".join(f"<example>\n{text}</example>" for text in example_scenes())
    seen = "\nA photo of the part or its place is attached; read it first.\n" if photo else ""
    return f"""Draft a scene for the part described below: choose the physics, then the geometry,
regions, roles, supports, loads, cases, material and constraint.

<description>
{description}
</description>
{seen}
Physics (choose exactly one):
{physics_guide()}

Rules:
- Answer with the YAML document only. Besides the schema's keys give a top-level `reason`: one
  line, in the description's language, on why this physics.
{FORMAT_RULES}
- `provenance.assumed` lists, in the description's language, every value the description did not
  state: sizes, positions, loads, temperatures, material, limits.
- The geometry source is a box or primitives, not a mesh. The design space must leave the
  optimiser room: a bounding envelope, not the finished part.
- Choose h_mm for 5,000 to 60,000 cells, at least 3 cells through every named region that is not
  a face, and sizes that are multiples of h_mm. More than {MAX_CELLS} cells is refused.
- Loads and supports sit on cells that are keep_solid. A mass in kg weighs 9.81 N per kg.

<schema>
{schema_text()}
</schema>

Examples of the format (their physics and values are not hints for this part):
{samples}
"""


def _document(answer: str) -> dict:
    """The YAML mapping in an answer, with or without a code fence around it."""
    fenced = re.search(r"^```[a-z]*\n(.*?)^```", answer, re.S | re.M)
    text = fenced.group(1) if fenced else answer
    for event in yaml.parse(text, Loader=yaml.SafeLoader):  # before any node is constructed
        if getattr(event, "anchor", None) is not None:  # an alias has its anchor's name too
            line = event.start_mark.line + 1
            raise SceneError("answer", f"line {line}: YAML anchors and aliases are not allowed")
    raw = parse_yaml(text)
    if not isinstance(raw, dict):
        raise SceneError("answer", "expected one YAML mapping (the scene)")
    return raw


def _engine_lines(build: SceneBuild, raw: dict) -> list[str]:
    """The grid and every region of a built scene, each as a line of `assumed`."""

    def flow(v: object) -> str:
        return json.dumps(v, ensure_ascii=False).replace('"', "")

    def mm(v) -> str:
        return " x ".join(f"{float(x):g}" for x in v)

    domain, geometry = build.problem.domain, raw["geometry"]
    h, origin = domain.h_mm, domain.origin_mm
    items = {i["name"]: {k: v for k, v in i.items() if k != "name"}
             for i in geometry["source"].get("items", [])}  # fmt: skip
    given = {"source": geometry["source"], "envelope": geometry.get("envelope")}
    given |= items | raw["regions"]
    listed: dict[str, list[str]] = {}
    for role, names in (raw.get("roles") or {}).items():
        for name in [names] if isinstance(names, str) else names:
            listed.setdefault(name, []).append(role)
    if "design" not in (raw.get("roles") or {}):  # the engine's default design cells
        for name in ("source", "envelope"):
            listed.setdefault(name, []).append("design (default)")
    grid = " x ".join(str(n) for n in domain.design.shape)
    out = [f"{ENGINE}grid h {h:g} mm, {grid} cells"]
    for name, region in build.regions.items():
        if region.nodes_only:
            size = f"nodes only, {int(region.nodes.sum())} nodes"
        else:
            at = region.cells.nonzero()
            lo, hi = at.min(0).values.tolist(), (at.max(0).values + 1).tolist()
            low = ", ".join(f"{o + i * h:g}" for o, i in zip(origin, lo, strict=True))
            size = (
                f"spans {mm((b - a) * h for a, b in zip(lo, hi, strict=True))} mm from ({low}), "
                f"{len(at)} cells"
            )
        role = f"role {', '.join(listed[name])}" if name in listed else "no role listed"
        out.append(f"{ENGINE}region {name}: {role}; {size}; defined as {flow(given[name])}")
    return out


def answered_scene(answer: str, why: str) -> tuple[dict, str]:
    """(the scene in an answer without any confirmation, its reason on one line); `why` says what
    the reason must explain."""
    raw = _document(answer)
    raw.pop("confirmation", None)
    reason = raw.pop("reason", None)
    if not isinstance(reason, str) or not reason.strip():
        raise SceneError("reason", f"required: one line on {why}")
    return raw, " ".join(reason.split())


def sign_as_agent(raw: dict, said: str, photo: str | None) -> list[str]:
    """Make the engine's own provenance on `raw` (author agent, no engine lines) and return the
    agent's assumptions; SceneError when it lists none."""
    prov = raw.get("provenance")
    if not isinstance(prov, dict):
        raise SceneError("provenance", "expected a mapping with `assumed`")
    own = prov.get("assumed")
    if not isinstance(own, list) or not all(isinstance(a, str) and a.strip() for a in own):
        raise SceneError("provenance.assumed", "expected a list of non-blank strings")
    own = [a for a in own if not a.startswith(ENGINE)]  # only the engine writes those
    if not own:
        raise SceneError("provenance.assumed", "must list every assumed value")
    raw["provenance"] = prov | {"author": "agent", "said": said, "photo": photo, "assumed": own}
    return own


def require_one_physics(raw: dict) -> None:
    if not (isinstance(raw.get("physics"), list) and len(raw["physics"]) == 1):
        raise SceneError("physics", f"expected a list of exactly one of {list(PHYSICS)}")


def geometry_source(raw: dict) -> dict:
    """The geometry source, {} when the scene has no well-formed one (the build then says why)."""
    geometry = raw.get("geometry")
    source = geometry.get("source") if isinstance(geometry, dict) else None
    return source if isinstance(source, dict) else {}


def written_scene(raw: dict, comment: str, **build) -> tuple[str, SceneBuild]:
    """The file text of `raw` under a first comment line, and the scene built from that very text
    (`build`: `build_scene`'s arguments), so what is written is what is checked."""
    body = yaml.safe_dump(raw, sort_keys=False, allow_unicode=True, width=100)
    text = f"# {comment}\n{body}"
    return text, build_scene(parse_yaml(text), **build)


def _checked(
    answer: str, description: str, photo: Path | None, attempt: int, heat: HeatCheck
) -> DraftResult:
    """The answer as a draft; SceneError (or a YAML error) names what is wrong with it."""
    raw, reason = answered_scene(answer, "why this physics")
    own = sign_as_agent(raw, description, None if photo is None else str(photo))
    require_one_physics(raw)
    if geometry_source(raw).get("kind") == "mesh":
        raise SceneError("geometry.source.kind", "a draft uses box or primitives, not a mesh")
    first = build_scene(raw, max_cells=MAX_CELLS)
    facts, hot = heat.lines(first)
    assumed = raw["provenance"]["assumed"] = [
        *own,
        *(ENGINE + t for t in [*(f"warning: {w}" for w in hot), *facts]),
        *_engine_lines(first, raw),
    ]
    comment = f"physics: {raw['physics'][0]} -- {reason}"
    text, build = written_scene(raw, comment, max_cells=MAX_CELLS)
    return DraftResult(text, build.physics, reason, assumed, attempt)


def readable_photo(photo: Path) -> Path:
    """`photo` as a path; DraftError unless it is a readable image file by its suffix."""
    photo = Path(photo)
    if photo.suffix.lower() not in PHOTO_SUFFIXES:
        raise DraftError(f"{photo} is not an image ({', '.join(PHOTO_SUFFIXES)})")
    try:
        with photo.open("rb") as f:
            f.read(1)
    except OSError as err:
        raise DraftError(f"cannot read the photo {photo}: {err.strerror}") from None
    return photo


def ask_until_accepted[T](
    first: str,
    photo: Path | None,
    check: Callable[[str, int], T],
    runner: Runner | None = None,
    max_attempts: int = 3,
) -> T:
    """`check(answer, attempt)` of the first answer it accepts. A refused answer goes back to the
    agent with the error; DraftError, naming each error, after `max_attempts`."""
    ask = runner or run_agent
    prompt = first
    errors: list[str] = []
    for attempt in range(1, max_attempts + 1):
        answer = ask(prompt, photo)
        try:
            return check(answer, attempt)
        except (ValueError, yaml.YAMLError) as err:  # SceneError is a ValueError
            errors.append(str(err))
        except (ArithmeticError, RecursionError) as err:  # absurd numbers or nesting
            errors.append(f"answer: {type(err).__name__}: {err}")
        prompt = (
            f"{first}\nYour previous answer was refused by the engine.\n<answer>\n{answer}\n"
            f"</answer>\n<error>\n{errors[-1]}\n</error>\n"
            "Fix it and answer with the whole corrected YAML document."
        )
    listed = "\n".join(f"  attempt {i}: {e}" for i, e in enumerate(errors, 1))
    raise DraftError(f"no scene the engine accepts after {len(errors)} attempts:\n{listed}", errors)


def draft_scene(
    description: str,
    photo: Path | None = None,
    *,
    runner: Runner | None = None,
    max_attempts: int = 3,
) -> DraftResult:
    """A scene for `description` (and a photo of it) that the engine's loader accepts.

    `runner(prompt, photo)` returns the agent's answer (default `run_agent`). DraftError when
    every attempt is refused, naming each error, or when the agent cannot be run."""
    description = description.strip()
    if not description:
        raise DraftError("the description is empty")
    if photo is not None:
        photo = readable_photo(photo)
    heat = HeatCheck()
    return ask_until_accepted(
        _prompt(description, photo),
        photo,
        lambda answer, attempt: _checked(answer, description, photo, attempt, heat),
        runner,
        max_attempts,
    )


def run_agent(prompt: str, photo: Path | None) -> str:
    """The answer of the runner `TRABEC_AGENT_RUNNER` names; by default the Claude API when
    `ANTHROPIC_API_KEY` is set, else the headless Claude Code."""
    name = os.environ.get("TRABEC_AGENT_RUNNER", "").strip()
    if not name:
        name = "api" if os.environ.get(KEY_VAR, "").strip() else "claude-code"
    if name not in RUNNERS:
        raise DraftError(f"TRABEC_AGENT_RUNNER must be one of {', '.join(RUNNERS)}, got {name!r}")
    if name == "claude-code":
        return run_claude(prompt, photo)
    from trabec.agent.api import run_api  # it builds on this module

    return run_api(prompt, photo)


def report_usage(model: str, usage: object) -> None:
    """One stderr line with the tokens of a call; `usage` is the API's usage as a mapping."""
    u = usage if isinstance(usage, dict) else {}
    read, wrote = (u.get(f"cache_{k}_input_tokens") or 0 for k in ("read", "creation"))
    print(
        f"trabec: agent tokens ({model}): input {u.get('input_tokens') or 0}, cache read {read}, "
        f"cache write {wrote}, output {u.get('output_tokens') or 0}",
        file=sys.stderr,
    )


def run_claude(prompt: str, photo: Path | None) -> str:
    """The answer of a headless Claude Code to `prompt`.

    It runs in an empty folder in restricted mode, without tools; with a photo, a copy of it is in
    that folder and only the Read tool is allowed. The model is `TRABEC_AGENT_MODEL`. It
    uses its own login: an API key in the environment is for the other runner, not passed on."""
    exe = shutil.which("claude")
    if exe is None:
        raise DraftError("the agent needs Claude Code: no `claude` on PATH")
    with tempfile.TemporaryDirectory(prefix="trabec-draft-") as tmp:
        tools = ["--tools", ""]
        if photo is not None:
            copy = Path(tmp) / f"photo{Path(photo).suffix.lower()}"
            try:
                shutil.copyfile(photo, copy)
            except OSError as err:
                raise DraftError(f"cannot read the photo {photo}: {err.strerror}") from None
            prompt = f"{prompt}\nThe photo: {copy} (open it with the Read tool)."
            tools = ["--tools", "Read", "--allowedTools", "Read"]
        model = os.environ.get("TRABEC_AGENT_MODEL") or DEFAULT_MODEL
        argv = [exe, "-p", "--output-format", "json", "--model", model, "--system-prompt", SYSTEM,
                "--restricted", "--strict-mcp-config", "--no-session-persistence",
                *tools]  # fmt: skip
        env = {k: v for k, v in os.environ.items() if k != KEY_VAR}
        try:
            done = subprocess.run(argv, input=prompt, cwd=tmp, env=env, capture_output=True,
                                  encoding="utf-8", timeout=TIMEOUT_S)  # fmt: skip
        except subprocess.TimeoutExpired:
            raise DraftError(f"the agent did not answer within {TIMEOUT_S:g} s") from None
    try:
        doc = json.loads(done.stdout)
        text, failed = doc["result"], doc.get("is_error")
    except (ValueError, KeyError, TypeError):
        raise DraftError(
            f"the agent's answer is not the expected JSON (exit code {done.returncode}): "
            f"{done.stderr.strip()[-300:]}"
        ) from None
    if failed or done.returncode != 0:
        raise DraftError(f"the agent failed (exit code {done.returncode}): {text}")
    if doc.get("usage"):
        report_usage(model, doc["usage"])
    return text
