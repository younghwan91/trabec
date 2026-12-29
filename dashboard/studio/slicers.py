"""Opening a result in a slicer that is installed on this computer, and the 3MF file for it.

The studio ships no slicer and links none: it starts the program the person has installed, with the
file as its argument, as a double click would. Nothing is sent to a printer; slicing and printing are
the person's to start in that program. It opens on the computer the studio runs on, so without a
desktop there (a server, an SSH session) none is offered and the 3MF is downloaded instead.
"""  # noqa: E501

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from ..editor.words import say
from . import results
from .confirm import Refused

FILE = "design_smooth.3mf"
EXPORT_S = 120.0
PLATFORM = sys.platform  # of its own, so that a test can look at the other one's way
MAC = Path("/Applications")
# id: (name, commands on PATH, Flathub id, bundles in /Applications)
KNOWN: dict[str, tuple[str, tuple[str, ...], str | None, tuple[str, ...]]] = {
    "bambu": ("Bambu Studio", ("bambu-studio", "BambuStudio"), "com.bambulab.BambuStudio",
              ("BambuStudio.app",)),
    "orca": ("OrcaSlicer", ("orca-slicer", "OrcaSlicer"), "com.orcaslicer.OrcaSlicer",
             ("OrcaSlicer.app",)),
    "prusa": ("PrusaSlicer", ("prusa-slicer", "PrusaSlicer"), "com.prusa3d.PrusaSlicer",
              ("PrusaSlicer.app", "Original Prusa Drivers/PrusaSlicer.app")),
    "cura": ("UltiMaker Cura", ("cura", "UltiMaker-Cura"), None, ("UltiMaker Cura.app",)),
}  # fmt: skip


def _flatpaks() -> set[str]:
    if shutil.which("flatpak") is None:
        return set()
    try:
        got = subprocess.run(["flatpak", "list", "--app", "--columns=application"], timeout=10,
                             capture_output=True, text=True, stdin=subprocess.DEVNULL)  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return set()
    return set(got.stdout.split())


def installed() -> dict[str, tuple[str, list[str]]]:
    """{id: (name, the command that opens a file given after it)} of the slicers found here."""
    out: dict[str, tuple[str, list[str]]] = {}
    if PLATFORM == "darwin":
        for id, (name, _, _, bundles) in KNOWN.items():
            if app := next((MAC / b for b in bundles if (MAC / b).is_dir()), None):
                out[id] = (name, ["open", "-a", str(app)])
        return out
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return out
    flatpaks = _flatpaks()
    for id, (name, commands, flatpak, _) in KNOWN.items():
        if path := next(filter(None, map(shutil.which, commands)), None):
            out[id] = (name, [path])
        elif flatpak in flatpaks:  # the folder is let into its sandbox for this one start
            out[id] = (name, ["flatpak", "run", "--filesystem={folder}:ro", str(flatpak)])
    return out


class Slicers:
    def __init__(self, repo: Path, engine: tuple[str, ...]):
        self.repo, self.engine = repo, tuple(engine)
        self._lock = threading.Lock()

    def list(self) -> list[dict]:
        return [{"id": id, "name": name} for id, (name, _) in installed().items()]

    def file(self, folder: Path) -> Path:
        """The smoothed design as 3MF, which says that it is in millimetres; made when first asked
        for."""
        out = folder / results.RUN_DIR
        path = out / FILE
        with self._lock:
            if path.is_file():
                return path
            command = [*self.engine, "export", str(out), "--format", "3mf"]
            try:
                got = subprocess.run(command, cwd=self.repo, capture_output=True, timeout=EXPORT_S,
                                     stdin=subprocess.DEVNULL)  # fmt: skip
            except (OSError, subprocess.SubprocessError):
                raise Refused(500, "", say("print_file_failed")) from None
        if got.returncode or not path.is_file():
            raise Refused(422, "", say("print_file_failed"))
        return path

    def open(self, folder: Path, slicer: object) -> None:
        found = installed()
        if not isinstance(slicer, str) or slicer not in found:
            raise Refused(422, "slicer", say("unknown_slicer"))
        path = self.file(folder)
        name, command = found[slicer]
        command = [part.replace("{folder}", str(path.parent)) for part in command]
        try:  # it outlives the studio, as a program that the person opened
            subprocess.Popen([*command, str(path)], cwd=path.parent, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)  # fmt: skip
        except OSError:
            raise Refused(500, "slicer", say("slicer_not_started", name=name)) from None
