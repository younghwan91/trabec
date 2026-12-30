"""Fill the studio's condition form from a plain-language request.

Unlike `trabec draft`, which writes a whole scene file, the studio's assistant only proposes a new
studio form (`parts.form_from_scene`), validated through `parts.apply_form` against the draft's
start scene. Invalid answers are sent back with the exact field error, up to `MAX_ATTEMPTS` times.
It never writes a revision by itself, never confirms a scene, and never starts a run.

The assistant runs only when the person asks, and only through their own runner: the Claude API
(`ANTHROPIC_API_KEY` plus the optional `anthropic` package) or headless Claude Code (`claude` on
`PATH`). Nothing is sent when probing availability.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from typing import Any

from ..editor.form import FormError, _region_names
from ..editor.words import say
from . import parts
from .confirm import Refused

MAX_TEXT = 2000
MAX_ASSUMED = 12
MAX_SUMMARY = 400
MAX_ATTEMPTS = 3
MAX_TOKENS = 4096
TIMEOUT_S = 120.0
KEY_VAR = "ANTHROPIC_API_KEY"
RUNNERS = ("api", "claude-code")
API_MODEL = "claude-opus-5-6"
CLI_MODEL = "claude-opus-5-5"
FENCE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n```\s*$", re.S | re.I)
SYSTEM = (
    "You update the JSON condition form of trabec studio. "
    "Answer with one JSON object and no other text."
)

Runner = Callable[[str], str]

SCALAR_PLACES = {
    "physics": "physics",
    "delta_T_K": "delta",
    "temperature_K": "temperature",
    "sigma_deg": "sigma",
    "size_mm": "size",
    "scale": "scale",
    "constraint": "amount",
    "material": "material",
}


class _AskError(Exception):
    """A runner failure whose message is safe to show (`args[0]` is a Said)."""


def _clean(text: object) -> str:
    """`text` without the API key, should a server or proxy ever echo it."""
    out, key = str(text), os.environ.get(KEY_VAR, "").strip()
    return out.replace(key, "[key]") if key else out


def _has_sdk() -> bool:
    return importlib.util.find_spec("anthropic") is not None


def _runner_choice() -> str:
    return os.environ.get("TRABEC_AGENT_RUNNER", "").strip()


def which_runner() -> str | None:
    """The runner that would answer right now (`"api"` or `"claude-code"`), or None."""
    choice = _runner_choice()
    if choice and choice not in RUNNERS:
        return None
    has_api = bool(os.environ.get(KEY_VAR, "").strip()) and _has_sdk()
    has_cli = shutil.which("claude") is not None
    if choice == "api":
        return "api" if has_api else None
    if choice == "claude-code":
        return "claude-code" if has_cli else None
    return "api" if has_api else ("claude-code" if has_cli else None)


def _extract_json(text: str) -> dict[str, Any]:
    raw = text.strip()
    if match := FENCE.fullmatch(raw):
        raw = match.group(1).strip()
    if not raw.startswith("{"):
        start, end = raw.find("{"), raw.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("answer must be one JSON object")
        raw = raw[start : end + 1]
    try:
        doc = json.loads(raw)
    except ValueError as err:
        raise ValueError(f"invalid JSON: {err}") from None
    if not isinstance(doc, dict):
        raise ValueError("answer must be a JSON object")
    return doc


def changed_keys(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Form field keys that differ between `before` and `after`, for highlighting."""
    out: list[str] = []
    for key, place in SCALAR_PLACES.items():
        if before.get(key) != after.get(key):
            out.append(place)
    for group in ("loads", "areas", "cases", "roles"):
        old = before.get(group) if isinstance(before.get(group), dict) else {}
        new = after.get(group) if isinstance(after.get(group), dict) else {}
        for name in dict.fromkeys([*old, *new]):
            if old.get(name) != new.get(name):
                out.append(f"{group}.{name}")
    old_s = before.get("supports") if isinstance(before.get("supports"), list) else []
    new_s = after.get("supports") if isinstance(after.get("supports"), list) else []
    if len(old_s) != len(new_s):
        out.append("supports")
    for i in range(max(len(old_s), len(new_s))):
        if (old_s[i] if i < len(old_s) else None) != (new_s[i] if i < len(new_s) else None):
            out.append(f"supports[{i}]")
    return out


def _available_regions(start: dict, current: dict, bounds: list | None) -> list[str]:
    names = list(_region_names(start))
    names += [n for n in (current.get("areas") or {}) if n not in names]
    if bounds is not None and start["geometry"]["source"]["kind"] == "box":
        faces = ("-x", "+x", "-y", "+y", "-z", "+z")
        names += [f"face_{f}" for f in faces if f"face_{f}" not in names]
    return names


