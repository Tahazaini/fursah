from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from app import llm
from app.infrastructure.config import Settings
from app.infrastructure.errors import ErrorCode, FursahError
from conftest import api_request, chat_response, configure_model

REAL_CHAT, REAL_EMBED = llm.chat, llm.embed
SCHEMA = {"type": "object", "required": ["action"], "properties": {"action": {"type": "string"}}}
PRIVATE = "provider-detail-marker"


@pytest.fixture(autouse=True)
def real_llm(monkeypatch):
    monkeypatch.setattr("app.llm.chat", REAL_CHAT)
    monkeypatch.setattr("app.llm.embed", REAL_EMBED)


def settings(**overrides) -> Settings:
    defaults = {"model_api_key": "k", "model_name": "m:free", "reasoning_effort": "none"}
    return Settings(_env_file=None, **{**defaults, **overrides})


def served(monkeypatch, handler) -> list[httpx.Request]:
    """Answer every request the app sends to OpenRouter with `handler`; return the requests, as they arrive."""
    sent: list[httpx.Request] = []

    def record(request):
        sent.append(request)
        return handler(request)

    monkeypatch.setattr("app.llm._client", httpx.AsyncClient(transport=httpx.MockTransport(record)))
    return sent


def ask(parse=lambda raw: raw, **overrides):
    return asyncio.run(
        REAL_CHAT(settings(**overrides), "sys", "user", SCHEMA, parse, name="next_action", max_tokens=100)
    )


def failure(**kwargs) -> FursahError:
    with pytest.raises(FursahError) as raised:
        ask(**kwargs)
    return raised.value


def ok_chat(**choice_overrides):
    choice = {"finish_reason": "stop", "message": {"content": '{"action":"rank_1"}'}}
    for key, value in choice_overrides.items():
        choice[key] = {**choice["message"], **value} if key == "message" else value
    return {"choices": [choice]}


def test_chat_sends_one_strict_schema_request_and_returns_the_parsed_reply(monkeypatch):
    sent = served(monkeypatch, lambda req: httpx.Response(200, json=ok_chat()))
    assert ask(lambda raw: raw["action"]) == "rank_1"
    body = json.loads(sent[0].content)
    assert sent[0].headers["authorization"] == "Bearer k" and str(sent[0].url) == llm.CHAT_URL
    assert (body["model"], body["temperature"], body["max_tokens"], body["reasoning"]) == (
        "m:free",
        0,
        100,
        {"enabled": False},
    )
    assert body["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "user"}]
    assert body["response_format"]["json_schema"] == {"name": "next_action", "strict": True, "schema": SCHEMA}
    assert "provider" not in body


def test_a_model_that_reasons_is_given_at_least_2000_tokens(monkeypatch):
    sent = served(monkeypatch, lambda req: httpx.Response(200, json=ok_chat()))
    ask(reasoning_effort="low")
    body = json.loads(sent[0].content)
    assert body["reasoning"] == {"effort": "low"} and body["max_tokens"] == 2000


def test_chat_accepts_null_usage_and_empty_refusal_or_tool_calls(monkeypatch):
    body = {**ok_chat(message={"refusal": None, "tool_calls": []}), "usage": None}
    served(monkeypatch, lambda req: httpx.Response(200, json=body))
    assert ask() == {"action": "rank_1"}


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"choices": None},
        {"choices": []},
        {"choices": [{"message": {}}]},
        ok_chat(finish_reason=None),
        ok_chat(finish_reason="length"),
        ok_chat(finish_reason="content_filter"),
        ok_chat(finish_reason="tool_calls"),
        ok_chat(message={"refusal": "no"}),
        ok_chat(message={"tool_calls": [{"id": "x"}]}),
        ok_chat(message={"content": "not json"}),
        ok_chat(message={"content": "[1]"}),
        ok_chat(message={"content": None}),
    ],
)
def test_chat_rejects_bad_and_unsafe_replies_after_two_tries(monkeypatch, body):
    sent = served(monkeypatch, lambda req: httpx.Response(200, json=body))
    error = failure()
    assert (error.code, error.status, len(sent)) == (ErrorCode.INVALID_MODEL_OUTPUT, 502, 2)


