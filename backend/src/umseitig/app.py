from fastapi import FastAPI

from umseitig import health
from umseitig.config import Settings


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Umseitig")
    app.state.settings = settings
    app.include_router(health.router)
    return app
