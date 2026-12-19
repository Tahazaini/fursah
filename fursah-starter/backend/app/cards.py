"""The cards a search answers with: built from what the checks left, put in order, and verified against their sources."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .availability import RIYADH, availability
from .eligibility import Assessment, CandidateItem, evaluate
from .grouping import Opportunity
from .infrastructure.observability import start_span
from .interpretation import FILTER_LABELS, EffectiveFilters, Interpretation, terms
from .schemas import (
    DiscoveryResponse,
    DiscoveryStatus,
    EligibilityRequirements,
    EligibilityStatus,
    OpportunityDetailsResponse,
    Recommendation,
)
from .text import amount, display_city, normalize_text

_VALUE_LABELS = {
    "online": "عن بعد",
    "in_person": "حضوري",
    "hybrid": "هجين",
    "workshop": "ورشة",
    "course": "دورة",
    "internship": "تدريب مهني",
    "competition": "مسابقة",
    "volunteering": "تطوع",
    "event": "فعالية",
}


def _filter_value(value: Any) -> str:
    if value is True:
        return "نعم"
    if isinstance(value, list):
        return ", ".join(str(_VALUE_LABELS.get(item, item)) for item in value)
    if isinstance(value, (int, float)):
        return amount(value)
    return str(value)


def describe_filters(f: EffectiveFilters) -> list[str]:
    """Format the filters in effect as human-readable Arabic descriptions."""
    lines = []
    for name, value in f.in_effect().items():
        lines.append(FILTER_LABELS[name] + ": " + _filter_value(value))
        if name == "delivery_modes" and value == ["online"]:
            lines.append("المشاركة الكاملة عن بعد: نعم")
    return lines


@dataclass(frozen=True)
class Shortlist:
    """Eligible numbered catalog entries handed to tools during the reading turn, before any card is built."""

    entries: dict[int, tuple[Opportunity, ...]]
    labels: dict[int, str] = field(default_factory=dict)


def collect_candidate_pools(request, interpretation, groups, instant, rejections: Counter | None = None):
    """Judge every opportunity: (eligible, blocked), blocked being those that wait on profile data."""
    eligible: list[CandidateItem] = []
    blocked: list[CandidateItem] = []
    for group in groups:
        result = evaluate(group, request, interpretation, instant, rejections)
        if result is not None:
            (blocked if result.missing else eligible).append(CandidateItem(group=group, assessment=result))
    return eligible, blocked


def build_recommendation(group, result: Assessment) -> Recommendation:
    f = group.fields
    deadline = f.get("deadline_instant") or f.get("deadline_date")
    reason_text = " ".join(result.reasons + group.resolution_notes) or "تطابق الفرصة القيود التي يمكن التحقق منها."
    return Recommendation(
        opportunity_id=group.opportunity_id,
        evidence_version=group.evidence_version,
        title=f["title"],
        opportunity_type=f.get("opportunity_type"),
        location=display_city(f.get("city")),
        delivery_mode=f.get("delivery_mode"),
        deadline=deadline.isoformat() if deadline else None,
        application_status=result.application_status,
        eligibility_status=EligibilityStatus.UNCERTAIN if result.caveats else EligibilityStatus.CONFIRMED,
        reason=reason_text,
        caveats=result.caveats,
        source_ids=group.source_ids,
        next_action="راجع التفاصيل وشروط الجهة قبل التقديم.",
    )


def _title_match(item: CandidateItem, interpretation, query: str) -> int:
    """0 when the request is this opportunity's whole title, 1 when the subject is, 2 otherwise."""
    title = str(item.group.fields.get("title") or "")
    if not title:
        return 2
    if normalize_text(title) == normalize_text(query):
        return 0
    words = terms(title)
    return (
        1
        if words and (words == interpretation.terms or any(words == set(part) for part in interpretation.alternatives))
        else 2
    )


def finalize_recommendations(
    items: Sequence[CandidateItem],
    interpretation,
    query: str,
    *,
    max_cards: int = 3,
) -> list[Recommendation]:
    """The best `max_cards` items: a title that is the whole request first, then no caveats, then open registration."""
    ordered = [
        item
        for _, item in sorted(
            enumerate(items),
            key=lambda pair: (
                _title_match(pair[1], interpretation, query),
                bool(pair[1].assessment.caveats),
                pair[1].assessment.application_status != "open",
                -pair[1].assessment.score,
                pair[0],
            ),
        )
    ]
    shortlist = ordered[:max_cards]
    return [build_recommendation(item.group, item.assessment) for item in shortlist]


def ok(common: dict[str, Any], recommendations: list[Recommendation]) -> DiscoveryResponse:
    """Recommend these cards."""
    return DiscoveryResponse(
        **common,
        status=DiscoveryStatus.OK,
        message="هذه الفرص الأقرب إلى طلبك وفق البيانات المتاحة.",
        recommendations=recommendations,
    )


