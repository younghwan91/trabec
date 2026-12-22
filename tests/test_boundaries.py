"""Generic modules stay generic: they never import an example and never name an example's parts.

Problems are 3D voxel grids and every concrete problem is an example in `trabec.examples`. Deny by
default: every module under src/trabec outside `trabec/examples/` is generic and must not import
`trabec.examples` at all, so a new package (a renderer, a surrogate) is scanned the day it lands.
The only exceptions are the entry points (`trabec/cli.py` and the Modal runner under `cloud/` or
`trabec/cloud/`), which may use the registry API (`from trabec.examples import load_problem`) and
nothing below it. Entry points that do not exist yet are skipped. Examples import generic code and
their own modules, never another example and never the registry.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PKG = SRC / "trabec"
EXAMPLES_DIR = PKG / "examples"
REGISTRY = "trabec.examples"
REGISTRY_API = {"EXAMPLES", "build_problem", "load_problem"}

# The examples' vocabulary (drone: task 12 brief, section 4; heat sink: its named parts), matched
# on words: CamelCase is split
# first (FrameParams -> frame_params) and underscores count as word breaks, so identifiers such as
# `motors_mm` or `AeroPenalty` match too. The plain English "frame" is generic (video frames), so
# only the drone's frame forms are listed. Not listed: `pad` (np.pad, conv padding) and
# `cantilever`, which the FEM docstrings use for the textbook beam, not for the example.
VOCAB = re.compile(
    r"(?<![a-z0-9])(drone|motors?|propellers?|prop_r\w*|crash\w*|thrust\w*|yaw|landing|slab\w*"
    r"|aero\w*|jeno|feet|foot|legs?|posts?|(?:build|x)_frame|frame_(?:params|anchors|arms?)"
    r"|heat_?sinks?|hot_?spots?|cold_?bars?)"
    r"(?![a-z0-9])"
)
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# the one dunder that contains a vocabulary word
DUNDER = re.compile(r"(?<!\w)__post_init__(?!\w)")


def _is_entry(path: Path) -> bool:
    return path == PKG / "cli.py" or (PKG / "cloud") in path.parents


def generic_files() -> list[Path]:
    """Every module under src/trabec except the examples and the entry points."""
    return sorted(
        p for p in PKG.rglob("*.py") if EXAMPLES_DIR not in p.parents and not _is_entry(p)
    )


def entry_files() -> list[Path]:
    """The CLI and the Modal runner, whichever exist (both arrive with later tasks)."""
    files = sorted(p for p in PKG.rglob("*.py") if _is_entry(p))
    if (ROOT / "cloud").is_dir():
        files += sorted((ROOT / "cloud").rglob("*.py"))
    return files


def _package(path: Path) -> list[str]:
    """Package of a module under src/ (for relative imports); [] outside src/."""
    path = path if path.is_absolute() else ROOT / path
    try:
        parts = path.relative_to(SRC).with_suffix("").parts
    except ValueError:
        return []
    return list(parts[:-1])  # a/b/c.py and a/b/__init__.py both sit in package a.b


def _dotted(node: ast.AST) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([node.id, *reversed(parts)])


def _refs(tree: ast.AST, path: Path):
    """(line, module, names taken from it) for every import and every `trabec.examples.<x>`
    attribute chain; relative imports are resolved, `from trabec import examples` and
    `trabec.examples.<registry function>` count as the registry itself."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name, ()
            continue
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                pkg = _package(path)
                pkg = pkg[: len(pkg) - (node.level - 1)]
                module = ".".join([*pkg, *([node.module] if node.module else [])])
            names = tuple(a.name for a in node.names)
            if module == "trabec" and "examples" in names:
                module, names = REGISTRY, ()
            yield node.lineno, module, names
            continue
        dotted = _dotted(node) if isinstance(node, ast.Attribute) else None
        if dotted and dotted.startswith(REGISTRY + ".") and dotted.count(".") == 2:
            attr = dotted.rsplit(".", 1)[1]
            if attr in REGISTRY_API:
                yield node.lineno, REGISTRY, (attr,)
            else:
                yield node.lineno, dotted, ()


def _below_registry(module: str) -> bool:
    return module == REGISTRY or module.startswith(REGISTRY + ".")


def import_violations(source: str, path: Path, *, registry_allowed: bool) -> list[str]:
    """Uses of `trabec.examples` that `path` may not make: imports, attribute chains, and module
    paths below it written as strings (importlib)."""
    tree = ast.parse(source, filename=str(path))
    bad = []
    for line, module, names in _refs(tree, path):
        if not _below_registry(module):
            continue
        if not registry_allowed:
            bad.append(f"{path}:{line}: uses {module}")
        elif module != REGISTRY:
            bad.append(f"{path}:{line}: uses {module}; use the registry ({REGISTRY})")
        elif set(names) - REGISTRY_API:
            bad.append(
                f"{path}:{line}: takes {sorted(set(names) - REGISTRY_API)} from {REGISTRY}; "
                f"only {sorted(REGISTRY_API)}"
            )
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if REGISTRY + "." in node.value:
                bad.append(f"{path}:{node.lineno}: names an example module in a string")
    return bad


