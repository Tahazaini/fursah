"""Day 4 · 2.3: code graders, one per component from your 2.1 audit.

Every grader has the same signature:

    grader(case, response, spans) -> Grade | None

case      one line of dev_cases.jsonl. Its "expected" block holds:
            status                 "ok" or "no_match"
            acceptable_source_ids  recommending ANY source of these opportunities is correct
            excluded_source_ids    {source_id: reason}: recommending these is wrong, even
                                   next to an acceptable source in the same recommendation
            uncertain_source_ids   {source_id: reason}: availability unknown; a recommendation
                                   made only of these is not graded (always empty in no_match cases)
response  the DiscoveryResponse your workflow.discover() returned
spans     {span name: attributes} for this case's trace; the last span wins when a name
          repeats. spans.all(name) returns every span with that name, in order.

Return None when the case has nothing to check for this metric (e.g. no acceptable IDs).
Put the expected and the actual value in `reason`: it is printed under every failing case.
"""
from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass
class Grade:
    metric: str
    score: float  # 0..1
    reason: str = ""  # "expected X, got Y"


def tool_inputs(spans, tool_name: str) -> list[dict]:
    """Arguments of every call to `tool_name`, for any framework that records tool spans.

    LangChain, LangGraph and PydanticAI all record `tool.name` and the arguments as JSON in
    `input.value`. Without a framework, record them yourself on a custom span with the same keys.
    Exception: LangChain records a tool with ONE argument as the bare value, not JSON; that
    call comes back as {"raw": value}. Print tool_inputs(...) once to see what yours returns.
    """
    calls = []
    for attributes in spans.all_spans():
        if attributes.get("tool.name") == tool_name:
            value = attributes.get("input.value") or "{}"
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                parsed = None
            calls.append(parsed if isinstance(parsed, dict) else {"raw": value})
    return calls


# --- Given: is the outcome right? ---------------------------------------------------

def grade_status(case, response, spans):
    expected = case["expected"]["status"]
    got = response.status.value
    return Grade("e2e.status", float(got == expected), f"expected {expected!r}, got {got!r}")


# --- Given: are the recommended sources the labelled ones? ---


def grade_sources(case, response, spans):
    if response.status.value != "ok":
        return None
    expected = case["expected"]
    accepted = set(expected["acceptable_source_ids"])
    excluded = set(expected["excluded_source_ids"])
    uncertain = set(expected["uncertain_source_ids"])
    seen_accepted = False
    problems = []
    for rec in response.recommendations:
        ids = set(rec.source_ids)
        unrecognized = ids - accepted - excluded - uncertain
        if ids & excluded:
            problems.append("excluded: " + ", ".join(sorted(ids & excluded)))
        if unrecognized:
            problems.append("unrecognized: " + ", ".join(sorted(unrecognized)))
        if ids & accepted and not ids & excluded and not unrecognized:
            seen_accepted = True
    if accepted and not seen_accepted:
        problems.append("no labeled acceptable source returned")
    return Grade("e2e.source_evidence", float(not problems), "; ".join(problems))


# --- Our graders: one per component of our design (day4/2.1-audit/audit_template.md). ---
#
# The design is a fixed pipeline (backend/DESIGN.md). Each grader reads the span its component
# records (2.2) and compares it with the labelled source IDs of the case. All are code, except
# judge_reason (an LLM judge, off unless FURSAH_JUDGE_MODEL is set).

AVAILABILITY_REASONS = {"deadline_passed", "activity_ended", "status_cancelled", "status_closed", "not_yet_open"}
CONSTRAINT_REASONS = {"location_not_preferred", "delivery_not_requested", "type_not_requested", "over_budget",
                      "outside_dates", "skill_missing"}
UNVERIFIABLE_REASONS = {"fee_unknown"}


def _span(spans, name):
    found = spans.get(name)
    return found if isinstance(found, dict) else None


def _list(attributes, key):
    value = (attributes or {}).get(key)
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _excluded_for(case, reasons):
    return {sid for sid, why in case["expected"].get("excluded_source_ids", {}).items() if why in reasons}


def _recommended_sources(response):
    return [set(rec.source_ids) for rec in response.recommendations]


