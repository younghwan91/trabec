"""`trabec.agent.api`: the Claude API runner, against a fake SDK and, where the real one is
installed, against its client over a fake transport. No test sends anything."""

import base64
import io
import json
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from trabec.agent import api
from trabec.agent import draft as d

KEY = "sk-ant-test-not-a-real-key"


class ApiError(Exception):
    def __init__(self, message="", status_code=500):
        super().__init__(message)
        self.message, self.status_code = message, status_code


def _sdk():
    """The names of the `anthropic` package that the runner uses."""
    status = type("APIStatusError", (ApiError,), {})
    connection = type("APIConnectionError", (ApiError,), {})
    names = {n: type(n, (status,), {}) for n in
             ("AuthenticationError", "NotFoundError", "RateLimitError")}  # fmt: skip
    return SimpleNamespace(APIStatusError=status, APIConnectionError=connection, **names,
                           APITimeoutError=type("APITimeoutError", (connection,), {}))  # fmt: skip


@pytest.fixture
def sdk(monkeypatch):
    fake = _sdk()
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    return fake


def text(*parts):
    return [SimpleNamespace(type="text", text=p) for p in parts]


class Client:
    """Records the request; answers with `message` or raises `error`."""

    def __init__(self, content=(), stop_reason="end_turn", error=None, details=None):
        usage = {"input_tokens": 12, "output_tokens": 34, "cache_read_input_tokens": 5}
        self.message = SimpleNamespace(
            model="served-model", content=list(content), stop_reason=stop_reason,
            stop_details=details, usage=SimpleNamespace(to_dict=lambda: usage),
        )  # fmt: skip
        self.error, self.sent = error, None
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self.stream))

    def stream(self, **request):
        self.sent = request
        if self.error:
            raise self.error
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.message


def test_the_answer_is_the_text_blocks_and_the_usage_goes_to_stderr(sdk, capsys):
    thinking = SimpleNamespace(type="thinking", thinking="hm")
    client = Client([thinking, *text("schema: ", "x")])
    assert api.run_api("the prompt", None, client) == "schema: x"
    sent = client.sent
    assert sent["model"] == api.API_MODEL and sent["system"] == d.SYSTEM
    assert sent["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "the prompt"}]}
    ]
    got = capsys.readouterr()
    assert got.out == ""
    for part in ("served-model", "input 12", "cache read 5", "output 34"):
        assert part in got.err


def test_the_model_comes_from_the_environment(sdk, monkeypatch):
    monkeypatch.setenv("TRABEC_AGENT_MODEL", "some-model")
    client = Client(text("a"))
    api.run_api("p", None, client)
    assert client.sent["model"] == "some-model"


def test_a_photo_goes_first_with_the_type_of_its_content(sdk, tmp_path):
    photo = tmp_path / "wrong_suffix.jpg"
    Image.new("RGB", (8, 6), "red").save(photo, "PNG")
    client = Client(text("a"))
    api.run_api("p", photo, client)
    image, words = client.sent["messages"][0]["content"]
    assert image["source"]["media_type"] == "image/png" and words["text"] == "p"
    assert base64.b64decode(image["source"]["data"]) == photo.read_bytes()


def test_a_photo_over_the_limits_is_made_smaller(tmp_path, monkeypatch):
    photo = tmp_path / "big.png"
    Image.new("RGB", (3000, 1500), "red").save(photo)
    monkeypatch.setattr(api, "IMAGE_BYTES", 10)
    source = api.image_block(photo)["source"]
    assert source["media_type"] == "image/jpeg"
    with Image.open(io.BytesIO(base64.b64decode(source["data"]))) as img:
        assert max(img.size) == api.RESIZED_SIDE
    photo.write_bytes(b"x")
    with pytest.raises(d.DraftError, match="big.png"):
        api.image_block(photo)


