"""The Claude API runner of `trabec draft` and `trabec edit`: one streamed Messages request through
the official `anthropic` SDK (optional extra `agent`).

`trabec.agent.draft.run_agent` picks it when `ANTHROPIC_API_KEY` is set. The key is read by the SDK
alone; nothing here prints or stores it, and an error's text passes `_clean` before it is shown.
"""

from __future__ import annotations

import base64
import io
import os
from pathlib import Path

from trabec.agent.draft import KEY_VAR, SYSTEM, TIMEOUT_S, DraftError, report_usage

API_MODEL = "claude-opus-5-6"
MAX_TOKENS = 64_000  # a large scene is about 10,000 tokens; the rest is room to think
EFFORT = "medium"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
IMAGE_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")  # what the API reads
IMAGE_BYTES = 7_000_000  # the API takes 10 MB of base64, 7.5 MB of file
IMAGE_SIDE = 8000  # its largest width or height
RESIZED_SIDE = 2576  # the long edge the models see; larger is scaled down there anyway


def _clean(text: object) -> str:
    """`text` without the API key, should a server or proxy ever echo it."""
    out, key = str(text), os.environ.get(KEY_VAR, "").strip()
    return out.replace(key, "[key]") if key else out


def image_block(photo: Path) -> dict:
    """The photo as a base64 image block: the file as it is, or a smaller JPEG when it is over
    the API's limits. The type comes from the content, not from the suffix."""
    from PIL import Image, ImageOps

    try:
        data = Path(photo).read_bytes()
        with Image.open(io.BytesIO(data)) as img:
            kind = img.format
            if kind not in IMAGE_FORMATS or len(data) > IMAGE_BYTES or max(img.size) > IMAGE_SIDE:
                small = ImageOps.exif_transpose(img).convert("RGB")
                small.thumbnail((RESIZED_SIDE, RESIZED_SIDE))
                buffer = io.BytesIO()
                small.save(buffer, "JPEG", quality=92)
                data, kind = buffer.getvalue(), "JPEG"
    except (OSError, Image.DecompressionBombError) as err:
        why = getattr(err, "strerror", None) or "not an image this can open"
        raise DraftError(f"cannot read the photo {photo}: {why}") from None
    source = {"type": "base64", "media_type": f"image/{kind.lower()}",
              "data": base64.standard_b64encode(data).decode("ascii")}  # fmt: skip
    return {"type": "image", "source": source}


def run_api(prompt: str, photo: Path | None, client: object = None) -> str:
    """The Claude API's answer to `prompt` and the photo. The model is `TRABEC_AGENT_MODEL`
    (default `API_MODEL`); `client` replaces the SDK's own, for tests. A request a safety
    classifier declines is retried by the API on the model it recommends (`fallbacks`)."""
    try:
        import anthropic
    except ImportError:
        raise DraftError(
            "the Claude API runner needs the anthropic package: uv sync --extra agent "
            "(or set TRABEC_AGENT_RUNNER=claude-code to use Claude Code)"
        ) from None
    model = os.environ.get("TRABEC_AGENT_MODEL") or API_MODEL
    content = [] if photo is None else [image_block(photo)]
    content.append({"type": "text", "text": prompt})
    try:
        client = client or anthropic.Anthropic(timeout=TIMEOUT_S)
        with client.beta.messages.stream(
            model=model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM,
            output_config={"effort": EFFORT},
            betas=[FALLBACK_BETA],
            fallbacks="default",
            messages=[{"role": "user", "content": content}],
        ) as stream:
            message = stream.get_final_message()
    except anthropic.AuthenticationError:
        raise DraftError(f"the Claude API refused the credentials (401); check {KEY_VAR}") from None
    except anthropic.NotFoundError as err:
        raise DraftError(f"the Claude API has no model {model!r}: {_clean(err.message)}") from None
    except anthropic.RateLimitError as err:
        raise DraftError(f"the Claude API's rate limit is reached: {_clean(err.message)}") from None
    except anthropic.APIStatusError as err:
        why = f"{err.status_code}: {_clean(err.message)}"
        raise DraftError(f"the Claude API failed ({why})") from None
    except anthropic.APITimeoutError:
        raise DraftError(f"the Claude API did not answer within {TIMEOUT_S:g} s") from None
    except anthropic.APIConnectionError:
        raise DraftError("cannot reach the Claude API; check the network") from None
    except Exception as err:  # noqa: BLE001 - no credentials, a malformed key: name the type only
        raise DraftError(
            f"the Claude API call could not be made ({type(err).__name__}); is {KEY_VAR} set?"
        ) from None
    report_usage(message.model, message.usage.to_dict())
    if message.stop_reason == "refusal":
        category = getattr(message.stop_details, "category", None) or "no category given"
        raise DraftError(f"the model declined the request ({category})")
    if message.stop_reason == "max_tokens":
        raise DraftError(f"the model's answer was cut off at {MAX_TOKENS} tokens")
    # after a fallback mid-answer the next model continues the first one's text: join every block
    return "".join(block.text for block in message.content if block.type == "text")
