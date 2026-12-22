"""A client for OpenAI-compatible model servers (llama.cpp, Ollama, vLLM, LM Studio, Jan)."""

import base64
import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import httpx2

from umseitig.ai.prompts import Task

# set by tests to a MockTransport
TRANSPORT: httpx2.BaseTransport | None = None
CONNECT_TIMEOUT = 5.0
# the status page asks on every poll: an address that does not answer must not stall it
STATUS_CONNECT_TIMEOUT = 2.0
# a small model on a CPU needs minutes for one image
READ_TIMEOUT = 900.0
MAX_TOKENS = 4096
# the vision check shows a tiny image, so it should answer far sooner than a reading
VISION_TIMEOUT = 150.0
# what a server may send: a bigger answer is a server gone wrong, or not a model server
MAX_MODELS_BYTES = 1 << 20
MAX_ANSWER_BYTES = 4 << 20
# an event is a few lines; more is not llama.cpp
MAX_EVENT_LINES = 50
MAX_EVENT_BYTES = 64 << 10
# the server is off, still loading its model, or refuses us: a reason to wait, not to give up
WAIT_STATUS = {401, 403, 404, 502, 503, 504}
TRIES = 2


class Unreachable(Exception):
    """The server cannot answer now. The message is for the admin."""


class TooLarge(Exception):
    """The server sent more than it may."""


@dataclass(frozen=True)
class Answer:
    raw: str | None
    result: dict[str, Any] | None
    error: str | None
    duration_ms: int


@contextmanager
def _http(
    url: str, key: str | None, read_timeout: float, connect: float = CONNECT_TIMEOUT
) -> Iterator[httpx2.Client]:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    with httpx2.Client(
        base_url=url.rstrip("/") + "/",
        headers=headers,
        timeout=httpx2.Timeout(read_timeout, connect=connect),
        transport=TRANSPORT,
    ) as http:
        yield http


def _unreachable(error: Exception) -> Unreachable:
    return Unreachable(f"{type(error).__name__}: {error}"[:500])


def root(url: str) -> str:
    """The server's address without `/v1`: llama.cpp serves `/health` and `/models/sse` there."""
    url = url.rstrip("/")
    return url.removesuffix("/v1")


def _body(response: httpx2.Response, cap: int) -> bytes:
    """The body of a streamed response, read up to `cap` bytes."""
    body = bytearray()
    for chunk in response.iter_bytes():
        body += chunk
        if len(body) > cap:
            raise TooLarge
    return bytes(body)


def models(
    url: str, key: str | None, *, timeout: float = 10.0, connect: float = CONNECT_TIMEOUT
) -> list[dict[str, Any]]:
    """The models the server offers, as the server lists them."""
    with _http(url, key, timeout, connect) as http:
        try:
            with http.stream("GET", "models") as response:
                status_code = response.status_code
                body = _body(response, MAX_MODELS_BYTES) if status_code == 200 else b""
        except httpx2.RequestError as error:
            raise _unreachable(error) from error
        except TooLarge:
            raise Unreachable("the list of models is too large") from None
    if status_code != 200:
        raise Unreachable(f"HTTP {status_code}")
    try:
        data = json.loads(body)["data"]
    except ValueError, KeyError, TypeError:
        data = None
    if not isinstance(data, list) or not all(
        isinstance(m, dict) and isinstance(m.get("id"), str) for m in data
    ):
        raise Unreachable("the server does not answer like an OpenAI-compatible server")
    return data


def version_of(entry: dict[str, Any] | None) -> str | None:
    """What identifies the model file: llama.cpp reports its size and parameters, else the date."""
    if entry is None:
        return None
    meta = entry.get("meta")
    if isinstance(meta, dict) and meta.get("size") is not None:
        return f"size={meta['size']},params={meta.get('n_params')}"
    created = entry.get("created")
    return None if created is None else str(created)


def probe(url: str, key: str | None, path: str, *, timeout: float = 3.0) -> int | None:
    """The HTTP status of `GET <root>/<path>`, or None when the server does not answer."""
    with _http(root(url), key, timeout, STATUS_CONNECT_TIMEOUT) as http:
        try:
            with http.stream("GET", path.lstrip("/")) as response:  # the body is not read
                return response.status_code
        except httpx2.RequestError:
            return None


