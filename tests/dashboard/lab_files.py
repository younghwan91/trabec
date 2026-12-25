"""What the tests of the readers share: file times that have settled, addresses, opened files."""

import contextlib
import sys
import time

from dashboard.files import file_url
from dashboard.records import UNSETTLED_NS

_watching: list[tuple[str, list[str]]] = []


def settle() -> None:
    """Wait until what was just written may be kept (`records.settled`)."""
    time.sleep(2 * UNSETTLED_NS / 1e9)


def address(root, rel: str) -> str:
    """The address of a file of `root` as it is now, with its version."""
    return file_url(root.id, rel, (root.path / rel).stat())


def _hook(event: str, args: tuple) -> None:
    if event == "open" and _watching:
        for top, seen in _watching:
            if str(args[0]).startswith(top):
                seen.append(str(args[0]))


@contextlib.contextmanager
def opened(top):
    """The files under `top` that this process opens meanwhile, in any thread."""
    if not getattr(sys, "_trabec_open_hook", False):  # a hook stays for the life of the process
        sys.addaudithook(_hook)
        sys._trabec_open_hook = True
    entry = (f"{top}/", [])
    _watching.append(entry)
    try:
        yield entry[1]
    finally:
        _watching.remove(entry)
