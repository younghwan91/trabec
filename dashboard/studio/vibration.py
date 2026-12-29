"""How the design of a finished run vibrates: `trabec modes` in its folder, when the page asks.

Only a result has modes. The answer stays in the folder (`modes.json`, `modes.bin`), so the page
shows it again without a new computation; other masses or another density replace it.
"""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path

from ..editor.form import FormError, _number
from ..editor.words import say
from . import results
from .confirm import Refused
from .parts import MATERIAL, _areas, _plain

JSON, BIN = "modes.json", "modes.bin"
LIMIT_S = 240.0
MAX_G = 1e6


def places(raw: dict) -> list[str]:
    """The regions something can ride on: where the loads act, and the solid areas of the reader."""
    roles = (raw.get("roles") or {}).get("keep_solid") or []
    used = [s["region"] for s in raw["loads"].values() if "force_N" in s]
    return list(dict.fromkeys([*used, *(n for n in _areas(raw) if n in roles)]))


def offered(raw: dict) -> dict | None:
    """{places, density_g_cm3} of a run whose design can vibrate, None for one of heat alone."""
    material = raw.get("material") or {}
    if "E0" not in material or raw["physics"][0] == "conduction":
        return None
    density = _plain(material.get("density_g_cm3"))
    return {"places": places(raw), "density_g_cm3": density, "E0": _plain(material["E0"])}


def read(folder: Path) -> dict | None:
    doc = results.load_dict(folder / results.RUN_DIR / JSON)
    return doc if doc.get("hz") and (folder / results.RUN_DIR / BIN).is_file() else None


class Vibration:
    def __init__(self, repo: Path, engine: tuple[str, ...]):
        self.repo, self.engine = repo, tuple(engine)
        self._lock = threading.Lock()  # one at a time: each takes a few cores

    def compute(self, folder: Path, raw: dict, density: object, masses: object) -> dict:
        offer = offered(raw)
        if offer is None:
            raise Refused(409, "", say("modes_need_forces"))
        density = _number(density, "density_g_cm3", *MATERIAL["density_g_cm3"], lo_open=True)
        if not isinstance(masses, dict):
            raise FormError("masses", say("not_an_object"))
        args = []
        for region, g in masses.items():
            if region not in offer["places"]:
                raise FormError("masses", say("unknown_region"))
            grams = _number(g, f"masses.{region}", 0, MAX_G, lo_open=True)
            args.append(f"--mass={region}={grams!r}")
        command = [*self.engine, "modes", str(folder / results.RUN_DIR), "--problem",
                   str(folder / "scene.yaml"), "--density", repr(density), *args]  # fmt: skip
        if not self._lock.acquire(blocking=False):
            raise Refused(409, "", say("modes_busy"))
        try:
            try:
                got = subprocess.run(command, cwd=self.repo, capture_output=True, text=True,
                                     timeout=LIMIT_S, stdin=subprocess.DEVNULL)  # fmt: skip
            except subprocess.TimeoutExpired:
                raise Refused(422, "", say("modes_too_slow", seconds=f"{LIMIT_S:g}")) from None
            except OSError:
                raise Refused(500, "", say("modes_failed", reason="")) from None
            doc = read(folder)
        finally:
            self._lock.release()
        if got.returncode or doc is None:
            last = (got.stderr.strip().splitlines() or [""])[-1]
            reason = last.removeprefix("trabec: error: ")[:300].replace(f"{self.repo}/", "")
            raise Refused(422, "", say("modes_failed", reason=reason))
        return doc
