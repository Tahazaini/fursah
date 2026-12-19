"""Block: the actions your code or an agent may take.

Every tool returns plain JSON-ready dicts and names the source_ids behind
what it returns, so a later step (or a grader) can check them. An agent sees
only what a tool returns: put the facts it needs, with their quotes, in the
result.

Spec
----
search_opportunities(repository, filters, profile, now, top_k=10) -> list[dict]
    Run the rules and the ranking: availability (rules.availability),
    constraints (rules.constraints), then search.retrieval on filters.topic.
    Leave out what cannot be registered for or fails a constraint; keep
    "unknown" ones and say so. Each item: opportunity_id, title, source_ids,
    availability state and reason, constraint verdict, unknowns, score. Use
    these exact keys: opportunity_id, title, source_ids, availability_state,
    availability_reason, constraint_verdict, unknowns, score.

get_opportunity_details(opportunity_id, candidates) -> dict
    The settled facts of one candidate, each with its quote and source_id.
    An opportunity_id that is not among `candidates` (the ones this request
    found) raises ToolExecutionError: a tool never reaches outside the search.
    Shape: opportunity_id, source_ids and facts, where facts maps a field name
    to {value, quote, source_id}. Dates are written as ISO text. A field the
    data does not state is left out of facts: an unknown fee is not 0.

check_deadline(repository, opportunity_id, now) -> dict
    opportunity_id, state, reason, can_register, source_ids.
    An unknown ID raises ToolExecutionError.

Check: checks/test_tools.py.

Design
------
`find_candidates` does the work and returns Candidate objects (the workflow
needs them for validation); `search_opportunities` is the same search as
plain dicts for an agent or a log. Order inside find_candidates: the cheap
rules first (availability, then constraints), the ranking last, on what is
left.
"""
from __future__ import annotations

import json
import weakref
from collections import Counter
from datetime import date, datetime

from .infrastructure.errors import ToolExecutionError
from .infrastructure.observability import start_span
from .models import Candidate, Opportunity, SearchFilters
from .repository import OpportunityRepository
from .rules.availability import availability
from .rules.constraints import check_constraints
from .schemas import UserProfile
from .search.retrieval import search, vocabulary, words

REGISTRABLE = {"open", "unknown"}


def find_candidates(repository: OpportunityRepository, filters: SearchFilters, profile: UserProfile,
                    now: datetime, top_k: int = 10) -> list[Candidate]:
    """Every opportunity someone could still register for that does not fail the request, best topic match first.

    Three custom spans (Day 4 · 2.2) record what no framework sees: which opportunities each rule removed
    and why, and how the survivors were ranked. Attributes hold source IDs, so graders compare them with
    the labelled source IDs directly.
    """
    with start_span("rules.availability", now=now.isoformat()) as span:
        registrable, dropped = [], Counter()
        for opportunity in repository.all():
            state = availability(opportunity, now)
            if state.state in REGISTRABLE:
                registrable.append((opportunity, state))
            else:
                dropped[state.state] += 1
        span.set_attribute("kept_count", len(registrable))
        span.set_attribute("dropped_count", sum(dropped.values()))
        span.set_attribute("dropped_by_state", json.dumps(dict(sorted(dropped.items()))))

    with start_span("rules.constraints", filters=json.dumps(filters.readable, ensure_ascii=False)) as span:
        passed, failed = [], []
        for opportunity, state in registrable:
            result = check_constraints(opportunity, filters, profile)
            if result.verdict == "fails":
                failed.append(opportunity)
                continue
            passed.append(Candidate(opportunity, state, result))
        span.set_attribute("kept_count", len(passed))
        span.set_attribute("failed_count", len(failed))
        span.set_attribute("unknown_count", sum(c.constraints.verdict == "unknown" for c in passed))

    with start_span("search.rank", topic=filters.topic, top_k=top_k, pool=len(passed)) as span:
        known = known_words(repository)
        span.set_attribute("ignored_words", [w for w in dict.fromkeys(words(filters.topic)) if not known.get(w)])
        ranked = search(filters.topic, passed, top_k, known)
        span.set_attribute("candidate_ids", [c.opportunity.opportunity_id for c in ranked])
        span.set_attribute("candidate_source_ids", [sid for c in ranked for sid in c.source_ids])
        span.set_attribute("scores", [float(c.score) for c in ranked])
        span.set_attribute("availability_states", [c.availability.state for c in ranked])
        span.set_attribute("constraint_verdicts", [c.constraints.verdict for c in ranked])
    return ranked


