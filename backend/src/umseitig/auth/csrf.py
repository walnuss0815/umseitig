from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# a browser form downloads this, so it cannot send JSON or a custom header
FORM_PATH = "/api/v1/exports/zip"


def _same_origin(request: Request) -> bool:
    if request.headers.get("sec-fetch-site") == "same-origin":
        return True
    origin = request.headers.get("origin")
    return origin is not None and urlsplit(origin).netloc == request.headers.get("host")


class CSRFMiddleware(BaseHTTPMiddleware):
    """Cross-site forms cannot send JSON or custom headers, so one of them proves intent."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method in UNSAFE_METHODS and request.url.path.startswith("/api/"):
            if request.url.path == FORM_PATH:
                allowed = _same_origin(request)
            else:
                allowed = (
                    request.headers.get("content-type", "").startswith("application/json")
                    or request.headers.get("x-umseitig") == "1"
                )
            if not allowed:
                return JSONResponse({"detail": "csrf"}, status_code=403)
        return await call_next(request)
