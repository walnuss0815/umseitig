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
# a small model on a CPU needs minutes for one image
READ_TIMEOUT = 900.0
MAX_TOKENS = 4096
# the vision check shows a tiny image, so it should answer far sooner than a reading
VISION_TIMEOUT = 150.0
# the server is off, still loading its model, or refuses us: a reason to wait, not to give up
WAIT_STATUS = {401, 403, 404, 502, 503, 504}
TRIES = 2


class Unreachable(Exception):
    """The server cannot answer now. The message is for the admin."""


@dataclass(frozen=True)
class Answer:
    raw: str | None
    result: dict[str, Any] | None
    error: str | None
    duration_ms: int


@contextmanager
def _http(url: str, key: str | None, read_timeout: float) -> Iterator[httpx2.Client]:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    with httpx2.Client(
        base_url=url.rstrip("/") + "/",
        headers=headers,
        timeout=httpx2.Timeout(read_timeout, connect=CONNECT_TIMEOUT),
        transport=TRANSPORT,
    ) as http:
        yield http


def _unreachable(error: Exception) -> Unreachable:
    return Unreachable(f"{type(error).__name__}: {error}"[:500])


def root(url: str) -> str:
    """The server's address without `/v1`: llama.cpp serves `/health` and `/models/sse` there."""
    url = url.rstrip("/")
    return url.removesuffix("/v1")


def models(url: str, key: str | None, *, timeout: float = 10.0) -> list[dict[str, Any]]:
    """The models the server offers, as the server lists them."""
    with _http(url, key, timeout) as http:
        try:
            response = http.get("models")
        except httpx2.RequestError as error:
            raise _unreachable(error) from error
    if response.status_code != 200:
        raise Unreachable(f"HTTP {response.status_code}")
    try:
        data = response.json()["data"]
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
    with _http(root(url), key, timeout) as http:
        try:
            return http.get(path.lstrip("/")).status_code
        except httpx2.RequestError:
            return None


def first_event(url: str, key: str | None, *, timeout: float = 2.0) -> str:
    """The first server-sent event of llama.cpp's `/models/sse`, or "" if none comes in time.

    A new subscriber first gets the last event sent, so one event is the current state.
    """
    lines: list[str] = []
    with _http(root(url), key, timeout) as http:
        try:
            with http.stream("GET", "models/sse") as response:
                if response.status_code != 200:
                    return ""
                for line in response.iter_lines():
                    if line == "" and lines:
                        break
                    lines.append(line)
        except httpx2.RequestError:
            pass
    return "\n".join(lines)


def _body(model: str, content: list[dict[str, Any]], task: Task | None) -> dict[str, Any]:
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


def _complete(http: httpx2.Client, body: dict[str, Any]) -> httpx2.Response:
    try:
        response = http.post("chat/completions", json=body)
    except httpx2.ReadTimeout:
        raise  # the caller decides: a reading is an error, a vision check is not reachable
    except httpx2.RequestError as error:
        raise _unreachable(error) from error
    if response.status_code in WAIT_STATUS:
        raise Unreachable(f"HTTP {response.status_code}")
    return response


def _content(response: httpx2.Response) -> str | None:
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except ValueError, KeyError, IndexError, TypeError:
        return None
    return content if isinstance(content, str) else None


def _valid(task: Task, raw: str) -> dict[str, Any] | None:
    try:
        return task.answer.model_validate(json.loads(raw)).model_dump()
    except ValueError:  # not JSON, or outside the schema (pydantic's ValidationError is one)
        return None


def ask(url: str, key: str | None, model: str, task: Task, language: str, image: bytes) -> Answer:
    """Asks the model about one JPEG; an answer outside the schema is asked for once more.

    Raises `Unreachable` when the server cannot be reached or refuses us.
    """
    content = [_image(image, "image/jpeg"), {"type": "text", "text": task.prompt(language)}]
    body = _body(model, content, task)
    started = time.monotonic()

    def took() -> int:
        return round((time.monotonic() - started) * 1000)

    raw: str | None = None
    with _http(url, key, READ_TIMEOUT) as http:
        for _ in range(TRIES):
            try:
                response = _complete(http, body)
            except httpx2.ReadTimeout:
                return Answer(raw, None, "timeout", took())
            if response.status_code != 200:
                return Answer(response.text[:2000], None, f"http_{response.status_code}", took())
            raw = _content(response)
            if raw is None:
                raw = response.text[:2000]
            elif (result := _valid(task, raw)) is not None:
                return Answer(raw, result, None, took())
    return Answer(raw, None, "schema_mismatch", took())


def say(url: str, key: str | None, model: str, image: bytes, question: str) -> str:
    """A free answer about a PNG, for the vision check. Raises `Unreachable`."""
    content = [_image(image, "image/png"), {"type": "text", "text": question}]
    with _http(url, key, VISION_TIMEOUT) as http:
        try:
            response = _complete(http, _body(model, content, None))
        except httpx2.ReadTimeout as error:
            raise _unreachable(error) from error
    return _content(response) or ""
