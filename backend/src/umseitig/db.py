import logging
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Annotated, Any
from uuid import UUID

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi import Depends, Request
from sqlalchemy import Engine, create_engine, event, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> Engine:
    engine = create_engine(url)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.close()

    return engine


def get_db(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def lock_rows(db: Session, model: Any, ids: Iterable[UUID]) -> list[Any]:
    """The rows, locked in ascending id order and read after the lock, so they are current.

    SQLite ignores row locks and only takes its write lock at the first write, so it gets a no-op
    UPDATE first.
    """
    wanted = sorted(set(ids))
    if not wanted:
        return []
    if db.get_bind().dialect.name == "sqlite":
        db.execute(
            update(model)
            .where(model.id.in_(wanted))
            .values(id=model.id, updated_at=model.updated_at)
            .execution_options(synchronize_session=False)
        )
    return list(
        db.scalars(
            select(model)
            .where(model.id.in_(wanted))
            .order_by(model.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )


def dialect_insert(db: Session) -> Any:
    """`insert` of the session's dialect, the one with `on_conflict_do_*`."""
    return sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgresql_insert


# scope="function" commits before the response is sent; the default scope commits after it.
DbSession = Annotated[Session, Depends(get_db, scope="function")]


def _config(url: str | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", "umseitig:migrations")
    config.attributes["url"] = url
    return config


def migrate(url: str) -> None:
    command.upgrade(_config(url), "head")


def check_migrations(engine: Engine) -> bool:
    head = ScriptDirectory.from_config(_config()).get_current_head()
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision() == head


def is_ahead_of_head(engine: Engine) -> bool:
    """True if the database is at a revision this image does not know, e.g. after a rollback."""
    known = {script.revision for script in ScriptDirectory.from_config(_config()).walk_revisions()}
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    return current is not None and current not in known


def wait_for_head(
    url: str,
    *,
    poll: float = 5.0,
    sleep: Callable[[float], object] = time.sleep,
    stop: threading.Event | None = None,
) -> bool:
    """Blocks until the database is at the head revision, e.g. while the server migrates it.

    Returns False if `stop` was set first. Pass `sleep=stop.wait` so a signal ends the wait at once.
    """
    engine = make_engine(url)
    try:
        attempt = 0
        last_error = "none yet"
        while True:
            if stop is not None and stop.is_set():
                return False
            try:
                if check_migrations(engine):
                    return True
            except SQLAlchemyError as error:
                last_error = type(error).__name__  # not reachable yet
            if attempt % 12 == 0:
                log.info(
                    "waiting for the database migrations to reach the head revision "
                    "(last error: %s)",
                    last_error,
                )
            sleep(poll)
            attempt += 1
    finally:
        engine.dispose()