@pytest.mark.parametrize(
    ("name", "says"),
    [("AuthenticationError", "401"), ("NotFoundError", "model"), ("RateLimitError", "rate limit"),
     ("APIStatusError", "500"), ("APITimeoutError", "did not answer"),
     ("APIConnectionError", "network"), (None, "ValueError")],
)  # fmt: skip
def test_no_failure_shows_the_key(sdk, capsys, name, says):
    make = getattr(sdk, name) if name else ValueError
    with pytest.raises(d.DraftError, match=says) as err:
        api.run_api("p", None, Client(error=make(f"bad header Bearer {KEY}")))
    assert KEY not in str(err.value)
    assert err.value.__suppress_context__ and err.value.__cause__ is None
    got = capsys.readouterr()
    assert KEY not in got.out + got.err


@pytest.mark.parametrize(
    ("stop", "details", "says"),
    [("refusal", SimpleNamespace(category="cyber"), "declined.*cyber"),
     ("refusal", None, "declined"), ("max_tokens", None, "cut off")],
)  # fmt: skip
def test_an_answer_that_is_not_one_is_an_error(sdk, stop, details, says):
    with pytest.raises(d.DraftError, match=says):
        api.run_api("p", None, Client(text("half"), stop, details=details))


def test_a_missing_package_says_how_to_get_it(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)
    with pytest.raises(d.DraftError, match="--extra agent.*claude-code"):
        api.run_api("p", None)


@pytest.mark.parametrize(
    ("key", "runner", "picks"),
    [(None, None, "claude"), ("", None, "claude"), (KEY, None, "api"),
     (KEY, "claude-code", "claude"), (None, "api", "api")],
)  # fmt: skip
def test_which_runner_answers(monkeypatch, key, runner, picks):
    monkeypatch.setattr(d, "run_claude", lambda prompt, photo: "claude")
    monkeypatch.setattr(api, "run_api", lambda prompt, photo: "api")
    for name, value in (("ANTHROPIC_API_KEY", key), ("TRABEC_AGENT_RUNNER", runner)):
        if value is not None:
            monkeypatch.setenv(name, value)
    assert d.run_agent("p", None) == picks


def test_an_unknown_runner_is_named(monkeypatch):
    monkeypatch.setenv("TRABEC_AGENT_RUNNER", "gpt")
    with pytest.raises(d.DraftError, match="claude-code.*'gpt'"):
        d.run_agent("p", None)


def _events(*texts):
    """A streamed answer as the API sends it, one text delta per part."""
    usage = {"input_tokens": 3, "output_tokens": 1}
    message = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "served",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": usage,
    }
    yield {"type": "message_start", "message": message}
    yield {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}
    for t in texts:
        yield {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": t},
        }
    yield {"type": "content_block_stop", "index": 0}
    yield {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
           "usage": {"output_tokens": 7}}  # fmt: skip
    yield {"type": "message_stop"}


def test_the_real_sdk_accepts_the_request(monkeypatch, capsys):
    """The installed SDK builds the request and reads a streamed answer and a 401."""
    anthropic = pytest.importorskip("anthropic")
    httpx = pytest.importorskip("httpx2")
    seen = []

    def reply(request):
        seen.append(request)
        body = "".join(
            f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in _events("a: ", "1")
        )
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    def client(handler):
        http = anthropic.DefaultHttpxClient(transport=httpx.MockTransport(handler))
        return anthropic.Anthropic(api_key=KEY, http_client=http, max_retries=0)

    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    assert api.run_api("the prompt", None, client(reply)) == "a: 1"
    sent = json.loads(seen[0].content)
    assert sent["fallbacks"] == "default" and sent["stream"] is True
    assert sent["output_config"] == {"effort": api.EFFORT}
    assert api.FALLBACK_BETA in seen[0].headers["anthropic-beta"]
    err = capsys.readouterr().err
    assert "input 3" in err and "output 7" in err and KEY not in err

    error = {"type": "error", "error": {"type": "authentication_error", "message": f"no {KEY}"}}
    with pytest.raises(d.DraftError, match="401") as caught:
        api.run_api("p", None, client(lambda request: httpx.Response(401, json=error)))
    assert KEY not in str(caught.value)
