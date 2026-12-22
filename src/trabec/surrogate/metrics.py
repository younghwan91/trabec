"""Sensitivity cosines, reported the same way for every surrogate (noisy oracle, tiny ensemble).

The pre-registered metric is the raw cosine of dJ/drho over the design cells (`cos`). Two
diagnostics travel with it and never replace it (controller ruling, 2026-12-22):

* `cos_constant`: the raw cosine a constant field (-1 on every design cell) reaches against the
  true sensitivity, the trivial predictor's score. A compliance sensitivity is <= 0 everywhere,
  so this floor is far from 0 (about 0.7 to 0.8 measured on the smallest example problem); a
  raw cosine means something only above it.
* `cos_centred`: the cosine after removing each field's mean over the design cells, the part
  the shared negative mean (largely absorbed by the volume constraint's multiplier) cannot give.
"""

from __future__ import annotations

import numpy as np


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine of two vectors; 1 if both are zero, 0 if one is."""
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if na == 0.0 or nb == 0.0:
        return 1.0 if na == nb else 0.0
    return float(np.dot(a, b)) / (na * nb)


def cosine_report(pred: np.ndarray, true: np.ndarray) -> dict:
    """{"cos", "cos_constant", "cos_centred"} of a predicted and a true sensitivity, both 1-D
    over the design cells."""
    pred, true = np.asarray(pred, dtype=float), np.asarray(true, dtype=float)
    return {
        "cos": cosine(pred, true),
        "cos_constant": cosine(-np.ones_like(true), true),
        "cos_centred": cosine(pred - pred.mean(), true - true.mean()),
    }
