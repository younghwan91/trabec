"""An STL file of the reader's, read without the engine: its triangles and its size.

`read` takes the binary or the text form and gives the same triangles as a binary STL whose lowest
corner is at 0, so `scale` in the scene grows the part from there. Whether the surface is closed is
the engine's to say (the preview names it). The file is untrusted: its triangle count is checked
against its length before anything is unpacked.
"""

from __future__ import annotations

import math
import re
import struct
from pathlib import Path

from ..editor.form import FormError
from ..editor.words import say

MAX_BYTES = 24 * 1024 * 1024
MAX_TRIANGLES = 50_000  # the engine walks them one by one: more take minutes
HEAD, FACET = 84, struct.Struct("<12fH")
_VERTEX = re.compile(rb"\bvertex\s+(\S+)\s+(\S+)\s+(\S+)", re.I)


def _no(message: str) -> FormError:
    return FormError("file", message)


def _binary(data: bytes) -> list[tuple[float, ...]] | None:
    """Nine numbers per triangle, or None when `data` is no binary STL."""
    if len(data) < HEAD:
        return None
    (n,) = struct.unpack_from("<I", data, 80)
    if n == 0 or len(data) != HEAD + n * FACET.size:
        return None
    if n > MAX_TRIANGLES:
        raise _no(say("stl_too_fine", triangles=n, limit=MAX_TRIANGLES))
    return [f[3:12] for f in FACET.iter_unpack(memoryview(data)[HEAD:])]


def _text(data: bytes) -> list[tuple[float, ...]] | None:
    if not data.removeprefix(b"\xef\xbb\xbf").lstrip()[:5].lower() == b"solid":
        return None
    corners = _VERTEX.findall(data)
    if not corners or len(corners) % 3:
        return None
    if len(corners) // 3 > MAX_TRIANGLES:
        raise _no(say("stl_too_fine", triangles=len(corners) // 3, limit=MAX_TRIANGLES))
    try:
        at = [tuple(float(v) for v in c) for c in corners]
    except ValueError:
        return None
    return [at[i] + at[i + 1] + at[i + 2] for i in range(0, len(at), 3)]


def read(data: bytes) -> tuple[bytes, list[float]]:
    """(the binary STL with its lowest corner at 0, its size along x, y, z in the file's unit).
    FormError("file") for anything else."""
    if len(data) > MAX_BYTES:
        raise _no(say("file_too_big", kb=MAX_BYTES // 1024))
    tris = _binary(data) or _text(data)
    if not tris or not all(math.isfinite(v) and abs(v) < 1e9 for t in tris for v in t):
        raise _no(say("stl_unreadable"))
    lo = [min(min(t[k::3]) for t in tris) for k in range(3)]
    out = bytearray(b"trabec studio".ljust(80, b"\0") + struct.pack("<I", len(tris)))
    for t in tris:
        out += FACET.pack(0.0, 0.0, 0.0, *(v - lo[i % 3] for i, v in enumerate(t)), 0)
    size = size_of(bytes(out))
    if not all(s > 0 for s in size):
        raise _no(say("stl_flat"))
    return bytes(out), size


def size_of(data: bytes) -> list[float]:
    """The highest corner of a file that `read` wrote."""
    hi = [0.0, 0.0, 0.0]
    for f in FACET.iter_unpack(memoryview(data)[HEAD:]):
        hi = [max(hi[k], f[3 + k], f[6 + k], f[9 + k]) for k in range(3)]
    return hi


def size_in(path: Path) -> list[float]:
    return size_of(path.read_bytes())
