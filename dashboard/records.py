"""What the collectors read from files, made fit for the page and kept while a file stays the same.

- **Fit** (`load_json`, `strict`, `fit`): an answer is strict JSON in UTF-8, whatever a record says.
  A number that is none (NaN, Infinity, more digits than a float holds) becomes null when the record
  is read, and `not_numbers` words the one line that names its fields. A record nested deeper than
  `MAX_DEPTH`, or too large to read, is one that cannot be read. `fit` is the last net over a whole
  answer: a single row that still cannot be written is left out and named, never the source.
- **Kept** (`Kept`, held by `files.Guard`, so as long as the server runs): what was made of a file
  is kept under the file's version (`files.version`) and made again only when that differs. Nobody
  changes a kept value in place: it is in several answers at once.
- **Names** (`shown`, `Lines`): a name that is not UTF-8 can be neither written nor addressed. What
  it names is left out, and one line shows it as well as it can and says to rename it.
- **The package's old name** (`format_name`): a record written while the package was called regrow
  keeps that name in its format tag, and is read like one written today.
- **YAML** (`load_yaml`): libyaml's reader where it gives what `yaml.safe_load` gives, else the
  Python one. For the collectors only; the editor stays with `safe_load`.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

import yaml

MAX_DEPTH = 100  # lists in lists: a real record has fewer than ten
HISTORIES = ("history.json", "history_slim.json")  # the CLI's, and the slim copy docs/results keeps
# A write in the same tick of the file system's clock leaves the times as they are, so what was read
# of a file changed less than this ago is not kept (the tick is 1 to 10 ms).
UNSETTLED_NS = 20_000_000
_LONE = re.compile("[\ud800-\udfff]")  # half a character: no UTF-8 holds it
_HUGE = re.compile(
    "[0-9]{300}"
)  # a whole number that may be more than a float, so none to the page


class Unreadable(ValueError):
    """A record that is there and cannot be read; the message says why."""


_OLD_NAME = re.compile(r"\Aregrow(?=[-.])")  # the package's name before it was trabec


def format_name(tag: object) -> object:
    """The format tag of a record as trabec writes it today: `regrow-scene-view/1` is
    `trabec-scene-view/1`. The rename changed the name alone, never a format; a run's records are
    not rewritten. Anything else comes back as it is."""
    return _OLD_NAME.sub("trabec", tag) if isinstance(tag, str) else tag


# ---- strict values ------------------------------------------------------------------------------
def too_deep(doc) -> bool:
    level = [doc]
    for _ in range(MAX_DEPTH):
        level = [
            v
            for c in level
            for v in (c.values() if type(c) is dict else c if type(c) is list else ())
            if type(v) is dict or type(v) is list
        ]
        if not level:
            return False
    return True


def finite(v) -> float | None:
    """`v` as a float when it is a number a float holds (True and False are none), else None."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    try:
        v = float(v)
    except OverflowError:
        return None
    return v if math.isfinite(v) else None


def number(v):
    """`v` itself when it is a number a float holds, else None."""
    return v if finite(v) is not None else None


def strict(doc) -> tuple[object, tuple[str, ...]]:
    """(`doc` with null for each number that is none and U+FFFD for half characters, the fields
    that held such a number, as `rows[3].J`). `doc` itself stays as it is."""
    bad: list[str] = []

    def walk(v, at: str):
        if isinstance(v, str):
            return _LONE.sub("\ufffd", v)
        if isinstance(v, dict):
            return {
                _LONE.sub("\ufffd", k) if isinstance(k, str) else k: walk(
                    x, f"{at}.{k}" if at else str(k)
                )
                for k, x in v.items()
            }
        if isinstance(v, list | tuple):
            return [walk(x, f"{at}[{i}]") for i, x in enumerate(v)]
        if isinstance(v, int | float) and not isinstance(v, bool) and finite(v) is None:
            bad.append(_LONE.sub("\ufffd", at))
            return None
        return v

    return walk(doc, ""), tuple(bad)


def _parsed(text: str):
    try:
        return json.loads(text)
    except (RecursionError, MemoryError) as err:
        raise Unreadable(_REFUSED[type(err)]) from None
    except ValueError as err:
        raise Unreadable(str(err)) from None


