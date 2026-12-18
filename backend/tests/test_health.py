from fastapi.testclient import TestClient

from umseitig.app import create_app
from umseitig.config import Settings


def test_live(settings: Settings) -> None:
    app = create_app(settings)
    assert app.state.settings is settings
    response = TestClient(app).get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
