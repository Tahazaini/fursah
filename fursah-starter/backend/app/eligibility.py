"""Judge one opportunity against one request: the checks, in order, and the score they leave."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .availability import RIYADH, availability
from .text import amount, city_key, day_count, normalize_text

_BOILERPLATE = frozenset(
    normalize_text(w)
    for w in (
        "يشترط يجب يتعين شرط الزامي ان يكون المتقدم المتقدمة المشارك من في على بمستوى بالمستوى "
        "مستوى متقدم متوسط مبتدئ ممتاز جيد اتقان اجادة معرفة مهارة مهارات تخصص مطلوب مطلوبة "
        "فقط لا يقبل الا طالب طالبا جامعي جامعيا جامعية الجامعة درجة البكالوريوس بكالوريوس "
        "الماجستير الدكتوراه ثانوي ثانوية دبلوم"
    ).split()
)
_MANDATORY_CLAUSE_SPLIT = re.compile(r"[،;؛]|\s+و(?=\S)")
_UNMODELED_MANDATORY_CUE = re.compile(
    "|".join(
        sorted(
            {
                normalize_text(w)
                for w in "سعودي جنسيه جنسية مقيم اقامه إقامة عمر خبره خبرة معدل ذكور اناث إناث سيدات رجال مواطن تفرغ".split()
            }
        )
    )
)

SKILL_ALIASES = {"بايثون": "python", "بيثون": "python"}

MAJOR_EQUIVALENTS: dict[str, frozenset[str]] = {
    normalize_text(group[0]): frozenset(normalize_text(item) for item in group)
    for group in (
        ("الأعمال", "إدارة الأعمال", "ريادة الأعمال"),
        ("البيئة", "علوم البيئة"),
        ("التصميم", "التصميم الجرافيكي", "التصميم الداخلي"),
        ("التقنية", "تقنية المعلومات"),
        ("الصحة", "الصحة العامة"),
    )
}


def skill(value):
    return SKILL_ALIASES.get(normalize_text(value), normalize_text(value))


_UNCONFIRMABLE_WORDS = (
    "عمر",
    "السنة الاخيرة",
    "سنه اخيره",
    "سنوات خبرة",
    "مستوي",
    "مستوى",
    "الاخيرة من دراسته",
    "اخيرة من دراسته",
)


@dataclass(frozen=True)
class Assessment:
    """One opportunity judged against one request: caveats to show, profile data it waits on, why it fits, its score."""

    caveats: list[str]
    missing: list[str]
    reasons: list[str]
    score: int
    application_status: str


@dataclass(frozen=True)
class CandidateItem:
    group: Any
    assessment: Assessment


@dataclass
class _Check:
    """One opportunity being judged against one request, with the notes gathered along the way."""

    group: Any
    request: Any
    interpretation: Any
    instant: Any
    caveats: list[str]
    missing: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    beginner_boost: int = 0
    application_status: str = ""

    @property
    def f(self) -> dict:
        return self.group.fields

    @property
    def wanted(self):
        return self.interpretation.filters


def _require_title(c: _Check) -> str | None:
    return None if c.f.get("title") else "missing_title"


def _check_place_and_mode(c: _Check) -> str | None:
    f, wanted = c.f, c.wanted
    for name, allowed in (("opportunity_type", wanted.opportunity_types), ("delivery_mode", wanted.delivery_modes)):
        if allowed and f.get(name) not in allowed:
            return "wrong_type_or_mode"
    physical, online = f.get("physical_attendance_required"), f.get("delivery_mode") == "online"
    if physical is True and online:
        if wanted.delivery_modes:
            return "attendance"
        c.caveats.append("وصف المشاركة عن بعد يتعارض مع شرط الحضور الفعلي؛ تحقق من الجهة.")
    attends_in_person = physical is True or not online
    cities = wanted.location_preference
    if cities and attends_in_person and city_key(f.get("city") or "") not in {city_key(x) for x in cities}:
        return "location"
    return None


def _check_cost_and_length(c: _Check) -> str | None:
    """Reject a fee or a length above its limit, or one that is unknown: an unknown cannot be shown to fit."""
    f, wanted = c.f, c.wanted
    for maximum, name in ((wanted.max_budget_sar, "fee_sar"), (wanted.max_duration_days, "duration_days")):
        if maximum is not None and (f.get(name) is None or f[name] > maximum):
            return "unknown_or_above_limit"
    return None


def _check_availability_and_dates(c: _Check) -> str | None:
    c.application_status, unavailable, _ = availability(c.group, c.instant)
    if unavailable:
        return unavailable
    wanted, start, end = c.wanted, c.f.get("start_date"), c.f.get("end_date")
    if wanted.available_from and (start is None or start < wanted.available_from):
        return "start_outside_window"
    if wanted.available_to and (end is None or end > wanted.available_to):
        return "end_outside_window"
    return None


def _note_beginner_fit(c: _Check) -> None:
    if not c.wanted.beginner:
        return
    if c.f.get("beginner_friendly"):
        c.beginner_boost = 10
    else:
        c.caveats.append("مناسبته للمبتدئين غير مؤكدة")


def _note_attendance_and_dates(c: _Check) -> None:
    f = c.f
    if f.get("delivery_mode") == "hybrid" and f.get("physical_attendance_required") is None:
        c.caveats.append("متطلبات الحضور الفعلي غير مؤكدة.")
    if f.get("start_date") is None or f.get("end_date") is None:
        c.caveats.append("موعد النشاط أو نهايته غير مؤكد.")


def _note_opening_and_deadline(c: _Check) -> None:
    f = c.f
    if f.get("registration_status") in {"not_open", "not_open_yet", "paused"}:
        c.caveats.append("مر موعد الفتح المعلن؛ يلزم تأكيد بدء استقبال الطلبات فعلياً.")
    if f.get("deadline_date") == c.instant.astimezone(RIYADH).date() and not f.get("deadline_instant"):
        c.caveats.append("آخر يوم للتقديم اليوم؛ ساعة الإغلاق والمنطقة الزمنية غير مذكورتين.")


def _note_registration(c: _Check) -> None:
    status = c.f.get("registration_status")
    if status is None:
        c.caveats.append("حالة التسجيل الحالية غير مؤكدة.")
    elif status == "open":
        c.reasons.append("التسجيل مفتوح وفق الإعلان المتاح.")
    if "registration_status" in c.group.conflicts:
        c.caveats.append("توجد معلومات متعارضة عن التسجيل.")
    if c.f.get("mandatory_requirements") is None:
        c.caveats.append("شروط الأهلية غير محددة بالكامل في المصادر.")


def _check_skills(c: _Check) -> str | None:
    profile, required = c.request.profile, c.f.get("required_skills") or []
    if not required:
        return None
    if profile.skills is None:
        c.missing.append("profile.skills")
    elif not {skill(s) for s in required} <= {skill(s.name) for s in profile.skills}:
        return "required_skills"
    else:
        c.reasons.append("المهارات الإلزامية متوافقة مع ملفك.")
    return None


def _check_major(c: _Check) -> str | None:
    profile, mandatory, major = c.request.profile, c.f.get("mandatory_requirements"), c.f.get("required_major")
    if not major:
        return None
    if not profile.field_of_study and any("سنة" in line and "أخيرة" in line for line in mandatory or []):
        c.caveats.append("يشترط تخصص مرتبط بالفرصة وسنة دراسية محددة؛ تحقّق من الشرطين قبل التقديم.")
    elif not profile.field_of_study:
        c.missing.append("profile.field_of_study")
    elif "ذي صلة" in str(mandatory) or "ذات صلة" in str(mandatory):
        c.caveats.append("صلة التخصص بمجال الفرصة تحتاج تأكيداً من الجهة المنظمة.")
    else:
        studied, wanted_major = normalize_text(profile.field_of_study), normalize_text(major)
        if studied != wanted_major and studied not in MAJOR_EQUIVALENTS.get(wanted_major, frozenset({wanted_major})):
            return "major"
    return None


def _note_unconfirmed_requirements(c: _Check) -> None:
    """Add a caveat for every mandatory requirement the checks above could not confirm."""
    mandatory, required, major = (
        c.f.get("mandatory_requirements") or [],
        c.f.get("required_skills") or [],
        c.f.get("required_major"),
    )
    checked_tokens = {token for value in [*required, major or ""] for token in normalize_text(str(value)).split()}

    def covered(clause: str) -> bool:
        """Every word of the clause is boilerplate or belongs to a requirement that was already checked."""
        if any(t not in _BOILERPLATE and t not in checked_tokens for t in re.findall(r"\w+", clause)):
            return False
        names_major = bool(major) and (normalize_text(major) in clause or "تخصص" in clause)
        return names_major or any(normalize_text(s) in clause for s in required)

    for requirement in mandatory:
        if any(word in normalize_text(requirement) for word in _UNCONFIRMABLE_WORDS):
            c.caveats.append("لم يمكن تأكيد شرط: " + requirement)
    for requirement in mandatory:
        n = normalize_text(requirement)
        clauses = [clause for clause in _MANDATORY_CLAUSE_SPLIT.split(n) if re.search(r"\w", clause)]
        confirmed = (
            bool(clauses) and all(covered(clause) for clause in clauses) and not _UNMODELED_MANDATORY_CUE.search(n)
        )
        if not confirmed and not any(requirement in caveat for caveat in c.caveats):
            c.caveats.append("يلزم التحقق من شرط: " + requirement)


def _note_reasons(c: _Check) -> None:
    f, wanted, cities = c.f, c.wanted, c.wanted.location_preference
    if cities and f.get("delivery_mode") == "online":
        c.reasons.append("يمكنك المشاركة عن بُعد من مدينتك.")
    elif cities and f.get("city"):
        c.reasons.append("الموقع يطابق تفضيلك: " + f["city"] + ".")
    if wanted.max_budget_sar is None and f.get("fee_sar") is not None:
        c.reasons.append("الرسوم المعلنة: " + amount(f["fee_sar"]) + " ريال.")
    if wanted.max_budget_sar is not None:
        c.reasons.append("الرسوم المعلنة " + amount(f["fee_sar"]) + " ريال ضمن ميزانيتك.")
    if wanted.max_duration_days is not None:
        c.reasons.append("المدة التقويمية " + day_count(f["duration_days"]) + " ضمن الحد المطلوب.")
    if f.get("fee_sar") is None:
        c.caveats.append("الرسوم غير معلنة.")


_CHECKS = (
    _require_title,
    _check_place_and_mode,
    _check_cost_and_length,
    _check_availability_and_dates,
    _note_beginner_fit,
    _note_attendance_and_dates,
    _note_opening_and_deadline,
    _note_registration,
    _check_skills,
    _check_major,
    _note_unconfirmed_requirements,
    _note_reasons,
)


def evaluate(group, request, interpretation, instant, rejections: Counter | None = None) -> Assessment | None:
    """Judge one opportunity against one request. Returns None when a check rejects it; `rejections` counts why.

    The checks run in the order of _CHECKS, and the first to reject decides the reason counted. Notes
    (caveats, reasons, missing profile data) accumulate from the checks that do not reject.
    """
    c = _Check(group, request, interpretation, instant, caveats=list(group.warnings))
    for check in _CHECKS:
        if rejection := check(c):
            if rejections is not None:
                rejections[rejection] += 1
            return None
    caveats = list(dict.fromkeys(c.caveats))
    score = 65 - min(30, len(caveats) * 5)
    score += c.beginner_boost
    if normalize_text(c.f["title"]) == normalize_text(request.query):
        score += 10
    return Assessment(
        caveats=caveats, missing=c.missing, reasons=c.reasons, score=score, application_status=c.application_status
    )