def _fit_to_write(doc) -> tuple[object, tuple[str, ...]]:
    if too_deep(doc):
        raise Unreadable(_REFUSED[RecursionError])
    text = _written(doc)
    return strict(doc) if text is None or _HUGE.search(text) else (doc, ())


def load_json(text: str) -> tuple[object, tuple[str, ...]]:
    """(the parsed text as `strict` leaves it, the fields whose number was none), or Unreadable."""
    return _fit_to_write(_parsed(text))


_REFUSED = {
    RecursionError: f"목록이 {MAX_DEPTH}겹 넘게 겹쳐 있어 읽지 않았습니다",
    MemoryError: "파일이 너무 커서 메모리에 담지 못했습니다",
}


def reason_of(err: BaseException) -> str:
    """The reason of a line for whatever went wrong with one record."""
    known = next((v for k, v in _REFUSED.items() if isinstance(err, k)), None)
    if known or isinstance(err, Unreadable):
        return known or str(err)
    return f"{type(err).__name__}: {err}"


def not_numbers(fields: tuple[str, ...]) -> str:
    """The line for the fields `strict` emptied."""
    more = f" 등 값 {len(fields)}개가" if len(fields) > 1 else " 값이"
    return f"{fields[0]}{more} 유한한 숫자가 아니어서 비워 두었습니다"


def _written(v) -> str | None:
    """`v` as strict JSON, or None when it cannot be written so in UTF-8."""
    try:
        text = json.dumps(v, ensure_ascii=False, allow_nan=False)
        text.encode()
    except (ValueError, TypeError, RecursionError, MemoryError):  # UnicodeEncodeError included
        return None
    return text


def _writable(v) -> bool:
    return _written(v) is not None


def fit(body: dict, lists: dict[str, Callable[[dict], str]], lines: str = "errors") -> dict:
    """`body` when it can be written as strict JSON in UTF-8. Else each row of `lists` ({key: row ->
    the name its line gives it}) is made strict, or left out when even that cannot be written, and
    so is the rest; every loss is one line in `body[lines]`."""
    if _writable(body):
        return body
    body = {**body, lines: list(body[lines])}

    def made(v, name: Callable[[], str]):
        """(whether it can be written now, the value)"""
        try:
            clean, bad = strict(v)
        except (RecursionError, MemoryError):
            clean, bad = None, ()
        if clean is None or not _writable(clean):
            body[lines].append(shown(f"{name()}: 답에 적을 수 없는 값이 있습니다"))
            return False, None
        if bad:
            body[lines].append(shown(f"{name()}: {not_numbers(bad)}"))
        return True, clean

    for key, name in lists.items():
        rows = []
        for row in body[key]:
            ok, row = (True, row) if _writable(row) else made(row, lambda r=row, name=name: name(r))
            rows += [row] if ok else []
        body[key] = rows
    for key in [k for k, v in body.items() if not _writable(v)]:
        body[key] = made(body[key], lambda k=key: k)[1]
    return body


# ---- names --------------------------------------------------------------------------------------
def shown(text: str) -> str:
    """A path or a line as well as it can be written: U+FFFD for bytes that are not UTF-8."""
    if text.isascii() or not _LONE.search(text):
        return text
    try:
        return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    except UnicodeEncodeError:  # half a character that a record wrote, no byte of a name
        return _LONE.sub("\ufffd", text)


def misnamed(path: str) -> str | None:
    """The part of `path` down to its first folder or file whose name is not UTF-8, or None."""
    if path.isascii() or not _LONE.search(path):
        return None
    parts = path.split("/")
    k = next(i for i, p in enumerate(parts) if _LONE.search(p))
    return "/".join(parts[: k + 1])


