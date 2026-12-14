from fastapi.testclient import TestClient

from brieflint import __version__
from brieflint.api import app


def test_health_ok():
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}
