"""Block: call the language model, safely.

Spec
----
ModelClient(api_key, model, timeout_seconds, base_url=OPENROUTER_URL)
  complete(messages, response_schema) -> dict

Input:  chat `messages` ([{"role": "system"|"user", "content": "..."}]) and a
        JSON Schema the answer must match.
Output: the parsed JSON object the model returned.

Rules:
- OpenRouter speaks the OpenAI chat-completions API: POST
  {base_url}/chat/completions with "Authorization: Bearer <key>".
  The key is OPENROUTER_API_KEY and the model is FURSAH_MODEL in backend/.env
  (settings.openrouter_api_key, settings.model). Never log or print the key.
- Every call has a time limit (timeout_seconds) -> ModelTimeoutError.
- HTTP 401 -> ModelKeyRejectedError (retrying cannot help).
- HTTP 429 -> ModelRateLimitedError; 5xx or a network error -> retry at most
  twice with a short wait, then ModelExecutionError.
- Answer that is not JSON, or JSON that does not match response_schema
  -> InvalidModelOutputError.
- All errors are in infrastructure/errors.py; their messages are already
  written for users.

Check: checks/test_llm_client.py runs your client against a small local fake
server, so it needs no key and no network.

Design
------
- The schema goes to the provider as `response_format` (structured output),
  so models that support it can only answer in that shape. If the provider
  rejects `response_format` (HTTP 400), the call is sent once more without it
  and the schema is added to the instructions instead. Either way the answer
  is checked here against the schema before anyone uses it.
- temperature 0: the same request should read the same way every time.
- Each complete() is one LLM span: the messages, the parsed answer, the
  token counts the provider reports, and how many HTTP attempts it took.
- The key lives only in the Authorization header. Logs record the status
  code, the model and the attempt, never the headers or the key.
"""
from __future__ import annotations

import json
import logging
import re
import time

import httpx

from ..infrastructure.errors import (
    InvalidModelOutputError,
    ModelExecutionError,
    ModelKeyRejectedError,
    ModelRateLimitedError,
    ModelTimeoutError,
)
from ..infrastructure.observability import start_span
from .schema_check import problems

OPENROUTER_URL = "https://openrouter.ai/api/v1"
MAX_RETRIES = 2
RETRY_WAITS = (0.3, 0.8)

logger = logging.getLogger(__name__)


class ModelClient:
    def __init__(self, api_key: str, model: str, timeout_seconds: float, base_url: str = OPENROUTER_URL) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.base_url = base_url.rstrip("/")
        self.calls = 0
        self.last_usage: dict = {}

    def __repr__(self) -> str:  # never show the key
        return f"ModelClient(model={self.model!r}, base_url={self.base_url!r})"

    def complete(self, messages: list[dict], response_schema: dict) -> dict:
        """One model call, traced as one LLM span (Day 4: input, output, tokens, model)."""
        with start_span("llm.complete", **{
            "openinference.span.kind": "LLM",
            "llm.model_name": self.model,
            "input.value": json.dumps(messages, ensure_ascii=False),
        }) as span:
            answer = self._complete(messages, response_schema)
            usage = self.last_usage or {}
            span.set_attribute("output.value", json.dumps(answer, ensure_ascii=False))
            for key, name in (("prompt_tokens", "llm.token_count.prompt"),
                              ("completion_tokens", "llm.token_count.completion"),
                              ("total_tokens", "llm.token_count.total")):
                if isinstance(usage.get(key), int):
                    span.set_attribute(name, usage[key])
            span.set_attribute("llm.attempts", self.calls)
            return answer

    def _complete(self, messages: list[dict], response_schema: dict) -> dict:
        self.calls = 0
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "answer", "strict": True, "schema": response_schema},
            },
        }
        try:
            reply = self._post(body)
        except _StructuredOutputRejected:
            fallback = dict(body)
            fallback.pop("response_format")
            fallback["messages"] = [*messages, {
                "role": "system",
                "content": "Answer with one JSON object only, no prose, matching this JSON Schema:\n"
                           + json.dumps(response_schema, ensure_ascii=False),
            }]
            reply = self._post(fallback, allow_fallback=False)
        return self._parse(reply, response_schema)

    # --- HTTP -------------------------------------------------------------
    def _post(self, body: dict, allow_fallback: bool = True) -> dict:
        url = f"{self.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
                   "X-Title": "FURSAH"}
        attempt = 0
        while True:
            attempt += 1
            self.calls += 1
            try:
                with httpx.Client(timeout=httpx.Timeout(self.timeout_seconds)) as http:
                    response = http.post(url, headers=headers, json=body)
            except httpx.TimeoutException as exc:
                logger.warning("model call timed out after %ss (model=%s)", self.timeout_seconds, self.model)
                raise ModelTimeoutError() from exc
            except httpx.HTTPError as exc:
                if attempt <= MAX_RETRIES:
                    logger.warning("model call failed (%s), retry %d", type(exc).__name__, attempt)
                    time.sleep(RETRY_WAITS[attempt - 1])
                    continue
                raise ModelExecutionError(f"network error calling the model: {type(exc).__name__}") from exc

            status = response.status_code
            if status == 401:
                logger.error("the model provider rejected the API key (401)")
                raise ModelKeyRejectedError()
            if status == 429:
                retry_after = _float(response.headers.get("Retry-After"))
                logger.warning("the model provider is rate limiting (429)")
                raise ModelRateLimitedError(retry_after=retry_after)
            if status >= 500:
                if attempt <= MAX_RETRIES:
                    logger.warning("model provider answered %d, retry %d", status, attempt)
                    time.sleep(RETRY_WAITS[attempt - 1])
                    continue
                raise ModelExecutionError(f"the model provider answered {status}")
            if status == 400 and allow_fallback and "response_format" in body:
                logger.info("provider rejected structured output for %s; retrying without it", self.model)
                raise _StructuredOutputRejected()
            if status >= 400:
                logger.error("model provider answered %d: %s", status, _short(response.text))
                raise ModelExecutionError(f"the model provider answered {status}")
            try:
                return response.json()
            except ValueError as exc:
                raise InvalidModelOutputError("the provider's reply is not JSON") from exc

    # --- answer -------------------------------------------------------------
    def _parse(self, reply: dict, schema: dict) -> dict:
        if not isinstance(reply, dict):
            raise InvalidModelOutputError("the provider's reply is not an object")
        self.last_usage = reply.get("usage") or {}
        choices = reply.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise InvalidModelOutputError("the provider's reply has no answer")
        message = choices[0].get("message") or {}
        if message.get("refusal"):
            raise ModelExecutionError("the model refused to answer")
        content = message.get("content")
        if isinstance(content, list):  # some providers send content parts
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        if not isinstance(content, str) or not content.strip():
            raise InvalidModelOutputError("the model's answer is empty")
        try:
            answer = json.loads(_strip_fences(content))
        except ValueError as exc:
            logger.warning("model answer is not JSON: %s", _short(content))
            raise InvalidModelOutputError("the model's answer is not JSON") from exc
        if not isinstance(answer, dict):
            raise InvalidModelOutputError("the model's answer is not a JSON object")
        found = problems(answer, schema)
        if found:
            logger.warning("model answer does not match the schema: %s", "; ".join(found[:5]))
            raise InvalidModelOutputError("the model's answer does not match the schema: " + "; ".join(found[:3]))
        return answer


class _StructuredOutputRejected(Exception):
    pass


def _strip_fences(text: str) -> str:
    text = text.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    return fenced.group(1) if fenced else text


def _short(text: str, limit: int = 300) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def _float(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None
