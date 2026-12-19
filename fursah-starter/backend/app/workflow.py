"""The design layer: turn a request into a reply, your way.

Call the blocks in any order, directly in code or through one or several
agents that use the tools. Write your choice in backend/DESIGN.md.

Spec
----
async discover(request, deps) -> DiscoveryResponse
    request: DiscoveryRequest (schemas.py): query, profile, constraints,
             request_id, constraint_resolution.
    deps:    AppDependencies: settings, repository, tracer, now (the fixed
             today), extras (yours).
    Reply with exactly one status (schemas.DiscoveryResponse enforces it):
    - ok:         1 to 3 recommendations, each validated (validation.py).
    - no_match:   nothing fits; say why in `message`.
    - needs_info: the query and the form conflict, or a required profile field
                  is missing; list them in `missing_fields`, set
                  constraint_conflict when it is a conflict.
    - error:      raise an error from infrastructure/errors.py instead; the
                  server builds the reply.
    Echo request.request_id. Finish within settings.workflow_timeout_seconds
    (raise WorkflowTimeoutError otherwise). Use deps.now for "today".

application_is_ready(deps) -> bool
    True when your design can answer: for example, the model key is set and
    the repository is ready. The server's /ready check calls it.

Check: the 24 cases in evals/ (python -m evals.run_eval) and
checks/test_workflow_contract.py.

Design (see backend/DESIGN.md)
------------------------------
No agent: a fixed pipeline in code. The model is used once, to read the Arabic
request; every decision after that is a rule that can be tested.

  1. read_request         (model)  query + form -> SearchFilters
  2. conflict?            (code)   query and form disagree -> needs_info
  3. find_candidates      (code)   availability -> constraints -> ranking
  4. choose               (code)   drop what cannot meet the user's own limits; best
                                   topic matches, open before unknown
  5. build                (code)   recommendation text, caveats, sources
  6. validate             (code)   validate_recommendations, always
  7. reply                         ok | no_match (with the reasons) | needs_info
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from contextlib import contextmanager

from .clock import riyadh_date
from .infrastructure.dependencies import AppDependencies
from .infrastructure.errors import EvidenceValidationError, ModelExecutionError, WorkflowTimeoutError
from .infrastructure.observability import start_span
from .llm.client import ModelClient
from .repository import describe_value
from .models import UNPARSED_DATE, Availability, Candidate, SearchFilters
from .rules.availability import availability
from .rules.constraints import check_constraints
from .schemas import (
    DiscoveryRequest,
    DiscoveryResponse,
    DiscoveryStatus,
    EligibilityStatus,
    Recommendation,
)
from .search.retrieval import search, words
from .tools import candidate_summary, find_candidates, known_words
from .understanding.request_reading import read_request
from .validation import validate_recommendations

MAX_RECOMMENDATIONS = 3
CANDIDATE_POOL = 10
NEAR_BEST = 0.8  # keep candidates whose topic score is at least 80% of the best one

FIELD_QUESTIONS = {
    "cities": "المدينة",
    "opportunity_types": "نوع الفرصة",
    "delivery_modes": "طريقة الحضور",
    "max_budget_sar": "الميزانية",
    "max_duration_days": "المدة",
    "available_from": "تاريخ البداية",
    "available_to": "تاريخ النهاية",
}
UNKNOWN_WORDS = {
    "fee_sar": "لم يذكر الإعلان الرسوم، فلا نعرف هل تناسب ميزانيتك",
    "city": "لم يذكر الإعلان المدينة",
    "start_date": "لم يذكر الإعلان تاريخ البداية",
    "end_date": "لم يذكر الإعلان تاريخ النهاية",
    "duration_days": "لم يذكر الإعلان مدة النشاط",
    "delivery_mode": "لم يذكر الإعلان طريقة الحضور",
    "opportunity_type": "لم يذكر الإعلان نوع الفرصة",
    "required_skills": "لم يذكر الإعلان شروط الأهلية أو المهارات المطلوبة، فأهليتك غير مؤكدة؛ تأكد من الجهة المنظمة",
}
STATE_WORDS = {
    "closed": "التسجيل مغلق", "cancelled": "أُلغيت", "full": "اكتملت المقاعد",
    "deadline_passed": "انتهى موعد التقديم", "started": "بدأت بالفعل", "ended": "انتهت",
    "not_open_yet": "لم يُفتح التسجيل بعد", "paused": "التسجيل متوقف مؤقتاً",
}
TYPE_SENTENCE = {"course": "دورة", "workshop": "ورشة", "internship": "فرصة تدريب عملي",
                 "volunteering": "فرصة تطوع", "event": "فعالية", "competition": "مسابقة"}
UNKNOWN_FIELD_NAMES = {
    "fee_sar": "الرسوم", "city": "المدينة", "start_date": "تاريخ البداية", "end_date": "تاريخ النهاية",
    "duration_days": "المدة", "delivery_mode": "طريقة الحضور", "opportunity_type": "النوع",
}
MODE_WORDS = {"in_person": "حضورياً", "online": "عن بُعد", "hybrid": "بشكل مدمج"}


# --- entry points -------------------------------------------------------------------

async def discover(request: DiscoveryRequest, deps: AppDependencies) -> DiscoveryResponse:
    limit = deps.settings.workflow_timeout_seconds
    try:
        return await asyncio.wait_for(asyncio.to_thread(_discover, request, deps), timeout=limit)
    except asyncio.TimeoutError as exc:
        raise WorkflowTimeoutError(f"the search ran longer than {limit}s") from exc


def application_is_ready(deps: AppDependencies) -> bool:
    try:
        settings = deps.settings
        return bool(settings.openrouter_api_key.strip() and settings.model.strip() and deps.repository.is_ready())
    except Exception:
        return False


def model_client(deps: AppDependencies) -> ModelClient:
    """One client per server, kept in deps.extras."""
    settings = deps.settings
    if not settings.openrouter_api_key.strip() or not settings.model.strip():
        raise ModelExecutionError("the model is not configured: set OPENROUTER_API_KEY and FURSAH_MODEL in backend/.env")
    client = deps.extras.get("model_client")
    if client is None:
        client = ModelClient(settings.openrouter_api_key, settings.model, settings.model_timeout_seconds)
        deps.extras["model_client"] = client
    return client


# --- the pipeline -------------------------------------------------------------------

def _discover(request: DiscoveryRequest, deps: AppDependencies) -> DiscoveryResponse:
    step = _Steps(request.request_id, deps)

    with step("understanding.read_request", "understanding") as span:
        filters = read_request(request.query, request.profile, request.constraints, model_client(deps),
                               request.constraint_resolution, today=riyadh_date(deps.now))
        span.set("input.value", request.query)
        span.set("output.value", json.dumps(filters.readable, ensure_ascii=False))
        for key, value in filter_attributes(filters).items():
            span.set(key, value)
        span.outcome = "conflict" if filters.conflicts else "read"

    if filters.conflicts:
        return _needs_info_conflict(request, filters)
    if not words(filters.topic):
        return DiscoveryResponse(
            request_id=request.request_id, status=DiscoveryStatus.NEEDS_INFO,
            message="ما الموضوع الذي تبحث عنه؟ اكتب المجال أو المهارة، مثل «تحليل البيانات» أو «التصميم».",
            missing_fields=["query"], interpreted_filters=filters.readable,
            missing_explanations=["لم يذكر الطلب موضوعاً يمكن البحث عنه."],
        )

    arguments = {"topic": filters.topic, "filters": filters.readable, "top_k": CANDIDATE_POOL}
    with step("tool.search_opportunities", "tools", kind="TOOL") as span:
        span.set("tool.name", "search_opportunities")
        span.set("input.value", json.dumps(arguments, ensure_ascii=False))
        candidates = find_candidates(deps.repository, filters, request.profile, deps.now, CANDIDATE_POOL)
        span.set("output.value", json.dumps([candidate_summary(c) for c in candidates], ensure_ascii=False, default=str))
        span.evidence = [sid for c in candidates for sid in c.source_ids]
        span.outcome = f"{len(candidates)} candidates"

    with step("workflow.choose", "workflow") as span:
        blocked = [c for c in candidates if blocks_recommendation(c)]
        chosen = choose(candidates, deps)
        span.set("blocked_source_ids", [sid for c in blocked for sid in c.source_ids])
        span.set("blocked_reasons", [",".join(c.constraints.unknowns) for c in blocked])
        span.set("chosen_ids", [c.opportunity.opportunity_id for c in chosen])
        span.evidence = [sid for c in chosen for sid in c.source_ids]
        span.outcome = f"{len(chosen)} chosen"

    if not chosen:
        with step("workflow.explain_no_match", "workflow") as span:
            message = explain_no_match(filters, request, deps)
            span.set("output.value", message)
            span.outcome = "no_match"
        return DiscoveryResponse(
            request_id=request.request_id, status=DiscoveryStatus.NO_MATCH, message=message,
            interpreted_filters=filters.readable,
        )

    with step("validation.validate_recommendations", "validation") as span:
        recommendations = [build_recommendation(c, filters, deps) for c in chosen]
        span.set("recommendation_ids", [r.opportunity_id for r in recommendations])
        span.set("eligibility", [r.eligibility_status.value for r in recommendations])
        span.set("caveat_counts", [len(r.caveats) for r in recommendations])
        try:
            validate_recommendations(recommendations, candidates)
        except EvidenceValidationError as exc:
            span.set("rejection", str(exc)[:1000])
            span.outcome = "rejected"
            raise
        span.evidence = [sid for r in recommendations for sid in r.source_ids]
        span.outcome = "valid"

    count = len(recommendations)
    message = f"وجدت {count} {'فرصة مناسبة' if count == 1 else 'فرص مناسبة'} لطلبك."
    if any(r.eligibility_status == EligibilityStatus.UNCERTAIN for r in recommendations):
        message += " راجع الملاحظات تحت كل فرصة قبل التقديم."
    return DiscoveryResponse(
        request_id=request.request_id, status=DiscoveryStatus.OK, message=message,
        recommendations=recommendations, interpreted_filters=filters.readable,
    )


SOFT_UNKNOWNS = {"required_skills"}
"""Unknowns that do not block a recommendation (they become a caveat). Every other unknown is a limit
the user set explicitly (budget, city, dates, duration, type, mode) that the data cannot confirm: an
unknown fee does not match a fee limit, so such a candidate is not recommended."""


def blocks_recommendation(candidate: Candidate) -> bool:
    return bool(set(candidate.constraints.unknowns) - SOFT_UNKNOWNS)


def filter_attributes(filters: SearchFilters) -> dict:
    """What the model read, as span attributes the graders compare with the case."""
    return {
        "filters.topic": filters.topic,
        "filters.cities": list(filters.cities),
        "filters.types": list(filters.opportunity_types),
        "filters.excluded_types": list(filters.excluded_types),
        "filters.modes": list(filters.delivery_modes),
        "filters.budget": -1.0 if filters.max_budget_sar is None else float(filters.max_budget_sar),
        "filters.duration": -1 if filters.max_duration_days is None else filters.max_duration_days,
        "filters.from": filters.available_from.isoformat() if filters.available_from else "",
        "filters.to": filters.available_to.isoformat() if filters.available_to else "",
        "filters.conflicts": list(filters.conflicts),
    }


def choose(candidates: list[Candidate], deps: AppDependencies | None = None) -> list[Candidate]:
    """The best topic matches; among close matches, open before unknown and fits before unknown."""
    candidates = [c for c in candidates if not blocks_recommendation(c)]
    if not candidates:
        return []
    best = max(c.score for c in candidates)
    close = [c for c in candidates if c.score >= NEAR_BEST * best]
    today = riyadh_date(deps.now) if deps is not None else None
    close.sort(key=lambda c: (
        not effectively_open(c, today),
        c.opportunity.value("deadline_date") is None,
        deps is not None and deadline_is_today_without_time(c, deps),
        c.constraints.verdict != "fits",
        -c.score,
        c.opportunity.opportunity_id,
    ))
    return close[:MAX_RECOMMENDATIONS]


# --- one recommendation -------------------------------------------------------------

def build_recommendation(candidate: Candidate, filters: SearchFilters, deps: AppDependencies) -> Recommendation:
    o = candidate.opportunity
    deadline_value = o.value("deadline_instant") or o.value("deadline_date")
    caveats = caveats_for(candidate, deps)
    confirmed = (
        candidate.availability.state == "open"
        and candidate.constraints.verdict == "fits"
        and not caveats
    )
    return Recommendation(
        evidence_version=getattr(deps.repository, "fingerprint", "")[:12] or None,
        opportunity_id=o.opportunity_id,
        title=o.value("title"),
        opportunity_type=o.value("opportunity_type"),
        location=o.value("city"),
        delivery_mode=o.value("delivery_mode"),
        deadline=deadline_value.isoformat() if deadline_value else None,
        application_status=candidate.availability.state,
        eligibility_status=EligibilityStatus.CONFIRMED if confirmed else EligibilityStatus.UNCERTAIN,
        reason=reason_for(candidate, filters),
        caveats=caveats,
        source_ids=list(o.source_ids),
        relevance_score=max(0.0, min(100.0, round(candidate.score, 1))),
        next_action=next_action(candidate),
    )


def reason_for(candidate: Candidate, filters: SearchFilters) -> str:
    o = candidate.opportunity
    parts = [f"تتناول موضوع «{o.value('title')}» الذي طلبته"]
    kind = o.value("opportunity_type")
    if kind:
        parts.append(f"وهي {TYPE_SENTENCE.get(kind, kind)}")
    mode, city = o.value("delivery_mode"), o.value("city")
    if mode == "online":
        parts.append("ويمكن حضورها عن بُعد")
    elif city:
        parts.append(f"وتُقام {MODE_WORDS.get(mode, '')} في {city}".replace("  ", " "))
    fee = o.value("fee_sar")
    if fee == 0:
        parts.append("والمشاركة مجانية")
    elif fee is not None and filters.max_budget_sar is not None:
        parts.append(f"ورسومها {fee:g} ريال ضمن ميزانيتك")
    elif fee is not None:
        parts.append(f"ورسومها {fee:g} ريال")
    if candidate.availability.state == "open":
        parts.append("والتسجيل مفتوح")
    return "، ".join(parts) + "."


def caveats_for(candidate: Candidate, deps: AppDependencies) -> list[str]:
    """Everything the user should know before deciding, in plain Arabic."""
    o = candidate.opportunity
    caveats: list[str] = []
    if candidate.availability.state == "unknown":
        caveats.append(unknown_availability_words(candidate, riyadh_date(deps.now)))
    if candidate.availability.state == "open" and o.value("deadline_date") is None:
        published = max(a.published_at for a in o.announcements).date().isoformat()
        caveats.append(f"لم يذكر الإعلان آخر موعد للتقديم، وكان التسجيل مفتوحاً وقت النشر ({published})؛ تأكد أنه ما زال مفتوحاً.")
    if deadline_is_today_without_time(candidate, deps):
        caveats.append("آخر يوم للتقديم هو اليوم ولم يُذكر وقت الإغلاق؛ قدّم في أقرب وقت أو تأكد من الجهة المنظمة.")
    for field in sorted(o.conflicts):
        values = " أو ".join(describe_value(field, v) for v in o.conflict_values.get(field, []))
        caveats.append(f"تختلف الإعلانات في {_field_words(field)}: {values}؛ تأكد من الجهة المنظمة.")
    requirements = o.value("mandatory_requirements") or []
    for name in candidate.constraints.unknowns:
        if name in o.conflicts or (name == "required_skills" and requirements):
            continue
        caveats.append(UNKNOWN_WORDS.get(name, f"لم يذكر الإعلان {name}") + ".")
    if "skills" in candidate.constraints.missing_profile_fields:
        skills = "، ".join(o.value("required_skills") or [])
        caveats.append(f"تتطلب مهارة {skills}؛ أضف مهاراتك في ملفك لنتأكد من أهليتك.")
    for requirement in requirements:
        caveats.append(f"شرط للمشاركة: {requirement.rstrip('.')}.")
    return list(dict.fromkeys(caveats))


def opened_since(candidate: Candidate, today) -> bool:
    """Said "registration opens on X", X has come, and nothing later says otherwise."""
    o = candidate.opportunity
    opens = o.value("registration_opens_date")
    return bool(
        candidate.availability.state == "unknown"
        and o.value("registration_status") in {"not_open_yet", "paused"}
        and opens is not None and today is not None and opens <= today
    )


def effectively_open(candidate: Candidate, today) -> bool:
    return candidate.availability.state == "open" or opened_since(candidate, today)


def unknown_availability_words(candidate: Candidate, today=None) -> str:
    o = candidate.opportunity
    if opened_since(candidate, today):
        opens = o.value("registration_opens_date").isoformat()
        return f"أعلن المنظم أن التسجيل يفتح يوم {opens} ولم يصدر تحديث بعده؛ تأكد أنه فُتح فعلاً."
    if "registration_status" in o.conflicts:
        return "حالة التسجيل غير مؤكدة: الإعلانات تختلف فيها؛ تأكد من الجهة المنظمة."
    if UNPARSED_DATE in o.warnings:
        return "حالة التسجيل غير مؤكدة: في الإعلان تاريخ لم نتمكن من قراءته؛ راجع الإعلان الأصلي."
    return "حالة التسجيل غير مؤكدة: لم يذكر الإعلان هل التسجيل مفتوح؛ تأكد من الجهة المنظمة قبل التقديم."


def deadline_is_today_without_time(candidate: Candidate, deps: AppDependencies) -> bool:
    o = candidate.opportunity
    deadline = o.value("deadline_date")
    return bool(deadline and not o.value("deadline_instant") and deadline == riyadh_date(deps.now))


def _field_words(field: str) -> str:
    return {"fee_sar": "الرسوم", "deadline_date": "آخر يوم للتقديم", "start_date": "تاريخ البداية",
            "session_count": "عدد اللقاءات", "city": "المدينة"}.get(field, "بعض التفاصيل")


def next_action(candidate: Candidate) -> str:
    o = candidate.opportunity
    deadline = o.value("deadline_instant") or o.value("deadline_date")
    url = o.value("application_url")
    if candidate.availability.state != "open":
        return "تأكد من حالة التسجيل لدى الجهة المنظمة" + (f" عبر {url}" if url else "") + "."
    action = "قدّم"
    if deadline:
        action += f" قبل نهاية {deadline.isoformat()[:10]}"
    if url:
        action += f" عبر {url}"
    return action + "."


# --- the other replies ----------------------------------------------------------------

def _needs_info_conflict(request: DiscoveryRequest, filters: SearchFilters) -> DiscoveryResponse:
    names = [FIELD_QUESTIONS.get(f, f) for f in filters.conflicts]
    return DiscoveryResponse(
        request_id=request.request_id,
        status=DiscoveryStatus.NEEDS_INFO,
        message=f"طلبك المكتوب يختلف عن اختياراتك في النموذج في: {'، '.join(names)}. أيهما نعتمد؟",
        missing_fields=list(filters.conflicts),
        constraint_conflict=True,
        interpreted_filters=filters.readable,
        missing_explanations=[f"{name}: ما كتبته في الطلب لا يطابق ما اخترته في النموذج." for name in names],
    )


def explain_no_match(filters: SearchFilters, request: DiscoveryRequest, deps: AppDependencies) -> str:
    """Say honestly why nothing fits: what the topic found, and what ruled each one out."""
    everything = [
        Candidate(o, Availability("unknown", ""), check_constraints(o, SearchFilters(), request.profile))
        for o in deps.repository.all()
    ]
    on_topic = search(filters.topic, everything, top_k=len(everything), known_words=known_words(deps.repository))
    if not on_topic:
        return f"لم أجد فرصاً عن «{filters.topic}» في الإعلانات المتاحة."
    reasons: Counter[str] = Counter()
    for candidate in on_topic:
        state = availability(candidate.opportunity, deps.now)
        if state.state not in {"open", "unknown"}:
            reasons[STATE_WORDS.get(state.state, state.state)] += 1
            continue
        verdict = check_constraints(candidate.opportunity, filters, request.profile)
        if verdict.verdict == "fails":
            reasons["لا تطابق شروطك (المدينة أو النوع أو الرسوم أو المواعيد)"] += 1
        elif set(verdict.unknowns) - SOFT_UNKNOWNS:
            missing = sorted(set(verdict.unknowns) - SOFT_UNKNOWNS)
            reasons["لا يذكر إعلانها " + "، ".join(UNKNOWN_FIELD_NAMES.get(m, m) for m in missing)] += 1
    found = len(on_topic)
    details = "، ".join(f"{count} {why}" for why, count in reasons.most_common())
    message = f"وجدت {found} {'فرصة' if found == 1 else 'فرص'} عن «{filters.topic}»، لكن لا يناسبك أي منها الآن"
    return message + (f": {details}." if details else ".")


# --- tracing ----------------------------------------------------------------------------

class _Steps:
    """One trace line (and one Phoenix span) per step of the pipeline."""

    def __init__(self, request_id: str, deps: AppDependencies) -> None:
        self.request_id = request_id
        self.deps = deps

    @contextmanager
    def __call__(self, name: str, component: str, kind: str = "CHAIN"):
        record = _StepRecord()
        started = time.perf_counter()
        with start_span(name, component=component, **{"openinference.span.kind": kind}) as span:
            record.span = span
            try:
                yield record
            except Exception as exc:
                record.outcome = f"failed: {type(exc).__name__}"
                raise
            finally:
                elapsed = (time.perf_counter() - started) * 1000
                span.set_attribute("outcome", record.outcome)
                if record.evidence:
                    span.set_attribute("evidence_ids", record.evidence[:50])
                self.deps.tracer.emit(request_id=self.request_id, step=name, component=component,
                                      outcome=record.outcome, elapsed_ms=elapsed, evidence_ids=record.evidence[:50])


class _StepRecord:
    def __init__(self) -> None:
        self.outcome = "done"
        self.evidence: list[str] = []
        self.span = None

    def set(self, key: str, value) -> None:
        if self.span is None or value is None:
            return
        if isinstance(value, (list, tuple)):
            value = [v if isinstance(v, (str, bool, int, float)) else str(v) for v in value]
        elif not isinstance(value, (str, bool, int, float)):
            value = str(value)
        self.span.set_attribute(key, value)