_VOCABULARIES: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def known_words(repository) -> Counter:
    """The store's vocabulary, built once per repository."""
    try:
        cached = _VOCABULARIES.get(repository)
    except TypeError:  # an object that cannot be weakly referenced
        cached = None
    if cached is None:
        cached = vocabulary(repository.all())
        try:
            _VOCABULARIES[repository] = cached
        except TypeError:
            pass
    return cached


def candidate_summary(candidate: Candidate) -> dict:
    o = candidate.opportunity
    return {
        "opportunity_id": o.opportunity_id,
        "title": o.value("title"),
        "source_ids": list(o.source_ids),
        "availability_state": candidate.availability.state,
        "availability_reason": candidate.availability.reason,
        "constraint_verdict": candidate.constraints.verdict,
        "unknowns": list(candidate.constraints.unknowns),
        "missing_profile_fields": list(candidate.constraints.missing_profile_fields),
        "score": candidate.score,
        "opportunity_type": o.value("opportunity_type"),
        "city": o.value("city"),
        "delivery_mode": o.value("delivery_mode"),
        "fee_sar": o.value("fee_sar"),
        "deadline": _json(o.value("deadline_instant") or o.value("deadline_date")),
        "conflicts": sorted(o.conflicts),
    }


def search_opportunities(repository: OpportunityRepository, filters: SearchFilters, profile: UserProfile,
                         now: datetime, top_k: int = 10) -> list[dict]:
    return [candidate_summary(c) for c in find_candidates(repository, filters, profile, now, top_k)]


def get_opportunity_details(opportunity_id: str, candidates: list[Candidate]) -> dict:
    candidate = next((c for c in candidates if c.opportunity.opportunity_id == opportunity_id), None)
    if candidate is None:
        raise ToolExecutionError(f"get_opportunity_details: {opportunity_id!r} is not among this request's candidates")
    o = candidate.opportunity
    facts = {}
    for name, fact in o.facts.items():
        if fact.value is None:
            continue
        facts[name] = {"value": _json(fact.value), "quote": fact.quote, "source_id": source_of(o, fact.quote)}
    return {
        "opportunity_id": o.opportunity_id,
        "source_ids": list(o.source_ids),
        "facts": facts,
        "conflicts": {name: [_json(v) for v in o.conflict_values.get(name, [])] for name in sorted(o.conflicts)},
        "availability_state": candidate.availability.state,
        "availability_reason": candidate.availability.reason,
    }


def check_deadline(repository: OpportunityRepository, opportunity_id: str, now: datetime) -> dict:
    opportunity = repository.get(opportunity_id)
    if opportunity is None:
        raise ToolExecutionError(f"check_deadline: unknown opportunity {opportunity_id!r}")
    state = availability(opportunity, now)
    return {
        "opportunity_id": opportunity.opportunity_id,
        "state": state.state,
        "reason": state.reason,
        "can_register": state.can_register,
        "source_ids": list(opportunity.source_ids),
    }


def source_of(opportunity: Opportunity, quote: str) -> str:
    """The latest announcement whose text holds this quote."""
    for announcement in reversed(opportunity.announcements):
        if quote and quote in announcement.content:
            return announcement.source_id
    return opportunity.source_ids[-1]


def _json(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [_json(v) for v in value]
    if isinstance(value, set):
        return sorted(_json(v) for v in value)
    return value
