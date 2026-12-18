from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from umseitig.auth.deps import public
from umseitig.db import check_migrations

router = APIRouter(prefix="/health", dependencies=[Depends(public)])


@router.get("/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def ready(request: Request) -> dict[str, str]:
    engine = request.app.state.engine
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        migrated = check_migrations(engine)
    except SQLAlchemyError:
        migrated = False
    if not migrated:
        raise HTTPException(status_code=503, detail="database not ready")
    return {"status": "ok"}