# understanding.read_request (model + checks) -> SearchFilters.  Deterministic.
def grade_reading(case, response, spans):
    """Every value the user set in the form must reach the filters, and the topic must not be empty."""
    span = _span(spans, "understanding.read_request")
    if span is None or response.status.value == "error":  # an error says nothing about the reading
        return None
    form = case.get("constraints", {})
    expected = {
        "filters.cities": sorted(form.get("location_preference") or []),
        "filters.types": sorted(form.get("opportunity_types") or []),
        "filters.modes": sorted(form.get("delivery_modes") or []),
        "filters.budget": float(form["max_budget_sar"]) if form.get("max_budget_sar") is not None else -1.0,
        "filters.from": form.get("available_from") or "",
        "filters.to": form.get("available_to") or "",
    }
    if case["expected"]["status"] == "needs_info":  # the case is about a disagreement: the form need not win
        expected = {}
    wrong = []
    for key, want in expected.items():
        got = span.get(key)
        got = sorted(_list(span, key)) if isinstance(want, list) else got
        if got != want:
            wrong.append(f"{key}: expected {want!r}, got {got!r}")
    if not str(span.get("filters.topic") or "").strip():
        wrong.append("filters.topic: expected a topic, got nothing")
    return Grade("understanding.filters", float(not wrong), "; ".join(wrong) or "the form values reached the filters")


# rules.availability -> what can still be registered for.  Verifiable (needs the labels).
def grade_availability_rule(case, response, spans):
    """No opportunity that cannot be registered for (closed, cancelled, passed, ended, not open) reaches ranking."""
    labelled = _excluded_for(case, AVAILABILITY_REASONS)
    rank = _span(spans, "search.rank")
    if not labelled or rank is None:
        return None
    leaked = labelled & set(_list(rank, "candidate_source_ids"))
    recommended = labelled & set().union(*_recommended_sources(response)) if response.recommendations else set()
    leaked |= recommended
    reasons = case["expected"]["excluded_source_ids"]
    return Grade("rules.availability", float(not leaked),
                 f"expected none of {len(labelled)} unavailable sources, got "
                 + (", ".join(f"{sid} ({reasons[sid]})" for sid in sorted(leaked)) or "none"))


# rules.constraints (+ the choose step for unverifiable limits).  Verifiable.
def grade_constraint_rule(case, response, spans):
    """Sources that fail a constraint never reach ranking; a limit the data cannot confirm is never recommended."""
    failing = _excluded_for(case, CONSTRAINT_REASONS)
    unverifiable = _excluded_for(case, UNVERIFIABLE_REASONS)
    rank = _span(spans, "search.rank")
    if not (failing or unverifiable) or rank is None:
        return None
    candidates = set(_list(rank, "candidate_source_ids"))
    recommended = set().union(*_recommended_sources(response)) if response.recommendations else set()
    problems = sorted(failing & candidates)
    problems += sorted(unverifiable & recommended)
    reasons = case["expected"]["excluded_source_ids"]
    return Grade("rules.constraints", float(not problems),
                 "expected no constraint failures, got " + (", ".join(f"{s} ({reasons[s]})" for s in problems) or "none"))


# search.rank -> top candidates.  Verifiable.
def grade_retrieval_recall(case, response, spans):
    """For an ok case, at least one acceptable source is among the ranked candidates."""
    accepted = set(case["expected"].get("acceptable_source_ids") or [])
    rank = _span(spans, "search.rank")
    if not accepted or rank is None:
        return None
    found = accepted & set(_list(rank, "candidate_source_ids"))
    return Grade("search.recall@10", float(bool(found)),
                 f"expected one of {sorted(accepted)}, got {sorted(found) or 'none'} among the candidates")


def grade_retrieval_precision(case, response, spans):
    """Ranked candidates are on topic: every candidate source appears in one of the case's labelled lists."""
    rank = _span(spans, "search.rank")
    if rank is None:
        return None
    candidates = set(_list(rank, "candidate_source_ids"))
    if not candidates:
        return None
    e = case["expected"]
    labelled = set(e.get("acceptable_source_ids") or []) | set(e.get("excluded_source_ids") or {}) | set(
        e.get("uncertain_source_ids") or {})
    if not labelled:
        return None
    off_topic = sorted(candidates - labelled)
    return Grade("search.precision", 1 - len(off_topic) / len(candidates),
                 f"expected every candidate on topic, got {len(off_topic)} off topic: {', '.join(off_topic[:5])}")


# workflow.choose -> up to 3.  Verifiable: prefer what is confirmed over what is uncertain.
def grade_choice(case, response, spans):
    """Share of graded recommendations that are acceptable (uncertain-only ones are not graded)."""
    if response.status.value != "ok":
        return None
    e = case["expected"]
    accepted, uncertain = set(e.get("acceptable_source_ids") or []), set(e.get("uncertain_source_ids") or {})
    graded = [ids for ids in _recommended_sources(response) if not ids <= uncertain]
    if not graded:
        return None
    good = sum(1 for ids in graded if ids & accepted)
    return Grade("choose.accepted_share", good / len(graded), f"expected all acceptable, got {good}/{len(graded)}")


