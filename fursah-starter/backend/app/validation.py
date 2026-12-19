"""Block: check every recommendation against the evidence before it is shown.

Spec
----
validate_recommendations(recs, candidates) -> list[Recommendation]

Input:  the Recommendations your workflow (or agent) wants to show, and the
        Candidates this request actually found.
Output: the same recommendations, unchanged, when every one is backed by the
        data. Otherwise raise EvidenceValidationError with a log message that
        says which recommendation and why.

Rules:
- opportunity_id must be one of the candidates.
- every source_id must belong to that same candidate's opportunity.
- title, location, delivery_mode and deadline must match the candidate's
  settled facts (None where the data says nothing).
- no opportunity recommended twice; at most 3 recommendations.
- a candidate whose availability is not "open" or "unknown" is never shown;
  an "unknown" one is shown only with eligibility_status "uncertain" and a
  caveat that says what is unknown.

A model can invent an ID, a source or a fact; this is where you catch it.

Check: checks/test_validation.py.

Design
------
Every rule is checked for every recommendation and all problems are collected,
so one log line names each bad recommendation and each reason. The list is
never modified: validation decides, it does not repair.
"""
from __future__ import annotations

import logging

from .infrastructure.errors import EvidenceValidationError
from .models import Candidate
from .schemas import EligibilityStatus, Recommendation

MAX_RECOMMENDATIONS = 3
SHOWABLE = {"open", "unknown"}

logger = logging.getLogger(__name__)


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def expected_fields(candidate: Candidate) -> dict:
    """What a recommendation of this candidate must say, from the settled facts."""
    o = candidate.opportunity
    return {
        "title": o.value("title"),
        "location": o.value("city"),
        "delivery_mode": o.value("delivery_mode"),
        "deadline": _iso(o.value("deadline_instant") or o.value("deadline_date")),
    }


def validate_recommendations(recs: list[Recommendation], candidates: list[Candidate]) -> list[Recommendation]:
    by_id = {c.opportunity.opportunity_id: c for c in candidates}
    problems: list[str] = []
    if len(recs) > MAX_RECOMMENDATIONS:
        problems.append(f"{len(recs)} recommendations: at most {MAX_RECOMMENDATIONS} are allowed")

    seen: set[str] = set()
    for index, rec in enumerate(recs, start=1):
        label = f"recommendation {index} ({rec.opportunity_id})"
        if rec.opportunity_id in seen:
            problems.append(f"{label}: the same opportunity is recommended twice")
        seen.add(rec.opportunity_id)

        candidate = by_id.get(rec.opportunity_id)
        if candidate is None:
            problems.append(f"{label}: opportunity_id is not among this request's candidates (invented?)")
            continue

        own_sources = set(candidate.opportunity.source_ids)
        foreign = [sid for sid in rec.source_ids if sid not in own_sources]
        if foreign:
            problems.append(f"{label}: source_ids {foreign} do not belong to this opportunity")

        for name, expected in expected_fields(candidate).items():
            actual = getattr(rec, name)
            if actual != expected:
                problems.append(f"{label}: {name} is {actual!r} but the data says {expected!r}")

        state = candidate.availability.state
        if state not in SHOWABLE:
            problems.append(f"{label}: availability is {state!r}, so it cannot be shown")
        elif state == "unknown":
            if rec.eligibility_status != EligibilityStatus.UNCERTAIN:
                problems.append(f"{label}: availability is unknown, so eligibility_status must be 'uncertain'")
            if not any(c.strip() for c in rec.caveats):
                problems.append(f"{label}: availability is unknown, so a caveat must say what is unknown")

    if problems:
        message = "; ".join(problems)
        logger.warning("recommendations rejected: %s", message)
        raise EvidenceValidationError(message)
    return recs
