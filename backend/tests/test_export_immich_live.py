"""Against a real Immich: `backend/tests/immich/` starts one (v3.4 or v4.0) and prints an API key.

UMSEITIG_TEST_IMMICH_URL=http://localhost:2283 UMSEITIG_TEST_IMMICH_KEY=... pytest -m immich
"""

import datetime as dt
import os
import secrets as randoms
import uuid
from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.exporthelpers import seed_photo
from tests.test_export_immich import album, items, run_all, run_row, start
from umseitig.config import Settings
from umseitig.export import secrets
from umseitig.models import ExportItem, ExportTarget, Photo

# read now: the autouse fixture of conftest.py removes UMSEITIG_* from the environment
URL = os.environ.get("UMSEITIG_TEST_IMMICH_URL", "")
KEY = os.environ.get("UMSEITIG_TEST_IMMICH_KEY", "")

pytestmark = [
    pytest.mark.immich,
    pytest.mark.timeout(300),  # talks to a real Immich over the network
    pytest.mark.skipif(
        not (URL and KEY), reason="UMSEITIG_TEST_IMMICH_URL and UMSEITIG_TEST_IMMICH_KEY not set"
    ),
]


def unique_photo(db: Session, settings: Settings, folder: Path, day: int) -> Photo:
    """A photo no earlier run of this test has sent, as Immich would call it a duplicate."""
    path = folder / f"live-{uuid.uuid4()}.jpg"
    Image.new("RGB", (64, 48), tuple(randoms.token_bytes(3))).save(path, quality=92)
    return seed_photo(
        db, settings, path, date_value=dt.datetime(1974, 6, day, 12), date_precision="day"
    )


def test_three_photos_twice(
    db: Session,
    engine: Engine,
    settings: Settings,
    tmp_path: Path,
    client: TestClient,
    login_as: Callable[[str], TestClient],
) -> None:
    target = ExportTarget(
        name="Immich",
        type="immich",
        settings={"url": URL},
        secret=secrets.encrypt(settings, KEY),
    )
    db.add(target)
    db.commit()
    admin = login_as("admin")
    check = admin.post(f"/api/v1/targets/{target.id}/check").json()
    assert check["ok"] is True, check
    assert check["missing_permissions"] == []

    name = f"Umseitig test {uuid.uuid4()}"
    photos = [unique_photo(db, settings, tmp_path, day) for day in (1, 2, 3)]

    album_id = album(db, name)
    first = start(admin, target, photos, album_id=album_id)
    run_all(engine, settings, first)
    rows = items(db, first)
    assert [r.state for r in rows] == ["done"] * 3, [(r.state, r.error) for r in rows]
    assert run_row(db, first).state == "done"
    sent = {r.remote_id or "" for r in rows}
    assert len(sent) == 3

    second = start(admin, target, photos, album_id=album_id, send_anyway=True)
    run_all(engine, settings, second)
    again = items(db, second)
    assert [r.state for r in again] == ["already_there"] * 3, [(r.state, r.error) for r in again]
    assert {r.remote_id for r in again} == sent

    found = httpx2.get(
        f"{URL}/api/albums",
        params={"name": name, "isOwned": "true"},
        headers={"x-api-key": KEY},
        timeout=30,
    ).json()
    assert len(found) == 1  # the second run reused the album
    # the key may not read assets, so the album can only be asked how many it holds
    assert found[0]["assetCount"] == 3

    # a photo without an album is done once Immich has it, and a try that died after sending
    # finds the asset again by its checksum
    loose = start(admin, target, [unique_photo(db, settings, tmp_path, 4)])
    run_all(engine, settings, loose)
    [row] = items(db, loose)
    assert (row.state, row.album_name) == ("done", None), row.error
    asset_id = row.remote_id
    run = run_row(db, loose)
    run.state = "running"
    [row] = db.scalars(select(ExportItem).where(ExportItem.run_id == run.id))
    row.state, row.remote_id = "waiting", None
    db.commit()
    run_all(engine, settings, loose)
    [row] = items(db, loose)
    assert (row.state, row.remote_id) == ("already_there", asset_id)