def build_prompt(
    request: str,
    current_form: dict[str, Any],
    meta: dict[str, Any],
    *,
    previous: str | None = None,
    error: str | None = None,
) -> str:
    """The prompt sent to the runner for one attempt."""
    info = {
        "part_kind": meta.get("part"),
        "bounds_mm": meta.get("bounds_mm"),
        "regions": meta.get("regions", []),
        "design_list": bool(meta.get("design_list")),
        "locked": meta.get("locked", []),
    }
    parts_txt = [
        "Update the trabec studio condition form according to the user's request.",
        "Return ONLY one JSON object with these exact keys:",
        '{"form": <updated form object>, "summary": <short 1-2 sentence summary>, '
        '"assumed": [<list of assumptions>]}',
        "",
        "Rules:",
        "- Keep the exact JSON shape and keys of <current_form>.",
        "- Do not change fields unrelated to the request.",
        "- Coordinate system: z is up. azimuth_deg is in the x-y plane from +x toward +y; "
        "elevation_deg is from the x-y plane toward +z (down: -90, up: +90).",
        "- Units: length mm, force N (1 kg * 9.81 m/s^2 = 9.81 N), power W, temperature K, "
        "delta_T_K in K, E0 in MPa, k0 in W/(mm K), alpha in 1/K, density_g_cm3 in g/cm^3.",
        "- volume_fraction must be between 0.05 and 0.6. mass_g must be > 0.",
        "- Physics must be one of: elasticity, conduction, thermoelastic. "
        "Do not change physics if locked is non-empty.",
        "- Existing loads keep their names unless deleted. "
        "New load names match [A-Za-z][A-Za-z0-9_]{0,39}.",
        "- New area names match area1, area2, ... "
        "(face: '+x'|'-x'|'+y'|'-y'|'+z'|'-z'|null, min_mm, max_mm), inside bounds_mm.",
        "- Every load or support region must exist in regions or in form.areas.",
        "- Every case in form.cases must reference valid loads and keep weight > 0. "
        "At least one case must remain.",
        "- Write `summary` and every entry of `assumed` in the same language as <request>. "
        "List every inferred or guessed value (e.g. g=9.81, default direction, unchanged values).",
        "- Never claim the run has been confirmed or started.",
        "",
        "<part>",
        json.dumps(info, ensure_ascii=False),
        "</part>",
        "<current_form>",
        json.dumps(current_form, ensure_ascii=False),
        "</current_form>",
        "<request>",
        request,
        "</request>",
    ]
    if previous is not None and error is not None:
        parts_txt += [
            "",
            "Your previous answer was rejected:",
            "<previous>",
            previous[:8000],
            "</previous>",
            "<error>",
            error,
            "</error>",
            "Fix the error and return the complete corrected JSON object.",
        ]
    return "\n".join(parts_txt)


def _run_claude(prompt: str) -> str:
    exe = shutil.which("claude")
    if exe is None:
        raise _AskError(say("ask_no_runner"))
    model = os.environ.get("TRABEC_AGENT_MODEL") or CLI_MODEL
    argv = [
        exe, "-p", "--output-format", "json", "--model", model,
        "--system-prompt", SYSTEM, "--restricted", "--strict-mcp-config",
        "--no-session-persistence", "--tools", "",
    ]  # fmt: skip
    env = {k: v for k, v in os.environ.items() if k != KEY_VAR}
    try:
        with tempfile.TemporaryDirectory(prefix="trabec-studio-ask-") as tmp:
            done = subprocess.run(
                argv, input=prompt, cwd=tmp, env=env,
                capture_output=True, encoding="utf-8", timeout=TIMEOUT_S,
            )  # fmt: skip
    except subprocess.TimeoutExpired:
        raise _AskError(say("ask_timeout", seconds=int(TIMEOUT_S))) from None
    except OSError:
        raise _AskError(say("ask_no_runner")) from None
    try:
        doc = json.loads(done.stdout)
        text, failed = doc["result"], doc.get("is_error")
    except (ValueError, KeyError, TypeError):
        raise _AskError(say("ask_runner_failed")) from None
    if failed or done.returncode != 0 or not isinstance(text, str):
        raise _AskError(say("ask_runner_failed"))
    return text


