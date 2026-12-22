"""Against a real Immich: `backend/tests/immich/` starts one (v3.4 or v4.0) and prints an API key.

UMSEITIG_TEST_IMMICH_URL=http://localhost:2283 UMSEITIG_TEST_IMMICH_KEY=... pytest -m immich
"""

import datetime as dt
import os
import secrets as randoms
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from tests.exporthelpers import add_back, seed_photo
from tests.test_export_immich import album, items, run_all, run_row, start
from umseitig.config import Settings
from umseitig.export import secrets
from umseitig.library.dates import parse_date
from umseitig.library.history import side_of
from umseitig.models import Album, ExportItem, ExportTarget, Photo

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


# the account backend/tests/immich/setup.sh creates: the export key may not read assets
ADMIN = {"email": "admin@umseitig.test", "password": "umseitig-test-password"}
SETTLE_SECONDS = 60  # Immich reads a file's metadata in a background job


def unique_image(folder: Path) -> Path:
    """A picture no earlier run of these tests has sent, as Immich would call it a duplicate."""
    path = folder / f"live-{uuid.uuid4()}.jpg"
    Image.new("RGB", (64, 48), tuple(randoms.token_bytes(3))).save(path, quality=92)
    return path


def unique_photo(db: Session, settings: Settings, folder: Path, day: int) -> Photo:
    return seed_photo(
        db,
        settings,
        unique_image(folder),
        date_value=dt.datetime(1974, 6, day, 12),
        date_precision="day",
    )


@pytest.fixture
def live_target(db: Session, settings: Settings) -> ExportTarget:
    target = ExportTarget(
        name="Immich", type="immich", settings={"url": URL}, secret=secrets.encrypt(settings, KEY)
    )
    db.add(target)
    db.commit()
    return target


def immich_token() -> str:
    """A session of the admin account; works only on an Immich prepared by tests/immich/setup.sh."""
    response = httpx2.post(f"{URL}/api/auth/login", json=ADMIN, timeout=30)
    response.raise_for_status()
    return str(response.json()["accessToken"])


def immich_get(token: str, path: str) -> Any:
    response = httpx2.get(f"{URL}{path}", headers={"authorization": f"Bearer {token}"}, timeout=30)
    response.raise_for_status()
    return response.json()


