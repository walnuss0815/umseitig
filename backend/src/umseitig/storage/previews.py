import io
import multiprocessing
import os
import uuid
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from PIL import Image, ImageCms, ImageOps

from umseitig.config import get_settings
from umseitig.jobs.registry import register

SIZES = (400, 2048)


def preview_relpaths(side_id: UUID, edit_version: int) -> dict[str, str]:
    base = f"previews/{side_id.hex[:2]}/{side_id.hex[2:4]}/{side_id}-{edit_version}"
    return {
        "400": f"{base}-400.webp",
        "2048": f"{base}-2048.webp",
        "full": f"{base}-full.jpg",
    }


def _to_srgb(image: Image.Image) -> Image.Image:
    if image.mode == "I" or image.mode.startswith("I;16"):
        # convert("RGB") would clip to white; values above 16 bit are scaled by their maximum
        image = image.convert("I")
        top = max(cast(tuple[int, int], image.getextrema())[1], 65535)
        image = image.point(lambda v: v * (255 / top), "L")
    icc = image.info.get("icc_profile")
    if icc:
        try:
            source = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            converted = ImageCms.profileToProfile(
                image, source, ImageCms.createProfile("sRGB"), outputMode="RGB"
            )
            if converted is not None:
                return converted
        except ImageCms.PyCMSError:
            pass
    return image.convert("RGB")


def _save(image: Image.Image, path: Path, **options: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("wb") as file:
            image.save(file, **options)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _render(
    data_dir: Path, relpath: str, side_id: UUID, edit_version: int, max_pixels: int
) -> None:
    Image.MAX_IMAGE_PIXELS = max_pixels
    paths = preview_relpaths(side_id, edit_version)
    with Image.open(data_dir / relpath) as opened:
        # Pillow only warns between 1x and 2x of the limit
        if opened.width * opened.height > max_pixels:
            raise Image.DecompressionBombError(f"{opened.width}x{opened.height} exceeds the limit")
        image = _to_srgb(ImageOps.exif_transpose(opened))
    for size in SIZES:
        small = image.copy()
        small.thumbnail((size, size), Image.Resampling.LANCZOS)
        _save(small, data_dir / paths[str(size)], format="WEBP", quality=80)
    _save(image, data_dir / paths["full"], format="JPEG", quality=90)


def _render_child(conn: Connection, *args: Any) -> None:
    try:
        try:
            _render(*args)
            conn.send(("ok", None))
        except Exception as error:
            conn.send(("error", type(error).__name__, str(error)))
    finally:
        conn.close()


def render_previews(
    data_dir: Path, relpath: str, side_id: UUID, edit_version: int, *, max_pixels: int
) -> None:
    # A fresh process per render returns decoder memory to the OS. A plain Process and Pipe
    # need no semaphore, so no /dev/shm.
    ctx = multiprocessing.get_context("spawn")
    receiver, sender = ctx.Pipe(duplex=False)
    process = ctx.Process(
        target=_render_child, args=(sender, data_dir, relpath, side_id, edit_version, max_pixels)
    )
    process.start()
    sender.close()
    try:
        try:
            result = receiver.recv()
        except EOFError:
            result = None
    finally:
        receiver.close()
        process.join()
    if result is None:
        raise RuntimeError(f"preview process died without a result (exit code {process.exitcode})")
    if result[0] == "error":
        _, name, message = result
        if name == "DecompressionBombError":
            raise Image.DecompressionBombError(message)
        raise RuntimeError(f"{name}: {message}")


@register("previews.render")
def render_job(payload: dict[str, Any]) -> None:
    settings = get_settings()
    render_previews(
        settings.data_dir,
        payload["relpath"],
        UUID(payload["side_id"]),
        payload["edit_version"],
        max_pixels=settings.max_megapixels * 1_000_000,
    )