def _run_api(prompt: str) -> str:
    try:
        import anthropic
    except ImportError:
        raise _AskError(say("ask_no_sdk")) from None
    model = os.environ.get("TRABEC_AGENT_MODEL") or API_MODEL
    try:
        client = anthropic.Anthropic(timeout=TIMEOUT_S)
        message = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.AuthenticationError:
        raise _AskError(say("ask_bad_key")) from None
    except anthropic.RateLimitError:
        raise _AskError(say("ask_rate_limit")) from None
    except anthropic.APITimeoutError:
        raise _AskError(say("ask_timeout", seconds=int(TIMEOUT_S))) from None
    except Exception:  # noqa: BLE001 - never echo keys or raw SDK internals
        raise _AskError(say("ask_runner_failed")) from None
    if getattr(message, "stop_reason", None) == "max_tokens":
        raise _AskError(say("ask_runner_failed"))
    return "".join(
        block.text for block in message.content if getattr(block, "type", None) == "text"
    )


def _default_run(prompt: str) -> str:
    choice = _runner_choice()
    if choice and choice not in RUNNERS:
        raise _AskError(say("ask_bad_runner"))
    runner = which_runner()
    if runner == "api":
        return _run_api(prompt)
    if runner == "claude-code":
        return _run_claude(prompt)
    raise _AskError(say("ask_no_runner"))


def _checked_answer(
    answer: str,
    start: dict,
    current_form: dict[str, Any],
    locked: list[dict],
) -> tuple[dict[str, Any], str, list[str]]:
    doc = _extract_json(answer)
    for key in ("form", "summary", "assumed"):
        if key not in doc:
            raise ValueError(f"missing key {key!r}")
    new_form, summary, assumed = doc["form"], doc["summary"], doc["assumed"]
    if not isinstance(new_form, dict):
        raise ValueError("'form' must be an object")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("'summary' must be a non-empty string")
    if not isinstance(assumed, list) or not all(isinstance(x, str) for x in assumed):
        raise ValueError("'assumed' must be a list of strings")
    if locked and new_form.get("physics") != current_form.get("physics"):
        raise ValueError("physics is locked and cannot be changed")
    built, _ = parts.apply_form(start, new_form)
    out_form = parts.form_from_scene(built)
    notes = [x.strip() for x in assumed if x.strip()][:MAX_ASSUMED]
    return out_form, summary.strip()[:MAX_SUMMARY], notes


class Assistant:
    """Proposes validated studio form updates for plain-language requests."""

    def __init__(self, runner: Runner | None = None):
        self._runner = runner

    def status(self) -> dict[str, Any]:
        if self._runner is not None:
            return {"available": True, "runner": "custom"}
        runner = which_runner()
        return {"available": runner is not None, "runner": runner}

    def ask(
        self,
        start: dict,
        current_form: object,
        request: object,
        *,
        part: str | None = None,
        bounds_mm: list | None = None,
        locked: list[dict] | None = None,
        design_list: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(request, str):
            raise FormError("prompt", say("not_text"))
        text = request.strip()
        if not text:
            raise FormError("prompt", say("ask_empty"))
        if len(text) > MAX_TEXT:
            raise FormError("prompt", say("ask_too_long", limit=MAX_TEXT))
        if not isinstance(current_form, dict):
            raise FormError("form", say("not_an_object"))
        if self._runner is None:
            choice = _runner_choice()
            if choice and choice not in RUNNERS:
                raise Refused(409, "prompt", say("ask_bad_runner"))
            if which_runner() is None:
                raise Refused(503, "prompt", say("ask_no_runner"))

        locked_list = list(locked or [])
        meta = {
            "part": part,
            "bounds_mm": bounds_mm,
            "regions": _available_regions(start, current_form, bounds_mm),
            "design_list": design_list,
            "locked": locked_list,
        }
        call = self._runner or _default_run
        previous: str | None = None
        error: str | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            prompt = build_prompt(text, current_form, meta, previous=previous, error=error)
            try:
                answer = call(prompt)
            except _AskError as err:
                raise Refused(502, "prompt", err.args[0]) from None
            try:
                out_form, summary, assumed = _checked_answer(
                    answer, start, current_form, locked_list
                )
            except FormError as err:
                previous, error = answer, _clean(f"{err.field}: {err.message}")
                continue
            except (ValueError, TypeError, ArithmeticError, RecursionError) as err:
                previous, error = answer, _clean(err)
                continue
            return {
                "form": out_form,
                "summary": summary,
                "assumed": assumed,
                "changed": changed_keys(current_form, out_form),
                "attempts": attempt,
            }
        raise Refused(422, "prompt", say("ask_failed"))