def first_event(url: str, key: str | None, *, timeout: float = 2.0) -> str:
    """The first server-sent event of llama.cpp's `/models/sse`, or "" if none comes in time.

    A new subscriber first gets the last event sent, so one event is the current state. The whole
    read is limited in time, lines and bytes, whatever the server does.
    """
    lines: list[str] = []
    pending = b""
    deadline = time.monotonic() + timeout
    with _http(root(url), key, min(timeout, 2.0), STATUS_CONNECT_TIMEOUT) as http:
        try:
            with http.stream("GET", "models/sse") as response:
                if response.status_code != 200:
                    return ""
                read = 0
                for chunk in response.iter_bytes():
                    read += len(chunk)
                    *complete, pending = (pending + chunk).split(b"\n")
                    for raw in complete:
                        line = raw.decode(errors="replace").rstrip("\r")
                        if line == "" and lines:
                            return "\n".join(lines)
                        lines.append(line)
                        if len(lines) >= MAX_EVENT_LINES:
                            return "\n".join(lines)
                    if read > MAX_EVENT_BYTES or time.monotonic() > deadline:
                        break
        except httpx2.RequestError:
            pass
    return "\n".join(lines)


def _request(model: str, content: list[dict[str, Any]], task: Task | None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0,
        "reasoning_effort": "none",
        "max_tokens": MAX_TOKENS,
    }
    if task is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": task.name, "strict": True, "schema": task.schema},
        }
    return body


def _image(data: bytes, media_type: str) -> dict[str, Any]:
    url = f"data:{media_type};base64,{base64.b64encode(data).decode()}"
    return {"type": "image_url", "image_url": {"url": url}}


def _complete(http: httpx2.Client, body: dict[str, Any]) -> tuple[int, bytes]:
    """The status and body of the answer. Raises `Unreachable`, `TooLarge`, or `ReadTimeout`."""
    try:
        with http.stream("POST", "chat/completions", json=body) as response:
            if response.status_code in WAIT_STATUS:
                raise Unreachable(f"HTTP {response.status_code}")
            return response.status_code, _body(response, MAX_ANSWER_BYTES)
    except httpx2.ReadTimeout:
        raise  # the caller decides: a reading is an error, a vision check is not reachable
    except httpx2.RequestError as error:
        raise _unreachable(error) from error


def _content(body: bytes) -> str | None:
    try:
        content = json.loads(body)["choices"][0]["message"]["content"]
    except ValueError, KeyError, IndexError, TypeError:
        return None
    return content if isinstance(content, str) else None


def _valid(task: Task, raw: str) -> dict[str, Any] | None:
    try:
        return task.answer.model_validate(json.loads(raw)).model_dump()
    except ValueError:  # not JSON, or outside the schema (pydantic's ValidationError is one)
        return None


def ask(
    url: str, key: str | None, model: str, task: Task, prompt: str, image: bytes | None
) -> Answer:
    """Asks the model about one JPEG, or about the text alone; an answer outside the schema is
    asked for once more.

    Raises `Unreachable` when the server cannot be reached or refuses us.
    """
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    if image is not None:
        content.insert(0, _image(image, "image/jpeg"))
    body = _request(model, content, task)
    started = time.monotonic()

    def took() -> int:
        return round((time.monotonic() - started) * 1000)

    raw: str | None = None
    with _http(url, key, READ_TIMEOUT) as http:
        for _ in range(TRIES):
            try:
                status_code, reply = _complete(http, body)
            except httpx2.ReadTimeout:
                return Answer(raw, None, "timeout", took())
            except TooLarge:
                return Answer(None, None, "response_too_large", took())
            if status_code != 200:
                return Answer(
                    reply.decode(errors="replace")[:2000], None, f"http_{status_code}", took()
                )
            raw = _content(reply)
            if raw is None:
                raw = reply.decode(errors="replace")[:2000]
            elif (result := _valid(task, raw)) is not None:
                return Answer(raw, result, None, took())
    return Answer(raw, None, "schema_mismatch", took())


def say(url: str, key: str | None, model: str, image: bytes, question: str) -> str:
    """A free answer about a PNG, for the vision check. Raises `Unreachable`."""
    content = [_image(image, "image/png"), {"type": "text", "text": question}]
    with _http(url, key, VISION_TIMEOUT) as http:
        try:
            _, reply = _complete(http, _request(model, content, None))
        except httpx2.ReadTimeout as error:
            raise _unreachable(error) from error
        except TooLarge:
            raise Unreachable("the answer is too large") from None
    return _content(reply) or ""
