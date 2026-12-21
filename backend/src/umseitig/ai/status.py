import json
import time
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from umseitig.ai import client
from umseitig.ai.readers_config import api_key
from umseitig.config import Settings
from umseitig.models import AiReader, Job

READY = {"loaded", "sleeping"}
# how long what a server answered is believed: many people may have the page open
CACHE_SECONDS = 5.0
CACHE: dict[str, tuple[float, tuple[str, float | None]]] = {}
clock = time.monotonic


def parse_event(text: str) -> tuple[str, float | None]:
    """The state and progress (0 to 1) a llama.cpp `/models/sse` event tells.

    State is `downloading`, `loading`, `ready` or `failed`; no or an unknown event is `loading`.
    """
    data: Any = None
    for line in text.splitlines():
        if line.startswith("data:"):
            try:
                data = json.loads(line.removeprefix("data:"))
            except ValueError:
                pass
            break
    if not isinstance(data, dict) or not isinstance(data.get("data"), dict):
        return "loading", None
    body = data["data"]
    if data.get("event") == "download_progress":
        files = [f for f in body.values() if isinstance(f, dict)]
        total = sum(f.get("total") or 0 for f in files)
        done = sum(f.get("done") or 0 for f in files)
        return "downloading", (done / total if total > 0 else None)
    status = body.get("status")
    if status in READY:
        return "ready", None
    if status == "unloaded":
        return "failed", None
    progress = body.get("progress")
    value = progress.get("value") if isinstance(progress, dict) else None
    return "loading", value if isinstance(value, int | float) else None


def server_state(reader: AiReader, key: str | None) -> tuple[str, float | None]:
    """What the server is doing, as it was a few seconds ago at most: `unreachable`, or a state
    of `parse_event`."""
    cached = CACHE.get(reader.url)
    if cached is not None and clock() - cached[0] < CACHE_SECONDS:
        return cached[1]
    state = _ask_server(reader, key)
    CACHE[reader.url] = (clock(), state)
    return state


def _ask_server(reader: AiReader, key: str | None) -> tuple[str, float | None]:
    health = client.probe(reader.url, key, "health")
    if health is None:
        return "unreachable", None
    if health == 200:
        return "ready", None
    if health == 503:  # llama.cpp while it downloads or loads its model
        return parse_event(client.first_event(reader.url, key))
    try:  # no /health: not llama.cpp, so being able to list models is as good as ready
        client.models(reader.url, key, timeout=3.0, connect=client.STATUS_CONNECT_TIMEOUT)
    except client.Unreachable:
        return "unreachable", None
    return "ready", None


def reader_status(
    slot: str, reader: AiReader | None, settings: Settings, now: datetime
) -> dict[str, Any]:
    if reader is None:
        return {"slot": slot, "configured": False, "state": "off"}
    state, progress = server_state(reader, api_key(settings, reader))
    return {
        "slot": slot,
        "configured": True,
        "enabled": reader.enabled,
        "from_config": reader.from_config,
        "model": reader.model,
        "state": state,
        "progress": progress,
        "reachable": state != "unreachable",
        "waiting": reader.next_try_at is not None and reader.next_try_at > now,
        "next_try_at": reader.next_try_at,
        "last_seen_at": reader.last_seen_at,
        "last_error": reader.last_error,
    }


def queue_counts(db: Session) -> dict[str, int]:
    rows = {
        state: count
        for state, count in db.execute(
            select(Job.state, func.count())
            .where(Job.type.like("ai.%"), Job.state.in_(("queued", "running", "failed")))
            .group_by(Job.state)
        )
    }
    return {state: rows.get(state, 0) for state in ("queued", "running", "failed")}
