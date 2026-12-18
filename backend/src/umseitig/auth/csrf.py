from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class CSRFMiddleware(BaseHTTPMiddleware):
    """Cross-site forms cannot send JSON or custom headers, so one of them proves intent."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if (
            request.method in UNSAFE_METHODS
            and request.url.path.startswith("/api/")
            and not request.headers.get("content-type", "").startswith("application/json")
            and request.headers.get("x-umseitig") != "1"
        ):
            return JSONResponse({"detail": "csrf"}, status_code=403)
        return await call_next(request)