def settled(token: str, asset_id: str, check: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """The asset once `check` passes on it; the last failure after SETTLE_SECONDS."""
    deadline = time.monotonic() + SETTLE_SECONDS
    while True:
        try:
            asset: dict[str, Any] = immich_get(token, f"/api/assets/{asset_id}")
            check(asset)
            return asset
        except Exception:  # before Immich has read the file, lookups raise KeyError or TypeError
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def instant(exif: dict[str, Any]) -> dt.datetime:
    """`dateTimeOriginal` as a moment; until Immich has read the file it is null and this raises."""
    return dt.datetime.fromisoformat(exif["dateTimeOriginal"])


def test_three_photos_twice(
    db: Session,
    engine: Engine,
    settings: Settings,
    tmp_path: Path,
    client: TestClient,
    login_as: Callable[[str], TestClient],
    live_target: ExportTarget,
) -> None:
    target = live_target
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


DESCRIPTION = "\n".join(
    [
        "Omas Garten in Schlesien",
        "Tante Erna und Jürgen, Sommer 74",
        "Onkel Günter",  # the names the back text does not contain
        "Zwei Frauen vor dem Gartenhäuschen",
        "Datum: Sommer 1974 (ungefähr)",
    ]
)
ALBUM_TEXT = "Umschlag „Sommer 74“\nZeitraum: Sommer 1974 (ungefähr)\nOrt: Schlesien\n{notes}"


def test_every_field_arrives_where_the_table_says(
    db: Session,
    engine: Engine,
    settings: Settings,
    tmp_path: Path,
    live_target: ExportTarget,
    login_as: Callable[[str], TestClient],
) -> None:
    """Each row of the Immich field table in the M11 decisions, read back through the API."""
    summer = parse_date("Sommer 1974", today=dt.date(2026, 12, 22))
    assert summer.value is not None
    taken = summer.value.isoformat()  # a season is its first day at noon
    full = seed_photo(
        db,
        settings,
        unique_image(tmp_path),
        tags=("Großmutter", "Ausflüge/Ostsee"),
        date_value=summer.value,
        date_precision=summer.precision,
        date_approximate=summer.approximate,
        date_text=summer.text,
        own_description="Omas Garten in Schlesien",
        back_text="Tante Erna und Jürgen, Sommer 74",
        back_names="Tante Erna\nJürgen\nOnkel Günter",
        caption="Zwei Frauen vor dem Gartenhäuschen",
        place_name="Breslau",
        latitude=51.1079,
        longitude=17.0385,
    )
    add_back(db, settings, full, unique_image(tmp_path), quality_total=0.31)
    front = side_of(full, "front")
    assert front is not None
    front.quality_total = 0.87
    evening = seed_photo(
        db,
        settings,
        unique_image(tmp_path),
        date_value=dt.datetime(1974, 6, 14, 19),
        date_precision="part_of_day",
        latitude=35.6762,  # Tokyo
        longitude=139.6503,
    )
    month = seed_photo(
        db,
        settings,
        unique_image(tmp_path),
        date_value=dt.datetime(1974, 3, 1, 12),
        date_precision="month",
        latitude=22.5726,  # Kolkata
        longitude=88.3639,
    )
    undated = seed_photo(
        db,
        settings,
        unique_image(tmp_path),
        scanned_at=dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC),
    )
    name = f"Umschläge {uuid.uuid4()}"
    envelope = Album(
        name=name,
        description="Umschlag „Sommer 74“",
        notes="Rückseite verblasst",
        period_text="Sommer 1974",
        period_start=dt.date(1974, 6, 1),
        period_end=dt.date(1974, 8, 31),
        place_name="Schlesien",
        latitude=51.0,
        longitude=17.0,
    )
    db.add(envelope)
    db.commit()
    token = immich_token()
    images_before = immich_get(token, "/api/assets/statistics")["images"]

    admin = login_as("admin")
    run = start(admin, live_target, [full, evening, month, undated], album_id=str(envelope.id))
    run_all(engine, settings, run)
    rows = items(db, run)
    assert [r.state for r in rows] == ["done"] * 4, [(r.state, r.error) for r in rows]
    remote = {r.photo_id: str(r.remote_id) for r in rows}

    def check_full(asset: dict[str, Any]) -> None:
        exif = asset["exifInfo"]
        # the shown time keeps the written wall clock, also with the place's time zone
        assert asset["localDateTime"].startswith(taken)
        # only the EXIF tag and the place give this instant: the upload's fileCreatedAt is 12:00Z
        assert instant(exif) == dt.datetime(1974, 6, 1, 11, tzinfo=dt.UTC)
        assert exif["timeZone"] == "Europe/Warsaw"
        assert exif["description"] == DESCRIPTION
        assert abs(exif["latitude"] - 51.1079) < 1e-5
        assert abs(exif["longitude"] - 17.0385) < 1e-5
        # documents the "No" row of the table; also true while reverse geocoding is off
        assert exif["city"] != "Breslau"
        assert {t["value"] for t in asset["tags"]} == {"Großmutter", "Ausflüge/Ostsee"}
        [nested] = [t for t in asset["tags"] if t["value"] == "Ausflüge/Ostsee"]
        assert nested["name"] == "Ostsee"
        assert nested.get("parentId")
        assert exif["rating"] is None  # the scan quality is never exported

    def check_evening(asset: dict[str, Any]) -> None:
        assert asset["localDateTime"].startswith("1974-06-14T19:00:00")
        # 19:00 without a zone, read in the zone of the place (JST); fileCreatedAt says 19:00Z
        assert instant(asset["exifInfo"]) == dt.datetime(1974, 6, 14, 10, tzinfo=dt.UTC)
        # the album's fields reach the album, never a photo's description
        assert asset["exifInfo"]["description"] == "Datum: 14. Juni 1974, abends (Tageszeit)"
        assert asset.get("tags", []) == []

    def check_month(asset: dict[str, Any]) -> None:
        assert asset["localDateTime"].startswith("1974-03-01T12:00:00")
        # 12:00 in the zone of the place (IST, +5:30); fileCreatedAt says 12:00Z
        assert instant(asset["exifInfo"]) == dt.datetime(1974, 3, 1, 6, 30, tzinfo=dt.UTC)

    def check_undated(asset: dict[str, Any]) -> None:
        assert asset["localDateTime"].startswith("2026-01-02T03:04:05")
        assert [t["value"] for t in asset["tags"]] == ["Datum unbekannt"]
        assert not asset["exifInfo"]["description"]

    settled(token, remote[full.id], check_full)
    settled(token, remote[evening.id], check_evening)
    settled(token, remote[month.id], check_month)
    settled(token, remote[undated.id], check_undated)
    # four photos, four images: the back never becomes an asset
    assert immich_get(token, "/api/assets/statistics")["images"] == images_before + 4

    def immich_album() -> dict[str, Any]:
        response = httpx2.get(
            f"{URL}/api/albums",
            params={"name": name, "isOwned": "true"},
            headers={"x-api-key": KEY},
            timeout=30,
        )
        response.raise_for_status()
        [found] = response.json()
        return dict(found)

    made = immich_album()
    assert made["albumName"] == name
    assert made["description"] == ALBUM_TEXT.format(notes="Rückseite verblasst")
    assert made["assetCount"] == 4

    envelope.notes = "Rückseite verblasst, Ecke geknickt"
    db.commit()
    again = start(admin, live_target, [full], album_id=str(envelope.id), send_anyway=True)
    run_all(engine, settings, again)
    assert [r.state for r in items(db, again)] == ["already_there"]
    updated = immich_album()
    assert updated["description"] == ALBUM_TEXT.format(notes="Rückseite verblasst, Ecke geknickt")
    assert updated["assetCount"] == 4
    assert immich_get(token, "/api/assets/statistics")["images"] == images_before + 4
