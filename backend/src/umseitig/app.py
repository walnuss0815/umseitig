from fastapi import FastAPI

from umseitig import health
from umseitig.config import Settings
from umseitig.db import make_engine


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Umseitig")
    app.state.settings = settings
    app.state.engine = make_engine(settings.database_url)
    app.include_router(health.router)
    return app
