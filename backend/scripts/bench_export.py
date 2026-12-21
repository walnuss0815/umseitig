"""Time a folder export of rendered scans, with the peak memory of this process and its children.

    python scripts/bench_export.py WORK_DIR [--photos N] [--parallel 1,4,8]

Makes N JPEGs of 10x15 cm at 600 dpi (3543x2362 px) in WORK_DIR/data, rotates every front so each
photo is rendered rather than copied, and exports them to WORK_DIR/export once per parallel value
(the target setting `parallel_exports`; code from before that setting ignores it). Prints one line
per value. Not part of the package, not run in CI.
"""

import argparse
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy
from PIL import Image
from sqlalchemy.orm import Session

from umseitig.auth.passwords import hash_password
from umseitig.config import Settings
from umseitig.db import make_engine, migrate
from umseitig.export.job import run_batch
from umseitig.export.runs import create_run
from umseitig.models import ExportTarget, Photo, PhotoSide, SourceFile, User
from umseitig.storage.originals import store_original

WIDTH, HEIGHT = 3543, 2362
MAX_BYTES = 300 * 1024 * 1024
SAMPLE_SECONDS = 0.2


def make_jpeg(path: Path, noise: numpy.ndarray, shift: int) -> None:
    x = numpy.linspace(0, 255, WIDTH, dtype=numpy.float32)[None, :]
    y = numpy.linspace(0, 255, HEIGHT, dtype=numpy.float32)[:, None]
    base = numpy.stack([x + 0 * y, y + 0 * x, (x + y) / 2], axis=-1)
    pixels = numpy.clip(base + numpy.roll(noise, shift, axis=0), 0, 255).astype(numpy.uint8)
    Image.fromarray(pixels).save(path, quality=90, dpi=(600, 600))


def seed(db: Session, settings: Settings, work: Path, count: int) -> list[Photo]:
    user = User(
        username="bench",
        display_name="Bench",
        password_hash=hash_password("password123"),
        role="admin",
        language="en",
    )
    db.add(user)
    rng = numpy.random.default_rng(1)
    noise = rng.normal(0, 8, (HEIGHT, WIDTH, 3)).astype(numpy.float32)
    photos = []
    for i in range(count):
        image = work / "source.jpg"
        make_jpeg(image, noise, i * 7)
        stored = store_original(settings.data_dir, image, max_bytes=MAX_BYTES)
        source = SourceFile(
            channel="upload",
            original_name=f"bench-{i}.jpg",
            state="imported",
            stored_relpath=stored.relpath,
            media_type=stored.media_type,
            sha256=stored.sha256,
            size_bytes=stored.size,
        )
        db.add(source)
        db.flush()
        photo = Photo(
            visible=True,
            date_value=datetime(1974, 6, 14) + timedelta(days=i),
            date_precision="day",
        )
        db.add(photo)
        db.flush()
        db.add(
            PhotoSide(
                source_file_id=source.id,
                page_index=0,
                kind="front",
                photo_id=photo.id,
                width=WIDTH,
                height=HEIGHT,
                rotation=90,
                edit_version=1,
            )
        )
        photos.append(photo)
    db.commit()
    image.unlink()
    return photos


def rss_mib(pid: int) -> float:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass
    return 0.0


def tree_rss_mib() -> float:
    """Resident memory of this process and everything it started."""
    parent_of = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                stat = Path(f"/proc/{entry}/stat").read_text()
            except OSError:
                continue
            parent_of[int(entry)] = int(stat.rsplit(")", 1)[1].split()[1])
    members, grew = {os.getpid()}, True
    while grew:
        found = {pid for pid, parent in parent_of.items() if parent in members} - members
        members |= found
        grew = bool(found)
    return sum(rss_mib(pid) for pid in members)


def sample(stop: threading.Event, peak: list[float]) -> None:
    while not stop.wait(SAMPLE_SECONDS):
        peak[0] = max(peak[0], tree_rss_mib())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("--photos", type=int, default=500)
    parser.add_argument("--parallel", default="1,4,8")
    args = parser.parse_args()
    work = args.work_dir
    settings = Settings(secret_key="x" * 32, data_dir=work / "data", export_dir=work / "export")
    for directory in (settings.data_dir, settings.export_dir):
        directory.mkdir(parents=True, exist_ok=True)
    migrate(settings.database_url)
    engine = make_engine(settings.database_url)
    with Session(engine) as db:
        photos = seed(db, settings, work, args.photos)
        user = db.query(User).one()
        for lanes in (int(n) for n in args.parallel.split(",")):
            target = ExportTarget(
                name=f"p{lanes}",
                type="folder",
                settings={"subfolder": f"p{lanes}", "parallel_exports": lanes},
            )
            db.add(target)
            db.flush()
            run = create_run(db, user, target, photos, album_id=None, send_anyway=True)
            db.commit()
            stop, peak = threading.Event(), [0.0]
            sampler = threading.Thread(target=sample, args=(stop, peak))
            sampler.start()
            started = time.perf_counter()
            while run_batch(engine, settings, run.id):
                pass
            seconds = time.perf_counter() - started
            stop.set()
            sampler.join()
            print(
                f"parallel={lanes} photos={args.photos} seconds={seconds:.1f} "
                f"peak_rss_mib={round(peak[0])}",
                flush=True,
            )
    engine.dispose()


if __name__ == "__main__":
    main()