def test_a_reply_that_is_not_json_is_invalid_output(monkeypatch):
    served(monkeypatch, lambda req: httpx.Response(200, content=b"<html>"))
    assert failure().code == ErrorCode.INVALID_MODEL_OUTPUT


def test_a_reply_the_caller_rejects_is_asked_for_again_once(monkeypatch):
    replies = iter(["bad", "good"])
    sent = served(
        monkeypatch,
        lambda req: httpx.Response(200, json=ok_chat(message={"content": json.dumps({"action": next(replies)})})),
    )

    def parse(raw):
        if raw["action"] != "good":
            raise ValueError("no")
        return raw

    assert ask(parse) == {"action": "good"} and len(sent) == 2
    replies = iter(["bad", "bad", "good"])
    sent.clear()
    assert failure(parse=parse).code == ErrorCode.INVALID_MODEL_OUTPUT and len(sent) == 2


@pytest.mark.parametrize(
    ("status", "code", "requests"),
    [
        (401, ErrorCode.MODEL_KEY_REJECTED, 1),
        (402, ErrorCode.MODEL_NO_CREDITS, 1),
        (400, ErrorCode.MODEL_REQUEST_REFUSED, 1),
        (403, ErrorCode.MODEL_REQUEST_REFUSED, 1),
        (404, ErrorCode.MODEL_REQUEST_REFUSED, 1),
        (408, ErrorCode.MODEL_TIMEOUT, 2),
        (504, ErrorCode.MODEL_TIMEOUT, 2),
        (429, ErrorCode.MODEL_RATE_LIMITED, 2),
        (500, ErrorCode.MODEL, 2),
        (502, ErrorCode.MODEL, 2),
    ],
)
def test_each_provider_status_has_its_error_code_and_a_refusal_is_not_repeated(
    monkeypatch, caplog, status, code, requests
):
    reply = httpx.Response(status, json={"error": {"code": status, "message": PRIVATE}})
    sent = served(monkeypatch, lambda req: reply)
    error = failure()
    assert (error.code, len(sent)) == (code, requests)
    assert PRIVATE not in error.message
    assert PRIVATE in caplog.text


@pytest.mark.parametrize(
    ("body", "code", "requests"),
    [
        ({"error": {"code": 401, "message": PRIVATE}}, ErrorCode.MODEL_KEY_REJECTED, 1),
        ({"error": {"code": 429, "message": "x"}}, ErrorCode.MODEL_RATE_LIMITED, 2),
        ({"error": {"code": 502, "message": "x"}}, ErrorCode.MODEL, 2),
        ({"error": "upstream"}, ErrorCode.MODEL, 2),
        (
            {"choices": [{"finish_reason": "error", "message": {"content": "part"}, "error": {"code": 408}}]},
            ErrorCode.MODEL_TIMEOUT,
            2,
        ),
    ],
)
def test_an_error_object_inside_a_200_reply_is_a_provider_failure_not_bad_output(monkeypatch, body, code, requests):
    sent = served(monkeypatch, lambda req: httpx.Response(200, json=body))
    assert (failure().code, len(sent)) == (code, requests)


def test_a_timeout_or_a_dropped_connection_is_retried_once(monkeypatch):
    def slow(req):
        raise httpx.ReadTimeout("slow", request=req)

    def down(req):
        raise httpx.ConnectError("down", request=req)

    sent = served(monkeypatch, slow)
    error = failure()
    assert (error.code, error.status, len(sent)) == (ErrorCode.MODEL_TIMEOUT, 504, 2)
    sent = served(monkeypatch, down)
    assert (failure().code, len(sent)) == (ErrorCode.MODEL, 2)


def test_the_last_failure_is_the_one_reported(monkeypatch):
    statuses = iter([429, 500])
    monkeypatch.setattr("app.llm.RATE_LIMIT_WAIT_SECONDS", 0)
    served(monkeypatch, lambda req: httpx.Response(next(statuses), json={}))
    assert failure().code == ErrorCode.MODEL


