"""tools/q4_figure.py: a q4 folder of repaired 0/1 cuts is titled supplementary, never as the
verdict; a plain one is not."""

import importlib.util
import json
from pathlib import Path

import pytest
import torch

from trabec import cli
from trabec.examples import load_problem

ROOT = Path(__file__).resolve().parents[1]
CANTILEVER = ROOT / "problems" / "cantilever.yaml"
_spec = importlib.util.spec_from_file_location("q4_figure", ROOT / "tools" / "q4_figure.py")
q4_figure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(q4_figure)


def _folder(tmp_path: Path, **top) -> Path:
    p = load_problem(CANTILEVER, h_mm=5.0)
    (tmp_path / "designs").mkdir()
    for key in ("deterministic_s0_noise0", "robust_s30_noise0"):
        torch.save(p.domain.design.clone(), tmp_path / "designs" / f"{key}.pt")
    q = {"sigmas": {"30": {"iou": 0.5, "gain": 0.2, "scatter": 0.01}}, **top}
    (tmp_path / "q4.json").write_text(json.dumps(q))
    return tmp_path


@pytest.mark.parametrize(
    "top,labelled",
    [
        ({"options": {"cut": "plain"}}, False),
        ({}, False),  # older than the option: the plain cut
        ({"options": {"cut": "connected"}}, True),  # legacy, no label
        ({"options": {"cut": "connect"}, "supplementary": True, "repaired_designs": 42}, True),
    ],
)
def test_title_says_supplementary_for_repaired_cuts(tmp_path, monkeypatch, top, labelled):
    seen = {}
    monkeypatch.setattr(q4_figure, "render_side_by_side", lambda *a, **k: seen.update(k))
    q4_figure.main([str(CANTILEVER), "--h", "5", "--q4", str(_folder(tmp_path, **top)),
                    "--sigma", "30", "--out", str(tmp_path / "f.png")])  # fmt: skip
    title = seen["title"]
    assert (cli.SUPPLEMENTARY_FIGURE.upper() in title) is labelled
    assert ("not the verdict" in title) is labelled
    assert ("42 designs repaired" in title) is ("repaired_designs" in top)