@dataclass
class Lines:
    """The lines `<root>/<path>: <why>` of what a list left out, each file and folder once. `left`
    has {"file", "why"} of the folders and names that could not be followed. `end` is written after
    a folder's path."""

    out: list[str] = field(default_factory=list)
    left: list[dict] = field(default_factory=list)
    end: str = ""
    _seen: dict[str, dict] = field(default_factory=dict)

    def add(self, file: str, reason: str) -> None:
        self.out.append(shown(f"{file}: {reason}"))

    def _once(self, path: str, reason: str, end: str) -> dict:
        if path not in self._seen:
            self.add(path + end, reason)
            self._seen[path] = {"file": shown(path + end), "why": shown(reason)}
            self.left.append(self._seen[path])
        return self._seen[path]

    def misnamed(self, path: str, folder: bool = False) -> dict | None:
        """{"file", "why"} when the file `path` (or the `folder`) cannot be written, so that it is
        left out; else None."""
        at = misnamed(path)
        if at is None:
            return None
        kind, end = ("파일", "") if at == path and not folder else ("폴더", self.end)
        why = f"{kind} 이름이 UTF-8이 아닙니다. 이름을 바꾸면 다음 갱신 때 나타납니다"
        return self._once(at, why, end)

    def closed(self, folder: str, err: OSError | str) -> dict:
        """A folder that is there and could not be looked into."""
        why = err if isinstance(err, str) else (
            f"폴더를 열지 못했습니다({err.strerror or type(err).__name__})")  # fmt: skip
        return self._once(folder, why, self.end)


# ---- kept values --------------------------------------------------------------------------------
def settled(st) -> bool:
    """Whether a later write to this file is sure to change its times (`UNSETTLED_NS`)."""
    return not 0 <= time.time_ns() - st.st_ctime_ns < UNSETTLED_NS


class Kept:
    """Values made of files, by a key that holds what they were made of (paths and versions).

    Each source scans inside `scan(<its name>)`. Its keys replace those of its last scan, and what
    no source uses any more is dropped. Scans may run at the same time, also two of one source.
    Outside of a scan a kept value is used and nothing new is kept."""

    def __init__(self):
        self._lock = threading.Lock()
        self._values: dict[Hashable, object] = {}
        self._used: dict[str, set] = {}  # source -> the keys of its last whole scan
        self._running: list[set] = []
        # .seen: the keys of the scan this thread is in, .real: where its folders really are
        self._here = threading.local()

    def __len__(self) -> int:
        return len(self._values)

    @contextmanager
    def scan(self, source: str) -> Iterator[None]:
        if getattr(self._here, "seen", None) is not None:  # part of the scan around it
            yield
            return
        seen: set = set()
        with self._lock:
            self._running.append(seen)
        self._here.seen, self._here.real, whole = seen, {}, False
        try:
            yield
            whole = True
        finally:
            self._here.seen = self._here.real = None
            with self._lock:
                self._running = [s for s in self._running if s is not seen]
                if whole:
                    self._used[source] = seen
                live = set().union(*self._used.values(), *self._running)
                self._values = {k: v for k, v in self._values.items() if k in live}

    def real(self, path: str) -> str:
        """`path` resolved. Within a scan each folder is resolved once, so a file costs one look at
        itself."""
        known = getattr(self._here, "real", None)
        folder, name = os.path.split(path)
        if known is None or name in ("", ".", ".."):
            return os.path.realpath(path)
        if folder not in known:
            known[folder] = self.real(folder)
        p = os.path.join(known[folder], name)
        return os.path.realpath(p) if os.path.islink(p) else p

    def get(self, key: Hashable, make: Callable[[], object], keep: bool = True):
        seen = getattr(self._here, "seen", None)
        with self._lock:
            if key in self._values:
                if seen is not None:
                    seen.add(key)
                return self._values[key]
        value = make()
        if keep and seen is not None:
            with self._lock:
                self._values[key] = value
                seen.add(key)
        return value


# ---- the records of a run -----------------------------------------------------------------------
@dataclass(frozen=True)
class Rows:
    """What the rows of a history.json say, without the rows."""

    n: int = 0
    last: dict | None = None
    step: float | None = None  # J of the last row that has one
    timed: bool = False  # every row says how long its step took
    odd: bool = False  # a J or J0 is a number that none can write
    points: tuple[list, list] = ((), ())  # iterations and J / J0, where both are numbers


@dataclass(frozen=True)
class Record:
    """A record as `load_json` leaves it: `bad` are the fields whose number was none. A history's
    rows stand in `rows`, not in `doc`; a case's printed output is left out."""

    doc: object
    bad: tuple[str, ...] = ()
    rows: Rows = Rows()

    @property
    def dict(self) -> dict:
        return self.doc if isinstance(self.doc, dict) else {}


def history_rows(doc) -> list[dict]:
    """Rows of a history.json: either a list of rows or {"rows": [...]} (the CLI's form)."""
    rows = doc.get("rows") if isinstance(doc, dict) else doc
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _is_finite(v) -> bool:
    return v - v == 0.0 if type(v) is float else finite(v) is not None


