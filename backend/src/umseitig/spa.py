import logging
from pathlib import Path

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response

log = logging.getLogger(__name__)

API_PREFIXES = ("api/", "health/", "metrics/")
ASSET_PREFIX = "_app/"


def default_static_dir() -> Path:
    built = Path(__file__).resolve().parents[3] / "frontend" / "build"
    return built if built.is_dir() else Path("/app/static")


def mount_spa(app: FastAPI, static_dir: Path) -> None:
    root = static_dir.resolve()
    if not (root / "index.html").is_file():
        log.warning("static dir %s has no index.html; the web UI is not served", static_dir)
        return

    def serve_spa(request: Request) -> Response:
        path = request.path_params["path"]
        if path.startswith(API_PREFIXES) or path == "metrics":
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if "\x00" in path:
            return FileResponse(root / "index.html")
        candidate = (root / path).resolve()
        if candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        if path.startswith(ASSET_PREFIX):
            return Response(status_code=404)
        return FileResponse(root / "index.html")

    app.add_route("/{path:path}", serve_spa, methods=["GET"], include_in_schema=False)
