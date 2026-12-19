from __future__ import annotations

import asyncio
from datetime import datetime
import json
import os
from typing import Any

import httpx
import numpy as np
import pytest

os.environ["FURSAH_PHOENIX_ENABLED"] = "false"
os.environ["FURSAH_MODEL_API_KEY"] = "test-key"
os.environ["FURSAH_TRACE_JSONL_PATH"] = ""

from app.infrastructure.config import Settings  # noqa: E402 - the settings above must be in place before the app is imported

Settings.model_config["env_file"] = None

DEFAULT_NOW = datetime.fromisoformat("2026-10-18T12:00:00+03:00")
DEFAULT_CITIES = ("الرياض", "جدة", "الدمام", "مكة المكرمة", "المدينة المنورة", "تبوك")


@pytest.fixture(autouse=True)
def no_rate_limit_wait(monkeypatch):
    """A 429 waits before the second try. Tests skip that wait; the one about waiting sets its own."""
    monkeypatch.setattr("app.llm.RATE_LIMIT_WAIT_SECONDS", 0.0)


REAL_LLM: dict[str, Any] = {}


async def fake_embed(settings, texts, timeout=None):
    """A stand-in for llm.embed: a fixed vector of the shipped file's size for every text."""
    return [[1.0] + [0.0] * 1023 for _ in texts]


@pytest.fixture(autouse=True)
def no_real_model_call(monkeypatch):
    """A test that reaches the chat or embedding model without faking it fails here instead of calling OpenRouter.

    A test of the vectors file or llm.embed puts REAL_LLM[...] back.
    """

    from app import embeddings, llm

    REAL_LLM["chat"] = llm.chat
    REAL_LLM["embed"] = llm.embed
    REAL_LLM["load_vectors"] = embeddings.load_vectors

    async def refuse_chat(*args, **kwargs):
        raise AssertionError("this test called the model without faking llm.chat")

    async def refuse_embed(*args, **kwargs):
        raise AssertionError("this test called llm.embed; arm B must not call embeddings at request time")

    monkeypatch.setattr("app.llm.chat", refuse_chat)
    monkeypatch.setattr("app.llm.embed", refuse_embed)
    monkeypatch.setattr("app.embeddings.load_vectors", lambda path, model: {"": np.zeros(1024, dtype=np.float32)})


def raw_reading(**overrides: Any) -> dict[str, Any]:
    """Return a default valid RequestReading payload; a plain city name is quoted as itself."""
    if "cities" in overrides:
        overrides["cities"] = [{"name": c, "quote": c} if isinstance(c, str) else c for c in overrides["cities"]]
    return {
        "opportunity_types": [],
        "delivery_modes": [],
        "cities": [],
        "max_budget_sar": None,
        "available_from": None,
        "available_to": None,
        "max_duration_days": None,
        "beginner": False,
        "topic": "",
        "search_terms": [],
        "interest_search_terms": [],
        "matched_title_ids": [],
        "clarify": None,
        **overrides,
    }


def answer_reply(**overrides: Any) -> dict[str, Any]:
    """Return a valid one-call model answer payload (action='answer' with RequestReading fields)."""
    return {"action": "answer", "argument": None, **raw_reading(**overrides)}


def chat_response(
    payload: Any,
    *,
    finish_reason: str = "stop",
    usage: dict[str, Any] | None = None,
    message_overrides: dict[str, Any] | None = None,
    model: str | None = None,
) -> httpx.Response:
    """Build an OpenRouter-style 200 chat completion response."""
    content = payload if payload is None or isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    message: dict[str, Any] = {"content": content, **(message_overrides or {})}
    body: dict[str, Any] = {"choices": [{"finish_reason": finish_reason, "message": message}]}
    if usage is not None:
        body["usage"] = usage
    if model is not None:
        body["model"] = model
    return httpx.Response(200, json=body)


def recommend_reply(
    candidates: list[dict[str, Any]],
    *,
    index: int = 0,
    opportunity_id: str | None = None,
    reason_ar: str = "مطابقة لموضوع البحث.",
) -> dict[str, Any]:
    """Build a recommend action payload citing one candidate card."""
    chosen = (
        next(c for c in candidates if c["opportunity_id"] == opportunity_id)
        if opportunity_id is not None
        else candidates[index]
    )
    return {
        "action": "recommend",
        "argument": None,
        "matches": [
            {
                "opportunity_id": chosen["opportunity_id"],
                "evidence_quote": chosen["title"],
                "reason_ar": reason_ar,
            }
        ],
    }


