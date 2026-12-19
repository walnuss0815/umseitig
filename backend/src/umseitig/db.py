from collections.abc import Iterable, Iterator
from typing import Annotated, Any
from uuid import UUID

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi import Depends, Request
from sqlalchemy import Engine, create_engine, event, select, update
from sqlalchemy.orm import DeclarativeBase, Session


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
            cursor.execute("PRAGMA busy_timeout=5000")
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
