from fastapi import FastAPI

from umseitig import health
from umseitig.auth import routes as auth_routes
from umseitig.auth.csrf import CSRFMiddleware
from umseitig.auth.ratelimit import LoginLimiter
from umseitig.config import Settings
from umseitig.db import make_engine
from umseitig.users import routes as user_routes


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Umseitig")
    app.state.settings = settings
    app.state.engine = make_engine(settings.database_url)
    app.state.login_limiter = LoginLimiter()
    app.add_middleware(CSRFMiddleware)
    app.include_router(health.router)
    app.include_router(auth_routes.router)
    app.include_router(user_routes.router)
    return app
