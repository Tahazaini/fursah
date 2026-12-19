"""The one place the app calls a model: `chat` and `embed` over OpenRouter, two attempts each, one span per attempt."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
import math
import ssl
from typing import Any, TypeVar

import certifi
import httpx
from opentelemetry import trace
from pydantic import ValidationError

from .infrastructure.config import Settings
from .infrastructure.errors import ErrorCode, FursahError
from .infrastructure.observability import start_span

logger = logging.getLogger(__name__)

T = TypeVar("T")
CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
EMBED_URL = "https://openrouter.ai/api/v1/embeddings"
ATTEMPTS = 2
RATE_LIMIT_WAIT_SECONDS = 1.0
TOKEN_ATTRIBUTES = {
    "prompt_tokens": "llm.token_count.prompt",
    "completion_tokens": "llm.token_count.completion",
    "total_tokens": "llm.token_count.total",
    "cost": "llm.cost.total",
}
REFUSED = {401: ErrorCode.MODEL_KEY_REJECTED, 402: ErrorCode.MODEL_NO_CREDITS}
NOT_RETRIED = {ErrorCode.MODEL_KEY_REJECTED, ErrorCode.MODEL_NO_CREDITS, ErrorCode.MODEL_REQUEST_REFUSED}
_client: httpx.AsyncClient | None = None


def setup_problem(settings: Settings) -> str | None:
    """What stops any model call with these settings, or None. It names the setting to change."""
    if not settings.effective_api_key:
        return "no API key is set: OPENROUTER_API_KEY is empty"
    if not settings.model_name.strip():
        return "FURSAH_MODEL_NAME is empty"
    return None


async def close() -> None:
    """Close the shared HTTP client, if a call has opened one."""
    global _client
    client, _client = _client, None
    if client is not None:
        await client.aclose()


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(verify=ssl.create_default_context(cafile=certifi.where()))
    return _client


def _refusal(status: Any, detail: str) -> FursahError:
    """The error for a provider status: the HTTP one, or the code of an error object inside a 200 body."""
    if status in (408, 504):
        code = ErrorCode.MODEL_TIMEOUT
    elif status == 429:
        code = ErrorCode.MODEL_RATE_LIMITED
    elif isinstance(status, int) and 400 <= status < 500:
        code = REFUSED.get(status, ErrorCode.MODEL_REQUEST_REFUSED)
    else:
        code = ErrorCode.MODEL
    return FursahError(code, detail)


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


async def _post(settings: Settings, url: str, payload: dict[str, Any], timeout: float, span: trace.Span) -> dict:
    """One HTTP request. A failure becomes the error code the client sees; a reply that is not an object is invalid."""
    try:
        reply = await _http().post(
            url, json=payload, headers={"Authorization": "Bearer " + settings.effective_api_key}, timeout=timeout
        )
    except httpx.TimeoutException as exc:
        raise FursahError(ErrorCode.MODEL_TIMEOUT) from exc
    except httpx.HTTPError as exc:
        raise FursahError(ErrorCode.MODEL) from exc
    span.set_attribute("http.status_code", reply.status_code)
    try:
        body = reply.json()
    except ValueError:
        body = None
    choices = body.get("choices") if isinstance(body, dict) else None
    first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    error = (body.get("error") if isinstance(body, dict) else None) or first.get("error")
    if reply.status_code >= 400 or error:
        message = error.get("message") if isinstance(error, dict) else error
        code = error.get("code") if isinstance(error, dict) else None
        raise _refusal(reply.status_code if reply.status_code >= 400 else code, str(message or "")[:300])
    if not isinstance(body, dict):
        raise FursahError(ErrorCode.INVALID_MODEL_OUTPUT)
    usage = body.get("usage")
    for name, attribute in TOKEN_ATTRIBUTES.items():
        if isinstance(usage, dict) and _finite(usage.get(name)):
            span.set_attribute(attribute, usage[name])
    return body


async def _attempts(name: str, model: str, send: Callable[[trace.Span], Awaitable[T]]) -> T:
    """Run `send` up to twice, each time in its own LLM span. A request the provider refused is not repeated."""
    number = 0
    while True:
        number += 1
        try:
            with start_span(name, **{"llm.model_name": model, "openinference.span.kind": "LLM"}) as span:
                try:
                    return await send(span)
                except (ValidationError, ValueError, KeyError, IndexError, TypeError) as exc:
                    raise FursahError(ErrorCode.INVALID_MODEL_OUTPUT) from exc
        except FursahError as error:
            logger.warning("Model call to %s failed: %s", model, error.for_operator())
            if error.code in NOT_RETRIED or number >= ATTEMPTS:
                raise
            if error.code == ErrorCode.MODEL_RATE_LIMITED:
                await asyncio.sleep(RATE_LIMIT_WAIT_SECONDS)


def _check_ready(settings: Settings) -> None:
    if problem := setup_problem(settings):
        logger.warning("No model call was made: %s", problem)
        raise FursahError(ErrorCode.MODEL_NOT_CONFIGURED, problem)


def _reply_object(body: dict[str, Any]) -> dict[str, Any]:
    """The JSON object of a complete, ordinary chat reply. Anything else is invalid output."""
    choice = body["choices"][0]
    message = choice["message"]
    if choice.get("finish_reason") != "stop" or message.get("refusal") or message.get("tool_calls"):
        raise FursahError(ErrorCode.INVALID_MODEL_OUTPUT)
    parsed = json.loads(message["content"])
    if not isinstance(parsed, dict):
        raise FursahError(ErrorCode.INVALID_MODEL_OUTPUT)
    return parsed


async def chat(
    settings: Settings,
    system: str,
    user: str,
    schema: dict[str, Any],
    parse: Callable[[dict[str, Any]], T],
    *,
    name: str,
    max_tokens: int,
) -> T:
    """Ask the model for a JSON object that fits `schema`, and return `parse` of it.

    `parse` runs inside the attempt: a reply it rejects (by raising) is retried like any other invalid reply.
    """
    _check_ready(settings)
    effort = settings.reasoning_effort
    payload = {
        "model": settings.model_name,
        "temperature": 0,
        "max_tokens": max_tokens if effort == "none" else max(max_tokens, 2000),
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
        "reasoning": {"enabled": False} if effort == "none" else {"effort": effort},
    }

    async def send(span: trace.Span) -> T:
        body = await _post(settings, CHAT_URL, payload, settings.model_timeout_seconds, span)
        return parse(_reply_object(body))

    return await _attempts("llm.chat", settings.model_name, send)


async def embed(settings: Settings, texts: list[str], timeout: float | None = None) -> list[list[float]]:
    """One vector per text, in order, all of one dimension, from one request."""
    _check_ready(settings)
    payload = {"model": settings.embedding_model, "input": texts}

    async def send(span: trace.Span):
        body = await _post(settings, EMBED_URL, payload, timeout or settings.model_timeout_seconds, span)
        rows = sorted(body["data"], key=lambda row: row["index"])
        found = [row["embedding"] for row in rows]
        if [row["index"] for row in rows] != list(range(len(texts))) or not all(
            vector and all(_finite(x) for x in vector) for vector in found
        ):
            raise FursahError(ErrorCode.INVALID_MODEL_OUTPUT)
        return [[float(x) for x in vector] for vector in found]

    vectors = await _attempts("llm.embed", settings.embedding_model, send)
    if len({len(vector) for vector in vectors}) > 1:
        raise FursahError(ErrorCode.INVALID_MODEL_OUTPUT)
    return vectors
