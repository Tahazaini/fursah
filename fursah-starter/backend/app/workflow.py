"""One search from request to answer: build the available title catalog, read and match in one call, then filter."""

from __future__ import annotations

import asyncio
import json

from .agent import read_and_match
from .cards import describe_filters, question
from .data import Deps
from .infrastructure.errors import ErrorCode, FursahError
from .infrastructure.observability import start_span
from .interpretation import resolve_interpretation
from .schemas import DiscoveryRequest, DiscoveryResponse
from .search import search, title_catalog_for


async def discover(request: DiscoveryRequest, deps: Deps) -> DiscoveryResponse:
    """Answer one search, within the time the settings allow for it. Every span of the search is under this one."""
    with start_span(
        "workflow.discover",
        request_id=request.request_id,
        evaluation_time=deps.evaluation_time.isoformat(),
        **{"openinference.span.kind": "CHAIN"},
    ) as span:
        try:
            async with asyncio.timeout(deps.settings.workflow_timeout_seconds):
                result = await _run(request, deps)
        except TimeoutError as exc:
            raise FursahError(
                ErrorCode.INTERNAL, status=504, message="The search ran out of time before a result was ready."
            ) from exc
        span.set_attribute("outcome", result.status.value)
        span.set_attribute("recommendation_count", len(result.recommendations))
        return result


async def _run(request: DiscoveryRequest, deps: Deps) -> DiscoveryResponse:
    snapshot = await asyncio.to_thread(deps.repository.snapshot, deps.evaluation_time)
    catalog = await asyncio.to_thread(title_catalog_for, snapshot, deps.evaluation_time)
    reading = await read_and_match(request, catalog, deps)
    with start_span("resolve_constraints") as span:
        criteria = resolve_interpretation(request, reading)
        filters = criteria.filters.for_trace(deps.cities)
        span.set_attribute("effective_filters", json.dumps(filters, default=str, ensure_ascii=False))
        span.set_attribute("has_subject", bool(criteria.topic_query or criteria.terms))
        span.set_attribute(
            "conflict_fields", ["query"] if criteria.clarification else [c.field for c in criteria.conflicts]
        )
    common = {
        "request_id": request.request_id or "unassigned",
        "interpreted_filters": describe_filters(criteria.filters),
    }
    if criteria.conflict:
        return question(common, criteria)
    return await search(request, criteria, deps, snapshot, catalog, common)