def needs_info(common: dict[str, Any], blocked_items: list[CandidateItem]) -> DiscoveryResponse:
    """Ask for the profile data these cards need before their eligibility can be checked."""
    missing = sorted({field for item in blocked_items for field in item.assessment.missing})
    return DiscoveryResponse(
        **common,
        status=DiscoveryStatus.NEEDS_INFO,
        message="أكمل المعلومات اللازمة للتحقق من الأهلية.",
        missing_fields=missing,
        missing_explanations=["هذه المعلومات مطلوبة في شروط الفرص المطابقة."],
    )


def no_match(common: dict[str, Any]) -> DiscoveryResponse:
    """Nothing can be recommended under the constraints."""
    return DiscoveryResponse(
        **common,
        status=DiscoveryStatus.NO_MATCH,
        message="لا توجد فرصة يمكن التوصية بها وفق القيود والمصادر المتاحة في وقت البحث.",
    )


def question(common: dict[str, Any], criteria: Interpretation) -> DiscoveryResponse:
    """What to ask instead of searching: the one clarifying question, or which of the disagreeing constraints to use."""
    if criteria.clarification:
        return DiscoveryResponse(
            **common, status=DiscoveryStatus.NEEDS_INFO, message=criteria.clarification, missing_fields=["query"]
        )
    explanations = [item.explanation for item in criteria.conflicts]
    return DiscoveryResponse(
        **common,
        status=DiscoveryStatus.NEEDS_INFO,
        message="توجد قيود متعارضة في طلبك والقيود المحفوظة. " + " ".join(explanations),
        missing_fields=[item.field for item in criteria.conflicts],
        missing_explanations=[*explanations, "حدد القيود التي تريد استخدامها لهذا الطلب."],
        constraint_conflict=True,
    )


def quote_in_sources(quote: str, group: Opportunity) -> bool:
    """Whether a non-empty verbatim quote is written in the opportunity's title or in one of its announcements."""
    stripped = (quote or "").strip()
    if len(stripped) < 3 or len(normalize_text(stripped)) < 3:
        return False
    return any(
        stripped in text for text in (str(group.fields.get("title") or ""), *(a.content for a in group.announcements))
    )


def check_evidence(
    picks: Sequence[tuple[Recommendation, str]], groups: Mapping[str, Opportunity], limit: int | None = None
) -> list[Recommendation]:
    """Keep the first `limit` cards whose quote is written in their own sources. Every answer that recommends goes through here.

    The `validate_evidence` span records the sources of the cards that were kept.
    """
    with start_span("validate_evidence") as span:
        cards = [card for card, quote in picks if quote_in_sources(quote, groups[card.opportunity_id])][:limit]
        span.set_attribute("source_ids", [source_id for card in cards for source_id in card.source_ids])
        span.set_attribute("evidence_versions", [card.evidence_version for card in cards if card.evidence_version])
        return cards


def detail_warnings(group, instant):
    warnings = list(group.warnings) + group.resolution_notes
    end = group.fields.get("end_date")
    if end and end < instant.astimezone(RIYADH).date() and group.fields.get("registration_status") == "open":
        warnings.append("انتهى النشاط رغم أن الإعلان يذكر التسجيل المفتوح؛ لا يعد فرصة قادمة.")
    if availability(group, instant)[1] == "deadline_passed":
        warnings.append("انتهت مهلة التقديم وفق الموعد المنشور.")
    return warnings


def details(group, instant):
    f = group.fields
    deadline = f.get("deadline_instant") or f.get("deadline_date")
    start, end = f.get("start_date"), f.get("end_date")
    hours = f.get("hours_per_session")
    sessions = f.get("session_count")
    return OpportunityDetailsResponse(
        opportunity_id=group.opportunity_id,
        canonical_id=group.opportunity_id,
        evidence_version=group.evidence_version,
        title=f["title"],
        opportunity_type=f.get("opportunity_type"),
        description="\n\n".join(f"{a.source_id} · {a.source_name}\n{a.content}" for a in group.announcements),
        location=display_city(f.get("city")),
        delivery_mode=f.get("delivery_mode"),
        start_date=start.isoformat() if start else None,
        end_date=end.isoformat() if end else None,
        remote_participation_allowed=f.get("remote_participation_allowed"),
        physical_attendance_required=f.get("physical_attendance_required"),
        duration=f.get("duration_days"),
        session_count=sessions,
        hours_per_session=hours,
        total_hours=sessions * hours if sessions and hours else None,
        application_url=f.get("application_url"),
        deadline=deadline.isoformat() if deadline else None,
        application_status=availability(group, instant)[0],
        topics=[],
        eligibility_requirements=EligibilityRequirements(
            mandatory=f.get("mandatory_requirements"),
            preferred=f.get("preferred_requirements"),
        ),
        required_skills=f.get("required_skills"),
        cost=f.get("fee_sar"),
        source_ids=group.source_ids,
        last_verified_at=None,
        data_warnings=detail_warnings(group, instant),
    )
