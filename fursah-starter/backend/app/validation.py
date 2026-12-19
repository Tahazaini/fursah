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
"""
from __future__ import annotations

from .models import Candidate
from .schemas import Recommendation


def validate_recommendations(recs: list[Recommendation], candidates: list[Candidate]) -> list[Recommendation]:
    raise NotImplementedError("validate_recommendations")
