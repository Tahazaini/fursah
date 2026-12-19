"""Fakes for the model: llm.chat answers like the HTTP model, without a network call."""

from __future__ import annotations

from collections.abc import Sequence
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
from pydantic import ValidationError

from app.bm25 import tokenize
from app.infrastructure.errors import ErrorCode, FursahError
from conftest import REAL_LLM, answer_reply, api_request, chat_response, configure_model, raw_reading


def fake_chat(handler):
    """A stand-in for llm.chat that answers like the HTTP model.

    `handler` gets an object whose `content` is the JSON request body OpenRouter would receive (model, messages,
    response_format) and returns the chat_response it would send back.
    """

    async def chat(settings, system, user, schema, parse, *, name, max_tokens):
        body = {
            "model": settings.model_name,
            "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": name, "schema": schema}},
        }
        reply = handler(SimpleNamespace(content=json.dumps(body, ensure_ascii=False).encode()))
        if reply.status_code != 200:
            raise FursahError(ErrorCode.MODEL)
        try:
            return parse(json.loads(reply.json()["choices"][0]["message"]["content"]))
        except (ValidationError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise FursahError(ErrorCode.INVALID_MODEL_OUTPUT) from exc

    return chat


def match_catalog_ids(catalog: Sequence[str], phrases: Sequence[str], *, any_token: bool = False) -> list[int]:
    """Match 1-based catalog entries against subject phrases by tokenized text."""
    phrase_sets = [set(tokenize(phrase)) for phrase in phrases if phrase and tokenize(phrase)]
    if not phrase_sets:
        return []
    scored: list[tuple[int, int]] = []
    for index, line in enumerate(catalog, start=1):
        text = line.split(". ", 1)[1] if ". " in line else line
        entry_tokens = set(tokenize(text))
        if any_token:
            overlap = max(len(tokens & entry_tokens) for tokens in phrase_sets)
            if overlap > 0:
                scored.append((-overlap, index))
        elif any(tokens <= entry_tokens for tokens in phrase_sets):
            overlap = max(len(tokens) for tokens in phrase_sets if tokens <= entry_tokens)
            scored.append((-overlap, index))
    scored.sort()
    return [index for _, index in scored]


def _reading_phrases(reading: dict[str, Any], saved_interests: Sequence[str]) -> list[str]:
    direct = [item for item in (reading.get("topic"), *(reading.get("search_terms") or ())) if item]
    if direct:
        return direct
    return [item for item in (*saved_interests, *(reading.get("interest_search_terms") or ())) if item]


def match_titles_containing(word: str):
    """A catalog matcher that picks entries containing `word` verbatim."""

    def match(catalog: Sequence[str], reading: dict[str, Any], user: dict[str, Any], schema: dict[str, Any]):
        return [index for index, line in enumerate(catalog, start=1) if word in line]

    return match


def fake_readings(monkeypatch, entries: dict[str, dict[str, Any]], on_turn=None):
    """Fake the one-call model: each request in `entries` is read as raw_reading(**overrides).

    A key is the request, then each saved interest of the profile on its own line.
    When `matched_title_ids` is not set in an entry, titles are matched from the catalog by subject phrases.
    `on_turn`, if given, receives `(catalog, reading, user, schema)` and returns either a full action dict
    or a list of matched title IDs.
    """
    readings = {key: raw_reading(**overrides) for key, overrides in entries.items()}
    explicit_ids = {key for key, overrides in entries.items() if "matched_title_ids" in overrides}

    def handler(req):
        body = json.loads(req.content)
        user = json.loads(body["messages"][1]["content"])
        schema = body["response_format"]["json_schema"]["schema"]
        key = "\n".join([user["request"], *user["saved_interests"]])
        assert key in readings, f"no fake reading for {key!r}"
        reading = dict(readings[key])
        catalog = user.get("catalog") or []
        if on_turn is not None:
            result = on_turn(catalog, reading, user, schema)
            if isinstance(result, dict):
                return chat_response(result)
            reading["matched_title_ids"] = list(result)
        elif key not in explicit_ids and not reading.get("clarify"):
            phrases = _reading_phrases(reading, user.get("saved_interests") or ())
            reading["matched_title_ids"] = match_catalog_ids(catalog, phrases)
        return chat_response({"action": "answer", "argument": None, **reading})

    monkeypatch.setattr("app.llm.chat", fake_chat(handler))


def discover_with_mock(
    monkeypatch,
    tmp_path,
    handler,
    query: str,
    *,
    profile: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
    resolution: str | None = None,
    **settings: Any,
) -> httpx.Response:
    """POST /api/v1/discover with the model faked by `handler` (see fake_chat)."""
    configure_model(monkeypatch, tmp_path, **settings)
    monkeypatch.setattr("app.llm.chat", fake_chat(handler))
    body = {
        "query": query,
        "profile": profile or {},
        "constraints": constraints or {},
        "constraint_resolution": resolution,
    }
    return api_request("POST", "/api/v1/discover", json=body)


def discover_over_http(
    monkeypatch,
    tmp_path,
    handler,
    query: str,
    *,
    profile: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
    **settings: Any,
) -> httpx.Response:
    """POST /api/v1/discover with the real llm module talking to `handler`, an httpx.MockTransport handler."""
    configure_model(monkeypatch, tmp_path, **settings)
    monkeypatch.setattr("app.llm.chat", REAL_LLM["chat"])
    monkeypatch.setattr("app.llm._client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return api_request(
        "POST", "/api/v1/discover", json={"query": query, "profile": profile or {}, "constraints": constraints or {}}
    )


def discover_with_reading(
    monkeypatch,
    tmp_path,
    query: str,
    reading_payload: dict[str, Any],
    *,
    profile: dict[str, Any] | None = None,
    constraints: dict[str, Any] | None = None,
    resolution: str | None = None,
) -> httpx.Response:
    """POST /api/v1/discover with a mocked one-call RequestReading payload."""

    def handler(req):
        body = json.loads(req.content)
        user = json.loads(body["messages"][1]["content"])
        payload = dict(reading_payload)
        if not payload.get("matched_title_ids") and not payload.get("clarify"):
            phrases = _reading_phrases(payload, user.get("saved_interests") or ())
            payload["matched_title_ids"] = match_catalog_ids(user.get("catalog") or (), phrases)
        return chat_response({"action": "answer", "argument": None, **payload})

    return discover_with_mock(
        monkeypatch, tmp_path, handler, query, profile=profile, constraints=constraints, resolution=resolution
    )


CONTRADICTORY = "ورشة حضوري، ليس حضوري"


def asked_queries() -> list[str]:
    """Every query of the course and generalization cases, and one that contradicts itself."""
    evals = Path(__file__).resolve().parents[1] / "evals"
    rows = [
        json.loads(line)
        for name in ("dev_cases.jsonl", "generalization_cases.jsonl")
        for line in (evals / name).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return sorted({row["query"] for row in rows} | {CONTRADICTORY})


def reads_each_query_as_its_topic():
    """An httpx handler: every request is read with its own text as the topic and matched against the catalog."""

    def handler(req):
        body = json.loads(req.content)
        user = json.loads(body["messages"][1]["content"])
        clarify = {"reason": "unsupported", "quote": "حضوري، ليس حضوري"} if user["request"] == CONTRADICTORY else None
        matched = [] if clarify else match_catalog_ids(user.get("catalog") or (), [user["request"]], any_token=True)
        return chat_response(answer_reply(topic=user["request"], clarify=clarify, matched_title_ids=matched[:10]))

    return handler
