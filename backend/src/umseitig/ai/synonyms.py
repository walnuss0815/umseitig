"""The job `ai.place_synonyms`: which custom place a saved place name without coordinates means.

The name is data from a photograph or a person and is only quoted to the model. The answer is an
id; one that is not a custom place is ignored. The answer is a reading like the others: it only
leads to a suggestion that a person accepts, and the saved name stays.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from umseitig.ai import client, prompts, readers
from umseitig.ai.read import _hold_back
from umseitig.ai.readers_config import api_key
from umseitig.ai.schedule import done
from umseitig.config import get_settings
from umseitig.db import make_engine
from umseitig.jobs.queue import READER_KEY, Priority, enqueue
from umseitig.jobs.registry import register
from umseitig.models import AiReader, Album, CustomPlace, Photo, Reading
from umseitig.places.lookup import exact
from umseitig.places.normalise import place_key

TASK = prompts.PLACE_SYNONYM


@dataclass(frozen=True)
class Question:
    url: str
    model: str
    key: str | None
    prompt: str
    input: str


def _suggest(db: Session, payload: dict[str, Any], dedupe_key: str) -> None:
    key = "photo_id" if "photo_id" in payload else "album_id"
    enqueue(
        db,
        "suggest.photo" if key == "photo_id" else "suggest.album",
        {key: payload[key]},
        priority=Priority.AI,
        dedupe_key=dedupe_key,
    )


def _plan(db: Session, payload: dict[str, Any]) -> Question | None:
    """What to ask, or None when there is nothing to ask: the reader, the target or its name is
    gone, the name has coordinates, the databases know it, or the answer is on file."""
    settings = get_settings()
    reader = db.scalar(select(AiReader).where(AiReader.slot == payload[READER_KEY]))
    if reader is None or not reader.enabled:
        return None
    target: Photo | Album | None = (
        db.get(Photo, UUID(payload["photo_id"]))
        if "photo_id" in payload
        else db.get(Album, UUID(payload["album_id"]))
    )
    if target is None or not target.place_name or target.latitude is not None:
        return None
    queue_key = f"suggest:place:{target.id}:{target.version}"
    if exact(target.place_name, db, places_db=settings.places_db):
        _suggest(db, payload, queue_key)
        return None
    places = list(db.scalars(select(CustomPlace).order_by(CustomPlace.updated_at.desc())))
    if not places:
        return None
    name = place_key(target.place_name)
    # shortcut: deleting a matched place does not re-ask (the stale answer is ignored); a name is
    # asked again only when another place changes, add a trigger on delete if that is missed
    if db.scalar(
        select(Reading.id)
        .where(
            Reading.task == TASK.name,
            Reading.input == name,
            done(),
            Reading.prompt_version == TASK.version(""),
            Reading.created_at >= max(p.updated_at for p in places),
        )
        .limit(1)
    ):
        _suggest(db, payload, queue_key)
        return None
    prompt = prompts.synonym_prompt(
        target.place_name, [(str(p.id), p.name, p.aliases) for p in places]
    )
    return Question(reader.url, reader.model, api_key(settings, reader), prompt, name)


@register("ai.place_synonyms")
def synonym_job(payload: dict[str, Any]) -> None:
    engine = make_engine(get_settings().database_url)
    slot = payload[READER_KEY]
    try:
        with Session(engine) as db, db.begin():
            question = _plan(db, payload)
        if question is None:
            return
        try:
            offered = client.models(question.url, question.key)
            answer = client.ask(
                question.url, question.key, question.model, TASK, question.prompt, None
            )
        except client.Unreachable as error:
            raise _hold_back(engine, slot, error) from error
        version = client.version_of(next((m for m in offered if m["id"] == question.model), None))
        with Session(engine) as db, db.begin():
            reading = Reading(
                input=question.input,
                task=TASK.name,
                reader_slot=slot,
                model=question.model,
                model_version=version,
                prompt_version=TASK.version(""),
                edit_version=0,
                raw_response=answer.raw,
                result=answer.result,
                error=answer.error,
                duration_ms=answer.duration_ms,
            )
            db.add(reading)
            db.flush()
            if reading.result is not None:
                _suggest(db, payload, f"suggest:{reading.id}")
            readers.mark_reachable(db, slot, datetime.now(UTC))
    finally:
        engine.dispose()
