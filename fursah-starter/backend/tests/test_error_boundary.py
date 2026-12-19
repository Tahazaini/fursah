import asyncio
import logging
from datetime import datetime
from unittest.mock import patch

import httpx
from conftest import api_request
from model_fakes import fake_readings

from app import main
from app.main import app

NOW = datetime.fromisoformat("2026-10-18T12:00:00+03:00")


def test_unhandled_500_has_cors_logging_and_eval_hook(tmp_path, caplog, monkeypatch):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    fake_readings(
        monkeypatch,
        {
            "إدارة مشروع صغير في مكة المكرمة": {
                "cities": ["مكة المكرمة"],
                "topic": "إدارة مشروع صغير",
            }
        },
    )

    async def boom(*args, **kwargs):
        raise RuntimeError("secret-crash-marker")

    async def run():
        with (
            caplog.at_level(logging.ERROR, logger="app.main"),
            patch("app.agent._ask", boom),
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                res = await api.post(
                    "/api/v1/discover",
                    headers={"Origin": "http://localhost:5173"},
                    json={
                        "query": "إدارة مشروع صغير في مكة المكرمة",
                        "profile": {},
                        "constraints": {},
                    },
                )
        assert res.status_code == 500
        assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"
        body = res.json()
        assert res.headers.get("x-request-id") == body["request_id"]
        assert body["error_code"] == "FURSAH_INTERNAL_ERROR"
        assert "secret-crash-marker" not in res.text
        error_logs = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(error_logs) == 1
        assert error_logs[0].exc_info is not None

    asyncio.run(run())


def test_ready_and_health_share_error_boundary_and_request_id(caplog, monkeypatch):
    deps = main

    def boom():
        raise RuntimeError("ready-secret-crash")

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            health = await api.get("/health", headers={"x-request-id": "health-probe"})
            assert health.status_code == 200
            assert health.headers.get("x-request-id") == "health-probe"

            monkeypatch.setattr(deps.repository, "is_ready", boom)
            with caplog.at_level(logging.ERROR, logger="app.main"):
                res = await api.get(
                    "/ready",
                    headers={
                        "Origin": "http://localhost:5173",
                        "x-request-id": "ready-probe",
                    },
                )
        assert res.status_code == 500
        assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"
        assert res.headers.get("x-request-id") == "ready-probe"
        body = res.json()
        assert body["request_id"] == "ready-probe"
        assert body["error_code"] == "FURSAH_INTERNAL_ERROR"
        assert "ready-secret-crash" not in res.text
        assert any(r.levelno == logging.ERROR and r.exc_info for r in caplog.records)

    asyncio.run(run())


def test_unknown_route_and_wrong_method_answer_in_the_standard_error_shape():
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            headers = {"x-request-id": "probe-1", "Origin": "http://localhost:5173"}
            return await api.get("/api/v1/no-such-route", headers=headers), await api.get(
                "/api/v1/discover", headers=headers
            )

    missing, wrong_method = asyncio.run(run())
    assert missing.status_code == 404 and wrong_method.status_code == 405 and "POST" in wrong_method.headers["allow"]
    for res, code in ((missing, "FURSAH_ROUTE_NOT_FOUND"), (wrong_method, "FURSAH_METHOD_NOT_ALLOWED")):
        body = res.json()
        assert set(body) == {"request_id", "error_code", "message", "details"} and body["error_code"] == code
        assert (
            body["request_id"] == res.headers["x-request-id"] == "probe-1" and body["message"] and body["details"] == []
        )
        assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_a_routes_own_http_exception_keeps_its_detail():
    from fastapi import HTTPException

    async def conflict():
        raise HTTPException(409, "This opportunity is already saved.")

    app.add_api_route("/api/v1/test-conflict", conflict)
    try:

        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                return await api.get("/api/v1/test-conflict")

        res = asyncio.run(run())
    finally:
        del app.router.routes[-1:]
    assert (res.status_code, res.json()) == (409, {"detail": "This opportunity is already saved."})


def test_a_crash_reaches_the_handler_the_eval_runner_wraps(monkeypatch):
    from evals.run_eval import _record_crashes

    monkeypatch.setattr(app, "exception_handlers", dict(app.exception_handlers))
    app_errors = _record_crashes(app)
    QUERY = "إدارة مشروع صغير في مكة المكرمة"

    async def boom(*args, **kwargs):
        raise RuntimeError("recorded-crash-marker")

    async def run():
        with patch("app.agent._ask", boom):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                return await api.post("/api/v1/discover", json={"query": QUERY, "profile": {}, "constraints": {}})

    fake_readings(monkeypatch, {QUERY: {"cities": ["مكة المكرمة"], "topic": "إدارة مشروع صغير"}})
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    res = asyncio.run(run())
    assert res.status_code == 500 and res.json()["error_code"] == "FURSAH_INTERNAL_ERROR"
    assert app_errors == ["RuntimeError: recorded-crash-marker"]


def test_a_data_error_detail_is_logged_for_the_operator_when_the_search_fails(tmp_path, monkeypatch, caplog):
    (tmp_path / "profile-options.json").write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(main.settings, "data_dir", tmp_path)
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    with caplog.at_level("WARNING", logger="app.main"):
        res = api_request(
            "POST", "/api/v1/discover", json={"query": "إدارة مشروع صغير", "profile": {}, "constraints": {}}
        )
    assert (res.status_code, res.json()["error_code"]) == (503, "FURSAH_DATA_ERROR")
    assert "profile-options.json" not in res.text
    (warning,) = [r.getMessage() for r in caplog.records if r.name == "app.main"]
    assert "profile-options.json" in warning