# build_recommendation + validate_recommendations -> the answer.  Deterministic.
def grade_uncertainty_flagged(case, response, spans):
    """A recommendation whose availability is genuinely unknown says so: eligibility uncertain and a caveat."""
    uncertain = set(case["expected"].get("uncertain_source_ids") or {})
    flagged = [rec for rec in response.recommendations if set(rec.source_ids) <= uncertain]
    if not flagged:
        return None
    bad = [rec.opportunity_id for rec in flagged if rec.eligibility_status.value != "uncertain" or not rec.caveats]
    return Grade("answer.uncertainty_flagged", float(not bad),
                 f"expected uncertain + caveat on {len(flagged)}, got unflagged: {bad or 'none'}")


# workflow.explain_no_match -> message.  Deterministic.
def grade_no_match_reason(case, response, spans):
    """A no_match says what was searched and why nothing fits, in numbers."""
    if response.status.value != "no_match":
        return None
    span = _span(spans, "understanding.read_request") or {}
    topic = str(span.get("filters.topic") or "")
    message = response.message
    problems = []
    if topic and topic not in message:
        problems.append(f"the topic «{topic}» is not named")
    if not any(ch.isdigit() for ch in message) and "لم أجد" not in message:
        problems.append("no reason: neither counts nor «nothing on this topic»")
    return Grade("answer.no_match_reason", float(not problems), "; ".join(problems) or "explained")


# needs_info (team cases).  Deterministic.
def grade_needs_info(case, response, spans):
    """When the case expects a question, the reply asks about exactly the expected fields."""
    expected = case["expected"].get("missing_fields")
    if expected is None:
        return None
    got = sorted(response.missing_fields)
    return Grade("answer.needs_info", float(got == sorted(expected)), f"expected {sorted(expected)}, got {got}")


# llm.complete (the only model call).  Deterministic, from the trace.
def grade_llm_span(case, response, spans):
    """Exactly one LLM span per search, carrying its token counts."""
    calls = spans.all("llm.complete")
    if response.status.value == "error":
        return None
    problems = []
    if len(calls) != 1:
        problems.append(f"expected 1 LLM span, got {len(calls)}")
    elif not isinstance(calls[0].get("llm.token_count.prompt"), int):
        problems.append("the LLM span has no token counts")
    return Grade("trace.llm_span", float(not problems), "; ".join(problems) or "one LLM span with tokens")


# The wording of reason/caveats.  Subjective -> LLM judge (off by default).
JUDGE_RUBRIC = """You grade one recommendation from an Arabic opportunity-search app.
Score 1 if the reason is true to the evidence, names why it fits the request, and the caveats name
every uncertainty in the evidence; 0.5 if it is true but vague or misses a caveat; 0 if it states
anything the evidence does not support. Answer as JSON: {"score": 0|0.5|1, "why": "..."}"""


def judge_reason(case, response, spans):
    """LLM judge for the wording. Runs only when FURSAH_JUDGE_MODEL is set (it needs your key)."""
    import os

    model = os.environ.get("FURSAH_JUDGE_MODEL", "").strip()
    if not model or response.status.value != "ok":
        return None
    from app.infrastructure.config import get_settings
    from app.llm.client import ModelClient

    tool = _span(spans, "tool.search_opportunities") or {}
    evidence = tool.get("output.value", "[]")
    schema = {"type": "object", "additionalProperties": False, "required": ["score", "why"],
              "properties": {"score": {"type": "number", "enum": [0, 0.5, 1]}, "why": {"type": "string"}}}
    judge = ModelClient(get_settings().openrouter_api_key, model, 30)
    scores, notes = [], []
    for rec in response.recommendations:
        answer = judge.complete([
            {"role": "system", "content": JUDGE_RUBRIC},
            {"role": "user", "content": json.dumps({"request": case["query"], "form": case.get("constraints"),
                                                    "recommendation": rec.model_dump(mode="json"),
                                                    "evidence": evidence}, ensure_ascii=False)},
        ], schema)
        scores.append(float(answer["score"]))
        notes.append(f"{rec.opportunity_id}: {answer['score']} ({answer['why'][:80]})")
    return Grade("answer.reason_judge", sum(scores) / len(scores), "; ".join(notes))


GRADERS = [
    grade_status,
    grade_sources,
    grade_reading,
    grade_availability_rule,
    grade_constraint_rule,
    grade_retrieval_recall,
    grade_retrieval_precision,
    grade_choice,
    grade_uncertainty_flagged,
    grade_no_match_reason,
    grade_needs_info,
    grade_llm_span,
    judge_reason,
]
