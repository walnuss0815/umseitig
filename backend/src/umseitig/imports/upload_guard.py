import re
from datetime import UTC, datetime

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from umseitig.auth.csrf import FORM_PATH
from umseitig.auth.deps import Role, at_least
from umseitig.auth.sessions import COOKIE_NAME, resolve_session

MULTIPART_POST = re.compile(r"/api/v1/(uploads|photos/[^/]+/back|exports/zip)")  # zip is a form
ZIP_BYTES = 1 << 20  # a form with up to 1000 ids
FILES_PER_REQUEST = 50  # headroom over one file for several of them plus the form fields


class UploadGuard:
    """Refuses a multipart upload before its body is read.

    FastAPI parses the form, and spools it to disk, before the role dependency runs, so
    without this anyone could fill the disk or RAM-backed temp dir.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["method"] == "POST"
            and MULTIPART_POST.fullmatch(scope["path"])
        ):
            refusal = await run_in_threadpool(self._refusal, scope)
            if refusal is not None:
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)

    @staticmethod
    def _refusal(scope: Scope) -> JSONResponse | None:
        token = HTTPConnection(scope).cookies.get(COOKIE_NAME)
        with Session(scope["app"].state.engine) as db:  # read only, nothing is committed
            user = resolve_session(db, token, datetime.now(UTC)) if token else None
            role = Role(user.role) if user else None
        if role is None:
            return JSONResponse({"detail": "not_authenticated"}, status_code=401)
        if not at_least(role, Role.editor):
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        limit = (
            ZIP_BYTES
            if scope["path"] == FORM_PATH
            else scope["app"].state.settings.max_file_mb * 1024 * 1024 * FILES_PER_REQUEST
        )
        length = Headers(scope=scope).get("content-length", "")
        # a missing length (chunked) is refused too, there is no telling how much would come
        if not length.isdigit() or int(length) > limit:
            return JSONResponse({"detail": "too_large"}, status_code=413)
        return None
