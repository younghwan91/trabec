"""What a run can compute on: the CPU, and the NVIDIA GPUs that the engine's PyTorch finds.

The dashboard never imports torch, so the engine is asked once (`trabec devices --json`), in the
background while the page opens. A computer with an NVIDIA driver but the CPU build of PyTorch,
which `uv sync` installs, is told how to change it.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
from pathlib import Path

ASK_S = 60.0
DEVICE = re.compile(r"cpu|cuda:\d{1,2}")
CUDA_INDEX = "https://download.pytorch.org/whl/cu132"  # as in docs/guide.md; a test compares


def nvidia_driver() -> bool:
    return shutil.which("nvidia-smi") is not None or Path("/proc/driver/nvidia/version").exists()


def commands(torch: str) -> list[str]:
    """What puts the CUDA build of the installed PyTorch in and starts the studio with it: a plain
    `uv run` would put the CPU build back."""
    build = f"{torch.split('+')[0]}+{CUDA_INDEX.rsplit('/', 1)[1]}"
    return [
        f'uv pip install --index-url {CUDA_INDEX} "torch=={build}"',
        "uv run --no-sync trabec studio",
    ]


class Devices:
    def __init__(self, repo: Path, engine: tuple[str, ...]):
        self.repo, self.engine = repo, tuple(engine)
        self._found: dict | None = None
        self._lock = threading.Lock()

    def _ask(self) -> dict:
        got = subprocess.run([*self.engine, "devices", "--json"], cwd=self.repo, timeout=ASK_S,
                             capture_output=True, text=True, stdin=subprocess.DEVNULL)  # fmt: skip
        doc = json.loads(got.stdout.splitlines()[-1])
        gpus = [{"id": g["id"], "name": str(g["name"])[:80]} for g in doc["gpus"]
                if DEVICE.fullmatch(g["id"])]  # fmt: skip
        return {"gpus": gpus, "torch": str(doc["torch"])}

    def get(self) -> dict:
        """`{gpus: [{id, name}], install}`; `install`: the commands for a GPU that PyTorch cannot
        use yet, None when there is nothing to do. Without an answer there is only the CPU."""
        with self._lock:
            if self._found is None:
                try:
                    self._found = self._ask()
                except (OSError, ValueError, LookupError, TypeError, subprocess.SubprocessError):
                    self._found = {"gpus": [], "torch": ""}
            found = self._found
        idle = not found["gpus"] and found["torch"].endswith("+cpu") and nvidia_driver()
        return {"gpus": found["gpus"], "install": commands(found["torch"]) if idle else None}

    def torch(self) -> str:
        """The build of PyTorch, such as 2.16.0+cpu; "" when the engine did not say."""
        self.get()
        return (self._found or {}).get("torch", "")

    def known(self, device: str) -> bool:
        return device == "cpu" or any(g["id"] == device for g in self.get()["gpus"])