def test_a_rate_limit_waits_once_before_the_second_try(monkeypatch):
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr("app.llm.RATE_LIMIT_WAIT_SECONDS", 1.0)
    monkeypatch.setattr("app.llm.asyncio.sleep", fake_sleep)
    served(monkeypatch, lambda req: httpx.Response(429, json={}))
    failure()
    assert slept == [1.0]


def test_every_http_attempt_has_its_own_llm_span_with_its_tokens(monkeypatch, memory_tracer):
    replies = iter(
        [
            chat_response('{"bad": 1}', finish_reason="length", usage={"prompt_tokens": 10, "completion_tokens": 20}),
            chat_response({"action": "ok"}, usage={"prompt_tokens": 12, "completion_tokens": 18, "total_tokens": 31}),
        ]
    )
    served(monkeypatch, lambda req: next(replies))
    assert ask() == {"action": "ok"}
    failed, answered = [s.attributes for s in memory_tracer.get_finished_spans() if s.name == "llm.chat"]
    assert failed["openinference.span.kind"] == "LLM" and failed["http.status_code"] == 200
    assert (failed["llm.token_count.prompt"], failed["llm.token_count.completion"]) == (10, 20)
    assert answered["llm.token_count.total"] == 31 and answered["llm.model_name"] == "m:free"


def test_a_rejected_reply_never_puts_its_content_on_a_span(monkeypatch, memory_tracer):
    body = ok_chat(message={"content": json.dumps({"action": PRIVATE})})
    served(monkeypatch, lambda req: httpx.Response(200, json=body))

    def parse(raw):
        raise ValueError(raw["action"])

    assert failure(parse=parse).code == ErrorCode.INVALID_MODEL_OUTPUT
    assert PRIVATE not in str([dict(s.attributes) for s in memory_tracer.get_finished_spans()])


def embedding(count, dim=3, order=None):
    order = order if order is not None else list(range(count))
    return {"data": [{"index": i, "embedding": [float(i)] * dim} for i in order]}


def embed(texts, **overrides):
    return asyncio.run(REAL_EMBED(settings(embedding_model="baai/bge-m3", **overrides), texts))


def test_embed_sends_one_request_and_restores_the_order(monkeypatch):
    def handler(req):
        count = len(json.loads(req.content)["input"])
        return httpx.Response(200, json=embedding(count, order=list(reversed(range(count)))))

    sent = served(monkeypatch, handler)
    vectors = embed(["a", "b", "c"])
    (body,) = [json.loads(r.content) for r in sent]
    assert body["input"] == ["a", "b", "c"] and len(vectors) == 3
    assert vectors[0] == [0.0] * 3 and vectors[1] == [1.0] * 3
    assert body["model"] == "baai/bge-m3" and "provider" not in body
    assert str(sent[0].url) == llm.EMBED_URL


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"data": None},
        {"data": []},
        embedding(1),
        {"data": [{"index": 0, "embedding": [1.0]}, {"index": 0, "embedding": [1.0]}]},
        {"data": [{"index": 0, "embedding": [1.0]}, {"index": 2, "embedding": [1.0]}]},
        {"data": [{"index": 0, "embedding": [float("nan")]}, {"index": 1, "embedding": [1.0]}]},
        {"data": [{"index": 0, "embedding": []}, {"index": 1, "embedding": []}]},
        {"data": [{"index": 0, "embedding": [True]}, {"index": 1, "embedding": [1]}]},
        {"data": [{"index": 0, "embedding": ["1"]}, {"index": 1, "embedding": [1]}]},
    ],
)
def test_embed_rejects_bad_replies(monkeypatch, body):
    served(monkeypatch, lambda req: httpx.Response(200, content=json.dumps(body, allow_nan=True).encode()))
    with pytest.raises(FursahError):
        embed(["a", "b"])