def make_request(
    query: str = "تحليل البيانات",
    *,
    constraints: dict[str, Any] | None = None,
    profile: dict[str, Any] | None = None,
    resolution: str | None = None,
    request_id: str | None = None,
):
    """Build a DiscoveryRequest with sensible defaults."""
    from app.schemas import DiscoveryRequest

    data: dict[str, Any] = {
        "query": query,
        "profile": profile or {},
        "constraints": constraints or {},
        "constraint_resolution": resolution,
    }
    if request_id is not None:
        data["request_id"] = request_id
    return DiscoveryRequest.model_validate(data)


def make_announcement(
    content: str,
    sid: str = "SRC-1",
    *,
    source_type: str = "web",
    source_name: str = "منصة",
    published_at: str = "2026-10-10T10:00:00+03:00",
):
    """Extract an Announcement from minimal raw fields."""
    from prepare.extraction import extract_announcement

    return extract_announcement(
        {
            "source_id": sid,
            "source_type": source_type,
            "source_name": source_name,
            "published_at": published_at,
            "content": content,
        }
    )


def extract_text(
    content: str,
    sid: str = "SRC-1",
    published: str = "2026-10-10T10:00:00+03:00",
    source: str = "test",
):
    """Extract an Announcement from announcement text published under a plain source name."""
    return make_announcement(content, sid, published_at=published, source_name=source)


def group_of(*announcements: Any, instant: datetime = DEFAULT_NOW):
    """Group the given announcements and return the first opportunity."""
    from app.grouping import resolve_groups

    return resolve_groups(list(announcements), instant)[0]


def assert_values(read: Any, expected: dict[str, Any]) -> None:
    """Check each expected field through `read`; None and booleans are compared by identity."""
    for name, value in expected.items():
        if value is None or isinstance(value, bool):
            assert read(name) is value, name
        else:
            assert read(name) == value, name


def make_opportunity(
    oid: str = "opp-1",
    *,
    source_ids: list[str] | None = None,
    announcements: list[Any] | None = None,
    **fields: Any,
):
    """Build an Opportunity with minimal valid defaults."""
    from app.grouping import Opportunity

    base: dict[str, Any] = {
        "title": "ورشة تجربة",
        "opportunity_type": "workshop",
        "registration_status": "open",
        "delivery_mode": "online",
        "remote_participation_allowed": True,
        "mandatory_requirements": [],
        "fee_sar": 0.0,
    }
    return Opportunity(oid, "v1", {**base, **fields}, source_ids or [f"SRC-{oid}"], announcements or [])


def interpret_reading(request, *, catalog_cities=None, **reading_overrides: Any):
    """Build an Interpretation from a raw RequestReading dict through the shared resolver."""
    from app import main
    from app.data import catalog_cities as read_catalog
    from app.interpretation import resolve_interpretation
    from app.text import BASE_CITY_ALIASES
    from app.reading import RequestReading, ground

    cities = (
        tuple(dict.fromkeys([*catalog_cities, *BASE_CITY_ALIASES]))
        if catalog_cities is not None
        else tuple(read_catalog(main.settings.data_dir)) or BASE_CITY_ALIASES
    )
    reading = RequestReading.model_validate(raw_reading(**reading_overrides), context={"cities": cities})
    return resolve_interpretation(request, ground(reading, request.query))


def configure_model(
    monkeypatch,
    tmp_path,
    *,
    model_name: str = "primary/model:free",
    reasoning_effort: str = "low",
    now: datetime = DEFAULT_NOW,
    **extra_settings: Any,
):
    """Point the app's settings at a configured model, at the clock `now`."""
    from app import main

    deps = main
    updates = {
        "evaluation_time": now,
        "model_api_key": "test-key",
        "model_name": model_name,
        "reasoning_effort": reasoning_effort,
        **extra_settings,
    }
    for key, value in updates.items():
        monkeypatch.setattr(deps.settings, key, value)
    return deps


def api_request(method: str, path: str, **kwargs: Any) -> httpx.Response:
    """Execute a synchronous ASGI request against the FastAPI app."""
    from app.main import app

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            return await api.request(method, path, **kwargs)

    return asyncio.run(run())


@pytest.fixture
def memory_tracer(monkeypatch):
    """Install an in-memory OpenTelemetry tracer on app.infrastructure.observability."""
    sdk = pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from app.infrastructure import observability

    memory = InMemorySpanExporter()
    provider = sdk.TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(memory))
    monkeypatch.setattr(observability, "_tracer", provider.get_tracer("test"))
    return memory