def points(rows: list[dict]) -> tuple[list, list]:
    """(iterations, J / J0) of the rows where J and J0 are finite numbers and J0 > 0."""
    its, ratios = [], []
    for k, r in enumerate(rows):
        j, j0 = r.get("J"), r.get("J0")
        if not _is_finite(j) or not _is_finite(j0) or j0 <= 0 or not _is_finite(j / j0):
            continue
        it = r.get("iteration", k)
        its.append(it if _is_finite(it) else k)
        ratios.append(j / j0)
    return its, ratios


def read_rows(rows: list[dict]) -> Rows:
    odd = (float, int)
    return Rows(
        n=len(rows),
        last=rows[-1] if rows else None,
        step=next((j for r in reversed(rows) if (j := finite(r.get("J"))) is not None), None),
        timed=bool(rows) and all(_is_finite(r.get("seconds_total")) for r in rows),
        odd=any(
            type(v) in odd and not _is_finite(v)
            for r in rows
            for v in (r.get("J"), r.get("J0"), r.get("iteration"))
        ),
        points=points(rows),
    )


PRINTED = ("stdout", "stderr", "stderr_tail")


def read_record(name: str, text: str) -> Record:
    if name not in HISTORIES:
        doc, bad = load_json(text)
        if name.startswith("case-") and isinstance(doc, dict):
            doc = {k: v for k, v in doc.items() if k not in PRINTED}
        return Record(doc, bad)
    # the rows are many and stay behind: only what is kept of them has to be fit to write
    doc, bad = _parsed(text), ()
    rows = read_rows(history_rows(doc))
    if rows.odd or "NaN" in text or "Infinity" in text:
        doc, bad = load_json(text)
        rows = read_rows(history_rows(doc))
    rest = {k: v for k, v in doc.items() if k != "rows"} if isinstance(doc, dict) else []
    (rest, last), more = _fit_to_write([rest, rows.last])
    return Record(rest, bad or more, replace(rows, last=last))


# ---- YAML ---------------------------------------------------------------------------------------
_FAST = getattr(yaml, "CSafeLoader", None)
# Where libyaml reads what the Python reader refuses, or reads it as something else: tabs, a mark of
# byte order, "?" in a flow list, a comment glued to the sign of a block text, and tags ("!" that
# starts a word)
_ONLY_PYTHON = re.compile(r"[\t\ufeff?]|[|>][0-9+-]*#|(?:\A|[^\w.)])!", re.ASCII)


def _yaml_too_deep(text: str) -> bool:
    """Whether a list lies deeper than MAX_DEPTH: libyaml's composer has no limit of its own and
    would end the server. Its parser, asked here, does not recurse."""
    if text.count("[") + text.count("{") + text.count("\n") + text.count("- ") < MAX_DEPTH:
        return False  # each level needs at least one of these
    depth = 0
    for e in yaml.parse(text, Loader=_FAST):
        if isinstance(e, yaml.CollectionStartEvent):
            depth += 1
            if depth > MAX_DEPTH:
                return True
        elif isinstance(e, yaml.CollectionEndEvent):
            depth -= 1
    return False


def read_yaml(text: str):
    """`load_yaml`, or Unreadable in the reader's words."""
    try:
        return load_yaml(text)
    except RecursionError:
        raise Unreadable("목록이 너무 깊이 겹쳐 있어 읽지 못했습니다") from None
    except MemoryError:
        raise
    except Exception as err:  # YAMLError, and what a value of the wrong form raises on the way
        mark = getattr(err, "problem_mark", None)
        line = f"{mark.line + 1}번째 줄의 문법이 틀렸습니다" if mark else "YAML이 아닙니다"
        raise Unreadable(line) from None


def load_yaml(text: str):
    """What `yaml.safe_load(text)` gives or raises, sooner. Whatever libyaml refuses, or might read
    in its own way, the Python reader decides."""
    if _FAST is not None and not _ONLY_PYTHON.search(text):
        try:
            if not _yaml_too_deep(text):
                return yaml.load(text, Loader=_FAST)
        except (yaml.YAMLError, ValueError, RecursionError):
            pass  # the same answer, with the Python reader's words and line
    return yaml.safe_load(text)
