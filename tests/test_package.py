"""What the package ships with: safe loads, its description and what git leaves out."""

import ast
import tomllib
from pathlib import Path

import trabec

ROOT = Path(__file__).resolve().parents[1]


def test_every_torch_load_reads_tensors_and_plain_values_only():
    """`torch.load` unpickles, and so runs, whatever a file holds unless `weights_only=True`."""
    unsafe = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "torch.load":
                given = {k.arg: ast.unparse(k.value) for k in node.keywords}
                if given.get("weights_only") != "True":
                    unsafe.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not unsafe


def test_the_docstring_is_the_projects_description():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert " ".join(trabec.__doc__.split()) == project["description"] + "."


def test_git_ignores_env_files():
    ignored = ROOT / ".gitignore"
    if ignored.is_file():  # cloud/modal_p0.py does not upload it
        assert ".env" in ignored.read_text().splitlines()
