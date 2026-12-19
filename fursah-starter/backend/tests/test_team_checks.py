"""Day 4 · 2.3 team-defined checks (the table at the end of 2.3-graders/ASSIGNMENT.md).

Run:  python -m pytest tests/test_team_checks.py

1. Controlled failure: a rejected key gives status "error", a user-level message, no stack trace, no key.
2. Details consistency: every recommended opportunity's details page agrees with the recommendation.
3. Conflict resolution: after the user picks a side, the conflict is settled the way they chose.

No real model and no network: the model is either a local fake server (1) or the canned fake from
checks/helpers.py (2, 3).
"""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "checks"))

from helpers import IntentModel, prepared_data_dir  # noqa: E402

from app.infrastructure.config import Settings  # noqa: E402
from app.infrastructure.dependencies import AppDependencies, get_app_dependencies  # noqa: E402
from app.infrastructure.tracing import Tracer  # noqa: E402
from app.llm.client import ModelClient  # noqa: E402
from app.main import app  # noqa: E402
from app.repository import OpportunityRepository  # noqa: E402

WRONG_KEY = "sk-or-v1-wrong-team-check-key"


@pytest.fixture
def deps(monkeypatch):
    data_dir = prepared_data_dir()
    monkeypatch.setenv("OPENROUTER_API_KEY", WRONG_KEY)
    monkeypatch.setenv("FURSAH_MODEL", "team-check-model")
    monkeypatch.setenv("FURSAH_DATA_DIR", str(data_dir))
    dependencies = AppDependencies(settings=Settings(_env_file=None), repository=OpportunityRepository(data_dir),
                                   tracer=Tracer(""))
    app.dependency_overrides[get_app_dependencies] = lambda: dependencies
    yield dependencies
    app.dependency_overrides.pop(get_app_dependencies, None)


def ask(query: str, constraints: dict, resolution: str | None = None, profile: dict | None = None) -> dict:
    body = {"query": query, "profile": profile or {"interests": [], "skills": None}, "constraints": constraints}
    if resolution:
        body["constraint_resolution"] = resolution
    return TestClient(app).post("/api/v1/discover", json=body).json()


# --- 1. controlled failure ---------------------------------------------------------

class _Rejects(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"error": {"message": "No auth credentials found"}}')

    def log_message(self, *args):
        pass


def test_a_rejected_key_is_a_clean_error_without_the_key(deps):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Rejects)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        deps.extras["model_client"] = ModelClient(WRONG_KEY, "team-check-model", 5,
                                                  base_url=f"http://127.0.0.1:{server.server_address[1]}")
        reply = TestClient(app).post("/api/v1/discover", json={
            "query": "أبحث عن نشاط في إدارة مشروع صغير", "profile": {"interests": [], "skills": None},
            "constraints": {}})
    finally:
        server.shutdown()
    text = reply.text
    data = reply.json()
    assert data["status"] == "error"
    assert data["error_code"] == "FURSAH_MODEL_KEY_REJECTED"
    assert data["message"].strip()
    assert WRONG_KEY not in text, "the key must never reach the reply"
    assert "Traceback" not in text and "File \"" not in text, "no stack trace in the reply"


# --- 2. details consistency ----------------------------------------------------------

def test_every_recommendation_matches_its_details_page(deps, monkeypatch):
    fake = IntentModel(topic="القراءة مع الأطفال", cities=["نجران"])
    monkeypatch.setattr(ModelClient, "complete", lambda self, *a, **k: fake.complete(*a, **k))
    data = ask("أبحث عن نشاط في القراءة مع الأطفال في نجران", {"location_preference": ["نجران"]})
    assert data["status"] == "ok" and data["recommendations"]
    client = TestClient(app)
    for rec in data["recommendations"]:
        details = client.get(f"/api/v1/opportunities/{rec['opportunity_id']}").json()
        for field in ("title", "deadline", "delivery_mode", "opportunity_type", "application_status"):
            assert details[field] == rec[field], f"{rec['opportunity_id']}: {field} differs"
        assert details["location"] == rec["location"]
        assert sorted(details["source_ids"]) == sorted(rec["source_ids"])


# --- 3. conflict resolution -------------------------------------------------------------

@pytest.mark.parametrize("resolution, city", [("query", "الأحساء"), ("profile", "الرياض")])
def test_the_side_the_user_chooses_wins(deps, monkeypatch, resolution, city):
    fake = IntentModel(topic="استعلامات SQL للبيانات", cities=["الأحساء"])
    monkeypatch.setattr(ModelClient, "complete", lambda self, *a, **k: fake.complete(*a, **k))
    query = "أبحث عن نشاط في استعلامات SQL للبيانات في الأحساء"
    asked = ask(query, {"location_preference": ["الرياض"]})
    assert asked["status"] == "needs_info" and asked["missing_fields"] == ["cities"] and asked["constraint_conflict"]
    settled = ask(query, {"location_preference": ["الرياض"]}, resolution=resolution)
    assert settled["status"] in {"ok", "no_match"}
    assert f"المدينة: {city}" in settled["interpreted_filters"], json.dumps(settled, ensure_ascii=False)
    for rec in settled["recommendations"]:
        assert rec["location"] in (None, city) or rec["delivery_mode"] == "online"