def test_embed_rejects_a_dimension_that_changes(monkeypatch):
    served(
        monkeypatch,
        lambda req: httpx.Response(
            200, json={"data": [{"index": 0, "embedding": [1.0, 2.0]}, {"index": 1, "embedding": [1.0]}]}
        ),
    )
    with pytest.raises(FursahError):
        embed(["a", "b"])


def test_embed_spans_carry_tokens(monkeypatch, memory_tracer):
    body = {**embedding(1), "usage": {"prompt_tokens": 7, "total_tokens": 7}}
    served(monkeypatch, lambda req: httpx.Response(200, json=body))
    embed(["a"])
    (span,) = [s for s in memory_tracer.get_finished_spans() if s.name == "llm.embed"]
    assert span.attributes["llm.token_count.prompt"] == 7


@pytest.mark.parametrize(
    ("overrides", "named"),
    [
        ({"model_api_key": "", "openrouter_api_key": ""}, "OPENROUTER_API_KEY"),
        ({"model_name": " "}, "FURSAH_MODEL_NAME"),
    ],
)
def test_with_no_key_or_model_no_request_is_sent(monkeypatch, overrides, named):
    sent = served(monkeypatch, lambda req: httpx.Response(500))
    for call in (lambda: ask(**overrides), lambda: embed(["a"], **overrides)):
        with pytest.raises(FursahError) as raised:
            call()
        assert raised.value.code == ErrorCode.MODEL_NOT_CONFIGURED
        assert named in raised.value.detail and named not in str(raised.value)
    assert sent == []


def test_a_search_with_no_key_is_a_503_while_details_and_ready_still_answer(monkeypatch, tmp_path, caplog):
    sent = served(monkeypatch, lambda req: httpx.Response(500))
    deps = configure_model(monkeypatch, tmp_path)
    monkeypatch.setattr(deps.settings, "model_api_key", "")
    monkeypatch.setattr(deps.settings, "openrouter_api_key", "")
    res = api_request("POST", "/api/v1/discover", json={"query": "ورشة بايثون", "profile": {}, "constraints": {}})
    out = res.json()
    assert (res.status_code, out["status"], out["error_code"]) == (503, "error", "FURSAH_MODEL_NOT_CONFIGURED")
    assert out["message"] == "The model connection is not configured." and "OPENROUTER_API_KEY" not in res.text
    assert "OPENROUTER_API_KEY" in caplog.text and sent == []
    ready = api_request("GET", "/ready")
    assert ready.status_code == 503 and "OPENROUTER_API_KEY" in ready.json()["details"]["application"]
    opportunity_id = next(iter(deps.repository.snapshot(deps.settings.evaluation_time).groups))
    assert api_request("GET", f"/api/v1/opportunities/{opportunity_id}").status_code == 200


def test_a_configured_model_is_ready(monkeypatch, tmp_path):
    configure_model(monkeypatch, tmp_path)
    ready = api_request("GET", "/ready")
    assert (ready.status_code, ready.json()["checks"]["application"]) == (200, True)


def test_a_rejected_key_reaches_the_client_in_the_discover_body(monkeypatch, tmp_path):
    served(monkeypatch, lambda req: httpx.Response(401, json={"error": {"message": PRIVATE}}))
    configure_model(monkeypatch, tmp_path)
    res = api_request("POST", "/api/v1/discover", json={"query": "ورشة", "profile": {}, "constraints": {}})
    assert (res.status_code, res.json()["status"], res.json()["error_code"]) == (
        503,
        "error",
        "FURSAH_MODEL_KEY_REJECTED",
    )
    assert PRIVATE not in res.text


def test_the_ui_has_a_message_for_every_model_error_code():
    """The UI shows its own Arabic text per error_code, so a code without an entry falls back to one generic line."""
    from test_docs_and_settings import CODES_THE_SHARED_INTERFACE_SHOWS_ITS_GENERIC_LINE_FOR as generic

    labels = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "labels.ts").read_text(encoding="utf-8")
    codes = [value for name, value in vars(ErrorCode).items() if name.startswith("MODEL")]
    assert len(codes) == 7 and [code for code in codes if f"  {code}:" not in labels and code not in generic] == []
