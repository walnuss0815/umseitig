from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from umseitig import health, metrics
from umseitig.ai import review_routes as ai_review_routes
from umseitig.ai import routes as ai_routes
from umseitig.auth import oidc_routes
from umseitig.auth import routes as auth_routes
from umseitig.auth.csrf import CSRFMiddleware
from umseitig.auth.oidc import OidcClient
from umseitig.auth.ratelimit import LoginLimiter
from umseitig.config import Settings
from umseitig.db import make_engine
from umseitig.export import archive as export_archive
from umseitig.export import routes as export_routes
from umseitig.export import run_routes, target_routes
from umseitig.export import settings as export_settings
from umseitig.imports import check_routes, upload_routes
from umseitig.imports import routes as import_routes
from umseitig.imports.upload_guard import UploadGuard
from umseitig.library import albums, duplicate_routes, photo_routes, photos, tags, trash_routes
from umseitig.library import routes as library_routes
from umseitig.library import sides as side_routes
from umseitig.metrics import Metrics, RequestMetrics
from umseitig.places import custom_routes, map_settings
from umseitig.places import routes as place_routes
from umseitig.spa import default_static_dir, mount_spa
from umseitig.users import routes as user_routes


def validation_response(_: Request, error: Exception) -> JSONResponse:
    """FastAPI's 422 without the `input` of each error: it would echo secrets such as a key."""
    assert isinstance(error, RequestValidationError)  # noqa: S101
    detail = [{k: e[k] for k in ("type", "loc", "msg") if k in e} for e in error.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Umseitig", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.engine = make_engine(settings.database_url)
    app.state.login_limiter = LoginLimiter()
    app.state.oidc = OidcClient(settings) if settings.oidc_enabled else None
    app.add_exception_handler(photos.Refusal, photos.refusal_response)
    app.add_exception_handler(RequestValidationError, validation_response)
    app.state.metrics = Metrics(app.state.engine)
    app.add_middleware(CSRFMiddleware)
    app.add_middleware(UploadGuard)
    app.add_middleware(RequestMetrics, metrics=app.state.metrics)  # outermost: sees every request
    app.include_router(health.router)
    app.include_router(metrics.router)
    app.include_router(auth_routes.router)
    app.include_router(oidc_routes.router)
    app.include_router(user_routes.router)
    app.include_router(import_routes.router)
    app.include_router(check_routes.router)
    app.include_router(upload_routes.router)
    app.include_router(library_routes.router)
    app.include_router(albums.router)
    app.include_router(tags.router)
    app.include_router(photo_routes.router)
    app.include_router(duplicate_routes.router)
    app.include_router(trash_routes.router)
    app.include_router(side_routes.router)
    app.include_router(export_settings.router)
    app.include_router(export_routes.router)
    app.include_router(target_routes.router)
    app.include_router(run_routes.router)
    app.include_router(export_archive.router)
    app.include_router(ai_routes.router)
    app.include_router(ai_review_routes.router)
    app.include_router(place_routes.router)
    app.include_router(custom_routes.router)
    app.include_router(map_settings.router)
    mount_spa(app, settings.static_dir or default_static_dir())
    return app
