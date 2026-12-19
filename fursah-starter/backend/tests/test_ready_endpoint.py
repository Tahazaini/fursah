from app import main
from conftest import api_request


def test_ready_asks_the_repository_whether_the_snapshot_is_usable(monkeypatch):
    monkeypatch.setattr(main.repository, "is_ready", lambda: False)
    res = api_request("GET", "/ready")
    assert (res.status_code, res.json()["checks"]["storage"]) == (503, False)
