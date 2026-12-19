"""One case sent to the app, and its reply checked with the rules the UI applies before any grader sees it."""

from __future__ import annotations

import re
from typing import Any

import httpx
from app.schemas import DiscoveryResponse, DiscoveryStatus

from evals.in_process_app import output_hidden

SECRET = re.compile(r"(sk-[A-Za-z0-9_\-]{6,}|Bearer\s+\S+|api[_-]?key\s*[=:]\s*\S+)", re.IGNORECASE)

Problem = tuple[str, str]


def summarize(text, limit: int = 200) -> str:
    """One line, secrets redacted, truncated: safe to print and to save."""
    line = SECRET.sub("[redacted]", " ".join(str(text).split()))
    return line if len(line) <= limit else line[: limit - 1] + "…"


def as_error(case: dict, message: str, code: str) -> DiscoveryResponse:
    """What the UI shows for a reply it cannot use: an error."""
    return DiscoveryResponse(
        request_id=case["case_id"], status=DiscoveryStatus.ERROR, message=message[:300], error_code=code
    )


def _unstructured_error_text(body) -> str:
    """The message and details of a body that is not a discovery reply, such as a generic 500 or 422."""
    if not isinstance(body, dict):
        return " "
    return f"{body.get('message', '')} {body.get('details', '')}"


def _contract_problem(case: dict, code: int, body: dict) -> tuple[DiscoveryResponse, Problem | None]:
    """Check a structured body against the response contract, the request it answers and its HTTP status."""
    try:
        response = DiscoveryResponse.model_validate(body)
    except Exception as exc:
        why = f"HTTP {code}: the body breaks the DiscoveryResponse contract: {summarize(exc, 160)}"
        return as_error(case, why, "EVAL_BAD_CONTRACT"), ("protocol", why)
    if response.request_id != case["case_id"]:
        why = f"request_id {response.request_id!r} is not the request's {case['case_id']!r}: echo request.request_id"
        return as_error(case, why, "EVAL_WRONG_REQUEST_ID"), ("protocol", why)
    if not 200 <= code < 300 and response.status != DiscoveryStatus.ERROR:
        why = (
            f"HTTP {code} with a {response.status.value!r} body: the UI rejects every non-2xx reply, "
            f"so users see an error, not this answer"
        )
        return as_error(case, why, "EVAL_HTTP_STATUS"), ("protocol", why)
    return response, None


async def run_case(client: httpx.AsyncClient, case: dict) -> tuple[Any, Problem | None]:
    """The reply to grade, and a problem: None, ("protocol", why) or ("execution", why).

    Protocol invariants are checked before any grader, with the same rules as the UI
    (frontend/src/api/client.ts): any non-2xx reply is an error whatever its body.
    A structured error (status "error") is a legitimate reply on any HTTP code.
    """
    payload = {
        "request_id": case["case_id"],
        "query": case["query"],
        "profile": case["profile"],
        "constraints": case["constraints"],
    }
    try:
        with output_hidden():
            reply = await client.post("/api/v1/discover", json=payload)
    except Exception as exc:
        why = f"{type(exc).__name__}: {exc}"
        return as_error(case, why, "EVAL_EXCEPTION"), ("execution", why)
    code = reply.status_code
    try:
        body = reply.json()
    except ValueError:
        why = f"HTTP {code}: the response is not valid JSON"
        return as_error(case, why, "EVAL_BAD_JSON"), ("execution", why)
    if not isinstance(body, dict) or "status" not in body:
        why = f"HTTP {code}: {_unstructured_error_text(body)}"
        return as_error(case, why, "EVAL_EXCEPTION"), ("execution", why)
    return _contract_problem(case, code, body)
