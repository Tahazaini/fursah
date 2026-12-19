from __future__ import annotations

import asyncio
from datetime import datetime
import json
from pathlib import Path
from unittest.mock import patch

import httpx
from opentelemetry import trace
import pytest

from app import main
from app.main import app
from conftest import answer_reply, api_request, chat_response
from model_fakes import discover_over_http, fake_readings, match_catalog_ids, match_titles_containing

BACKEND_DIR = Path(__file__).resolve().parents[1]
CASES = [json.loads(line) for line in (BACKEND_DIR / "evals/dev_cases.jsonl").read_text(encoding="utf-8").splitlines()]
PRIVATE = "private-student-marker"


def _body(index):
    return {k: CASES[index][k] for k in ("query", "constraints", "profile")}


@pytest.fixture
def recorder(tmp_path, monkeypatch, memory_tracer):
    eval_dt = datetime.fromisoformat(CASES[0]["evaluation_time"])
    monkeypatch.setattr(main.settings, "evaluation_time", eval_dt)
    fake_readings(
        monkeypatch,
        {
            CASES[0]["query"]: {"cities": ["مكة المكرمة"], "topic": "إدارة مشروع صغير"},
            CASES[0]["query"] + " مجاني": {
                "cities": ["مكة المكرمة"],
                "max_budget_sar": 0.0,
                "topic": "إدارة مشروع صغير",
            },
            CASES[6]["query"]: {"opportunity_types": ["event"], "topic": "تصميم الملصق الثقافي"},
        },
    )
    return memory_tracer


def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def test_a_request_is_one_trace_under_workflow_discover(recorder):
    async def run():
        async with _client() as api:
            payload = {**_body(0), "request_id": "نص خاص " + PRIVATE}
            payload["profile"] = {**payload["profile"], "user_id": PRIVATE}
            res = await api.post("/api/v1/discover", json=payload)
            rid = res.headers["x-request-id"]
            assert rid == res.json()["request_id"]
            spans = recorder.get_finished_spans()
            assert len({s.context.trace_id for s in spans}) == 1
            roots = [s for s in spans if s.parent is None]
            assert len(roots) == 1 and roots[0].name == "workflow.discover"
            assert roots[0].attributes["request_id"] == rid and roots[0].attributes["outcome"] == "ok"
            assert {"resolve_constraints", "model.choose_action", "validate_evidence", "search_opportunities"} <= {
                s.name for s in spans
            }
            assert PRIVATE not in str([dict(s.attributes) for s in spans])

    asyncio.run(run())


def test_no_match_and_conflict_traces(recorder, monkeypatch):
    fake_readings(
        monkeypatch,
        {
            CASES[0]["query"] + " بحد 200 ريال": {
                "cities": ["مكة المكرمة"],
                "max_budget_sar": 200.0,
                "topic": "إدارة مشروع صغير",
            },
            CASES[6]["query"]: {"opportunity_types": ["event"], "topic": "تصميم الملصق الثقافي"},
        },
        match_titles_containing(PRIVATE),
    )

    async def run():
        async with _client() as api:
            assert (await api.post("/api/v1/discover", json=_body(6))).json()["status"] == "no_match"
            search = next(s for s in recorder.get_finished_spans() if s.name == "search_opportunities")
            assert json.loads(search.attributes["rejection_counts"])["wrong_type_or_mode"] > 0
            assert search.attributes["tool.name"] == "search_opportunities" and "input.value" in search.attributes

            recorder.clear()
            payload = _body(0)
            payload["query"] += " بحد 200 ريال"
            payload["constraints"] = {**payload["constraints"], "max_budget_sar": 100}
            assert (await api.post("/api/v1/discover", json=payload)).json()["status"] == "needs_info"
            assert {s.name for s in recorder.get_finished_spans()} == {
                "model.choose_action",
                "resolve_constraints",
                "workflow.discover",
            }

            recorder.clear()
            await api.post("/api/v1/discover", json={**payload, "constraint_resolution": "query"})
            span = next(s for s in recorder.get_finished_spans() if s.name == "resolve_constraints")
            assert json.loads(span.attributes["effective_filters"])["max_budget_sar"] == 200

    asyncio.run(run())


@pytest.mark.parametrize("second_outcome,expected", [("ok", "ok"), ("timeout", "error")])
def test_a_rejected_pick_is_retried_and_each_attempt_is_traced(
    recorder, monkeypatch, tmp_path, second_outcome, expected
):
    picks = 0

    def handler(req):
        nonlocal picks
        picks += 1
        if picks == 1:
            return chat_response({"action": PRIVATE})
        if second_outcome == "timeout":
            raise httpx.ReadTimeout(PRIVATE)
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        matched = match_catalog_ids(user["catalog"], ["إدارة مشروع صغير"])
        return chat_response(answer_reply(cities=["مكة المكرمة"], topic="إدارة مشروع صغير", matched_title_ids=matched))

    res = discover_over_http(monkeypatch, tmp_path, handler, CASES[0]["query"])
    assert res.json()["status"] == expected
    spans = recorder.get_finished_spans()
    choose_span = next(s for s in spans if s.name == "model.choose_action")
    attempts = [
        s for s in spans if s.name == "llm.chat" and s.parent and s.parent.span_id == choose_span.context.span_id
    ]
    assert len(attempts) == 2 and picks == 2
    assert PRIVATE not in str([(dict(s.attributes), s.events) for s in spans])


def test_workflow_timeout_is_distinct_from_no_match(recorder, monkeypatch):
    monkeypatch.setattr(main.settings, "workflow_timeout_seconds", 0.2)

    async def slow(*args, **kwargs):
        await asyncio.sleep(5)

    with patch("app.agent._ask", slow):
        res = api_request("POST", "/api/v1/discover", json=_body(0))
    assert res.status_code == 504 and res.json()["status"] == "error" and "out of time" in res.json()["message"]
    root = next(s for s in recorder.get_finished_spans() if s.parent is None)
    assert root.name == "workflow.discover" and root.status.status_code == trace.StatusCode.ERROR


def test_every_model_call_is_a_span_with_its_tokens_and_none_carries_the_users_words(
    tmp_path, monkeypatch, memory_tracer
):
    attempts = 0

    def handler(req):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return chat_response('{"bad": "truncated"}', finish_reason="length", usage={"prompt_tokens": 10})
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        matched = match_catalog_ids(user["catalog"], ["الميزانية الشخصية"])
        return chat_response(
            answer_reply(
                opportunity_types=["workshop"],
                cities=["الرياض"],
                topic=f"الميزانية الشخصية {PRIVATE}",
                matched_title_ids=matched,
            ),
            usage={"prompt_tokens": 12, "completion_tokens": 18, "total_tokens": 31},
        )

    res = discover_over_http(monkeypatch, tmp_path, handler, f"ورشة {PRIVATE} في الرياض")
    assert res.status_code == 200
    spans = memory_tracer.get_finished_spans()
    assert PRIVATE not in str([dict(s.attributes) for s in spans])
    reading = [s.attributes for s in spans if s.name == "llm.chat"]
    assert len(reading) == 2
    assert reading[0]["llm.token_count.prompt"] == 10
    assert (reading[1]["llm.token_count.total"], reading[1]["openinference.span.kind"]) == (31, "LLM")
