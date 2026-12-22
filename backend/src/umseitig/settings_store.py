import uuid
from typing import Any

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from umseitig.models import AppSetting, now


def get_setting(db: Session, key: str, default: Any) -> Any:
    row = db.get(AppSetting, key, populate_existing=True)
    return default if row is None else row.value


def set_setting(db: Session, key: str, value: Any, user_id: uuid.UUID | None) -> None:
    # an upsert: two first saves at once must not fail on the primary key
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgresql_insert
    stamp = now()
    db.execute(
        insert(AppSetting)
        .values(key=key, value=value, updated_by=user_id, created_at=stamp, updated_at=stamp)
        .on_conflict_do_update(
            index_elements=["key"],
            set_={"value": value, "updated_by": user_id, "updated_at": stamp},
        )
    )


def delete_setting(db: Session, key: str) -> None:
    db.execute(delete(AppSetting).where(AppSetting.key == key))
