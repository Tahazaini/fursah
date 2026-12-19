"""Block: does an opportunity fit what the user asked for and who they are?

Spec
----
check_constraints(opp, filters, profile) -> ConstraintResult

Input:  an Opportunity, the SearchFilters from understanding, and the
        UserProfile from the request (schemas.py).
Output: verdict "fits", "fails" or "unknown", with `reasons` (why it fails),
        `unknowns` (which fields the data does not state) and
        `missing_profile_fields` (what the user would need to tell us).

Rules of meaning (the check tests each one):
- City: fits when the city is one the user asked for, or the opportunity can be
  joined remotely (online, or remote participation allowed and attendance not
  required). No city stated and not remote -> unknown.
- Type and delivery mode: must be one asked for, when any were asked for.
  A type in `excluded_types` fails.
- Dates: the opportunity must fall inside available_from..available_to when
  either is given. A missing start or end date -> unknown, not fits.
- Budget: an unknown fee is not free. fee_sar missing -> unknown; fee_sar over
  max_budget_sar -> fails; 0 fits any budget.
- Duration: over max_duration_days fails; missing -> unknown.
- Skills: required_skills `[]` means none are needed -> fits. `None` means the
  announcement does not say -> unknown. A required skill the profile lacks
  fails; profile.skills None means the user has not said -> put "skills" in
  missing_profile_fields.
- Eligibility (who may apply) is not registration status. Registration is the
  availability block's job; do not check it here.
- A field in `opp.conflicts` that a filter depends on -> unknown.
- Overall: any fail -> "fails"; else any unknown -> "unknown"; else "fits".

Check: checks/test_constraints.py.

Design
------
One small function per rule. Each adds to the same _Verdict: a reason when the
rule fails, a field name when the data does not say. No rule guesses: a missing
or conflicting fact is reported as unknown, never treated as a match. Reasons
are short Arabic sentences, because they reach the user as caveats.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..data.arabic import normalize
from ..data.extraction import canonical_city
from ..models import ConstraintResult, Opportunity, SearchFilters
from ..schemas import UserProfile

TYPE_WORDS = {
    "course": "دورة", "workshop": "ورشة", "internship": "تدريب عملي",
    "volunteering": "تطوع", "event": "فعالية", "competition": "مسابقة",
}
MODE_WORDS = {"in_person": "حضوري", "online": "عن بُعد", "hybrid": "مدمج"}


@dataclass
class _Verdict:
    reasons: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    missing_profile_fields: list[str] = field(default_factory=list)

    def fail(self, reason: str) -> None:
        self.reasons.append(reason)

    def unknown(self, name: str) -> None:
        if name not in self.unknowns:
            self.unknowns.append(name)

    def result(self) -> ConstraintResult:
        if self.reasons:
            verdict = "fails"
        elif self.unknowns or self.missing_profile_fields:
            verdict = "unknown"
        else:
            verdict = "fits"
        return ConstraintResult(verdict, self.reasons, self.unknowns, self.missing_profile_fields)


def check_constraints(opp: Opportunity, filters: SearchFilters, profile: UserProfile) -> ConstraintResult:
    v = _Verdict()
    _city(opp, filters, v)
    _type(opp, filters, v)
    _delivery_mode(opp, filters, v)
    _dates(opp, filters, v)
    _budget(opp, filters, v)
    _duration(opp, filters, v)
    _skills(opp, profile, v)
    return v.result()


def _known(opp: Opportunity, name: str, v: _Verdict):
    """The settled value, or None after recording why it is not known (missing or in conflict)."""
    if name in opp.conflicts:
        v.unknown(name)
        return None
    value = opp.value(name)
    if value is None:
        v.unknown(name)
    return value


def can_join_remotely(opp: Opportunity) -> bool:
    if opp.value("delivery_mode") == "online" and "delivery_mode" not in opp.conflicts:
        return True
    return opp.value("remote_participation_allowed") is True and opp.value("physical_attendance_required") is False


def same_city(a: str, b: str) -> bool:
    return normalize(canonical_city(a)) == normalize(canonical_city(b))


def _city(opp: Opportunity, filters: SearchFilters, v: _Verdict) -> None:
    if not filters.cities or can_join_remotely(opp):
        return
    city = _known(opp, "city", v)
    if city is None:
        return
    if not any(same_city(city, wanted) for wanted in filters.cities):
        v.fail(f"تُقام في {city} حضورياً، وليست ضمن المدن المطلوبة ({'، '.join(filters.cities)})")


def _type(opp: Opportunity, filters: SearchFilters, v: _Verdict) -> None:
    if not filters.opportunity_types and not filters.excluded_types:
        return
    kind = _known(opp, "opportunity_type", v)
    if kind is None:
        return
    if kind in filters.excluded_types:
        v.fail(f"نوعها {TYPE_WORDS.get(kind, kind)}، وهو نوع طلبت استبعاده")
    elif filters.opportunity_types and kind not in filters.opportunity_types:
        wanted = "، ".join(TYPE_WORDS.get(t, t) for t in filters.opportunity_types)
        v.fail(f"نوعها {TYPE_WORDS.get(kind, kind)}، والمطلوب: {wanted}")


def _delivery_mode(opp: Opportunity, filters: SearchFilters, v: _Verdict) -> None:
    if not filters.delivery_modes:
        return
    mode = _known(opp, "delivery_mode", v)
    if mode is not None and mode not in filters.delivery_modes:
        wanted = "، ".join(MODE_WORDS.get(m, m) for m in filters.delivery_modes)
        v.fail(f"طريقة حضورها {MODE_WORDS.get(mode, mode)}، والمطلوب: {wanted}")


def _dates(opp: Opportunity, filters: SearchFilters, v: _Verdict) -> None:
    if filters.available_from:
        start = _known(opp, "start_date", v)
        if start is not None and start < filters.available_from:
            v.fail(f"تبدأ في {start.isoformat()}، قبل الفترة المتاحة لك ({filters.available_from.isoformat()})")
    if filters.available_to:
        end = _known(opp, "end_date", v)
        if end is not None and end > filters.available_to:
            v.fail(f"تنتهي في {end.isoformat()}، بعد الفترة المتاحة لك ({filters.available_to.isoformat()})")


def _budget(opp: Opportunity, filters: SearchFilters, v: _Verdict) -> None:
    if filters.max_budget_sar is None:
        return
    fee = _known(opp, "fee_sar", v)
    if fee is not None and fee > filters.max_budget_sar:
        v.fail(f"رسومها {fee:g} ريال، أعلى من ميزانيتك ({filters.max_budget_sar:g} ريال)")


def _duration(opp: Opportunity, filters: SearchFilters, v: _Verdict) -> None:
    if filters.max_duration_days is None:
        return
    days = _known(opp, "duration_days", v)
    if days is not None and days > filters.max_duration_days:
        v.fail(f"مدتها {days} يوماً، أطول من الحد المطلوب ({filters.max_duration_days} أيام)")


def _skills(opp: Opportunity, profile: UserProfile, v: _Verdict) -> None:
    required = _known(opp, "required_skills", v)
    if not required:  # None (unknown, already recorded) or [] (none needed)
        return
    if profile.skills is None:
        v.missing_profile_fields.append("skills")
        return
    have = {normalize(skill.name) for skill in profile.skills}
    lacking = [skill for skill in required if normalize(skill) not in have]
    if lacking:
        v.fail(f"تتطلب مهارة {'، '.join(lacking)} وليست في ملفك")