def vocabulary_hits(source: str, path: Path) -> list[str]:
    hits = []
    for i, line in enumerate(source.splitlines(), start=1):
        words = CAMEL.sub("_", DUNDER.sub(" ", line)).lower()
        for m in VOCAB.finditer(words):
            hits.append(f"{path}:{i}: {m.group(0)!r} in {line.strip()!r}")
    return hits


def _rel(path: Path) -> Path:
    return path.relative_to(ROOT)


def test_scan_denies_by_default():
    generic, entries = set(generic_files()), set(entry_files())
    examples = set(EXAMPLES_DIR.rglob("*.py"))
    # every module under src/trabec is scanned as generic, or is an entry point or an example
    assert set(PKG.rglob("*.py")) == generic | (entries & set(PKG.rglob("*.py"))) | examples
    assert not generic & examples and not generic & entries
    names = {str(_rel(p)) for p in generic}
    for must in ("src/trabec/__init__.py", "src/trabec/runtime.py", "src/trabec/fem/solve.py",
                 "src/trabec/topopt/robust.py", "src/trabec/report/export.py",
                 "src/trabec/problem/spec.py"):  # fmt: skip
        assert must in names
    assert _is_entry(PKG / "cli.py") and _is_entry(PKG / "cloud" / "x.py")
    assert not _is_entry(PKG / "viz" / "render.py")


def test_generic_modules_do_not_import_examples():
    bad = []
    for path in generic_files():
        bad += import_violations(path.read_text(), _rel(path), registry_allowed=False)
    for path in entry_files():
        bad += import_violations(path.read_text(), _rel(path), registry_allowed=True)
    assert not bad, "\n".join(bad)


def test_generic_modules_do_not_name_example_parts():
    bad = []
    for path in generic_files() + entry_files():
        bad += vocabulary_hits(path.read_text(), _rel(path))
    assert not bad, "\n".join(bad)


def test_examples_do_not_import_each_other():
    bad = []
    for entry in sorted(EXAMPLES_DIR.iterdir()):
        if entry.name.startswith(("_", ".")):
            continue
        own = f"{REGISTRY}.{entry.with_suffix('').name}"
        files = sorted(entry.rglob("*.py")) if entry.is_dir() else [entry]
        for path in files:
            for line, module, _ in _refs(ast.parse(path.read_text()), path):
                if _below_registry(module) and not (module == own or module.startswith(own + ".")):
                    bad.append(f"{_rel(path)}:{line}: uses {module}")
    assert not bad, "\n".join(bad)


# the checks themselves: each must catch what it is there for


def test_import_check_catches_examples_below_the_registry():
    core = PKG / "fem" / "x.py"
    cli = PKG / "cli.py"

    def check(src: str, path: Path, allowed: bool) -> bool:
        return bool(import_violations(src, path, registry_allowed=allowed))

    assert check("from trabec.examples.drone_frame.aero import aero_penalty", cli, True)
    assert check("import trabec.examples.cantilever", cli, True)
    assert check("from trabec.examples import drone_frame", cli, True)
    assert check("from trabec.examples import *", cli, True)
    assert check("importlib.import_module('trabec.examples.cantilever')", cli, True)
    assert check("import trabec.examples\ntrabec.examples.drone_frame.build(1, 2, 3)", cli, True)
    assert not check("from trabec.examples import load_problem", cli, True)
    assert not check("import trabec.examples", cli, True)
    assert not check("import trabec.examples\ntrabec.examples.load_problem(p)", cli, True)
    assert check("from trabec.examples import load_problem", core, False)
    assert check("from trabec import examples", core, False)
    assert check("def f():\n    from trabec.examples import load_problem", core, False)
    # relative imports resolve against the module's package
    assert check("from ..examples import load_problem", core, False)
    assert check("from .. import examples", core, False)
    assert not check("from .operator import apply_K", core, False)


def test_vocabulary_check_catches_drone_words_not_generic_ones():
    def hit(src: str) -> bool:
        return bool(vocabulary_hits(src, Path("x.py")))

    for src in ("x = domain.motors_mm", "build_frame(p)", "frame_anchors(f)", "FrameParams(**p)",
                "DroneFrame", "AeroPenalty", "Aero_weight", "crash_0", "thrustMax", "FEET", "yaw",
                "from trabec.examples.drone_frame import x", "reference/x_frame_outline.json",
                "x__drone__y", "def __aero__(self):", "heat_sink", "HeatSink", "hot_spot_0",
                "COLD_BARS", "heatsink"):  # fmt: skip
        assert hit(src), src
    for src in ("def __post_init__(self):", "np.pad(a, 1)", "padding=1", "@property",
                "framework", "legend", "postpone", "render_frame(t)", "FramePlan", "n_frames",
                "# one video frame", "frame_content", "heat conduction", "a cooled face",
                "heat source"):  # fmt: skip
        assert not hit(src), src
