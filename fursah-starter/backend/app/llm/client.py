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
"""
from __future__ import annotations

OPENROUTER_URL = "https://openrouter.ai/api/v1"


class ModelClient:
    def __init__(self, api_key: str, model: str, timeout_seconds: float, base_url: str = OPENROUTER_URL) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.base_url = base_url.rstrip("/")

    def complete(self, messages: list[dict], response_schema: dict) -> dict:
        raise NotImplementedError("ModelClient.complete")
