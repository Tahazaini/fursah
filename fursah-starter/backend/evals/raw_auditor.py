"""Independent raw-source availability and fee auditor: it checks status, opening, dates and the stated fee, nothing else.

Intentionally imports nothing from app.domain.* so it cannot share bugs with the backend.
"""

from __future__ import annotations

import csv
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_AR_TRANS = str.maketrans("أإآٱى٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "ااااي01234567890123456789")
_RIYADH_TZ = timezone(timedelta(hours=3))
_MONTHS = {
    "يناير": 1,
    "فبراير": 2,
    "مارس": 3,
    "ابريل": 4,
    "مايو": 5,
    "يونيو": 6,
    "يوليو": 7,
    "اغسطس": 8,
    "سبتمبر": 9,
    "اكتوبر": 10,
    "نوفمبر": 11,
    "ديسمبر": 12,
    "كانون الثاني": 1,
    "شباط": 2,
    "اذار": 3,
    "نيسان": 4,
    "ايار": 5,
    "حزيران": 6,
    "تموز": 7,
    "اب": 8,
    "ايلول": 9,
    "تشرين الاول": 10,
    "تشرين الثاني": 11,
    "كانون الاول": 12,
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sept": 9,
    "sep": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE_PAT = (
    r"(?:\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}\s*(?:" + _MONTH_ALT + r")\.?\s*,?\s*\d{4}"
    r"|(?:" + _MONTH_ALT + r")\.?\s+\d{1,2},?\s+\d{4})"
)


def _norm(text: str) -> str:
    cleaned = "".join(
        c.translate(_AR_TRANS)
        for c in unicodedata.normalize("NFKC", str(text or ""))
        if unicodedata.category(c) != "Mn" and c != "ـ"
    )
    return " ".join(cleaned.casefold().split())


def _parse_date(token: str) -> date | None:
    cleaned = " ".join(token.strip().replace(",", " ").replace(".", " ").split())
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        try:
            return date.fromisoformat(cleaned)
        except ValueError:
            return None
    dmy = re.fullmatch(r"(\d{1,2})\s*(.+?)\s*(\d{4})", cleaned)
    if dmy and dmy.group(2).strip() in _MONTHS:
        try:
            return date(int(dmy.group(3)), _MONTHS[dmy.group(2).strip()], int(dmy.group(1)))
        except ValueError:
            return None
    mdy = re.fullmatch(r"([a-z]+)\s+(\d{1,2})\s+(\d{4})", cleaned)
    if mdy and mdy.group(1) in _MONTHS:
        try:
            return date(int(mdy.group(3)), _MONTHS[mdy.group(1)], int(mdy.group(2)))
        except ValueError:
            return None
    return None


def _status_reasons(text: str) -> list[str]:
    """Cancelled, closed, full or paused, as the announcement states it."""
    reasons: list[str] = []
    if re.search(
        r"الغيت هذه الفرصة|الغاء (?:البرنامج|النشاط|الفرصة)|اعتذر المنظمون عن اقامة|\bcancelled\b|\bcanceled\b",
        text,
    ):
        if not re.search(r"العدول عن الالغاء|الغاء قرار الالغاء|اعادة اقامة النشاط", text):
            reasons.append("raw_cancelled")
    if re.search(
        r"باب التقديم مغلق|التسجيل مغلق|اغلق التسجيل|انتهي استقبال الطلبات|\bregistration closed\b|\bapplications? closed\b|\bstatus\s*:\s*closed\b|\bexpired\b",
        text,
    ):
        reasons.append("raw_closed")
    if re.search(r"اكتملت المقاعد|اغلق التسجيل لاكتمال المقاعد|\bsold out\b|\bwaitlist only\b", text):
        reasons.append("raw_full")
    if re.search(r"ايقاف استقبال الطلبات مؤقتا|التسجيل (?:متوقف|معلق) مؤقتا|\bregistration paused\b", text):
        reasons.append("raw_paused")
    return reasons


def _opening_reasons(text: str, today: date) -> list[str]:
    """Registration that has not opened yet."""
    reasons: list[str] = []
    opens_m = re.search(
        r"(?:(?:يفتح|سيفتح|يعاد فتح|يبدا) (?:التسجيل (?:مجددا )?)?(?:يوم|بتاريخ|في)|\b(?:registration opens|opens on))\s*:?\s*("
        + _DATE_PAT
        + ")",
        text,
    )
    if opens_m:
        od = _parse_date(opens_m.group(1))
        if od and od > today:
            reasons.append("raw_not_open_yet")
    elif re.search(r"لم يبدا التسجيل بعد|لم يفتح بعد|\bnot open yet\b", text):
        reasons.append("raw_not_open_yet")
    return reasons


def _activity_dates(text: str) -> tuple[date | None, date | None]:
    """The start and end of the activity, after any stated correction."""
    start_d = end_d = None
    m_range = re.search(
        r"(?:من|\b(?:from|dates?)\s*:?)\s*(" + _DATE_PAT + r")\s*(?:الي|\bto\b|-|–|—)\s*(" + _DATE_PAT + ")",
        text,
    )
    if m_range:
        start_d = _parse_date(m_range.group(1))
        end_d = _parse_date(m_range.group(2))
    m_start = re.search(
        r"(?:(?:يبدا|تبدا)(?: (?:البرنامج|النشاط|الورشة|الدورة))?|تاريخ البداية|\bstarts?(?: on)?|\bstart date)\s*(?:يوم|في|:)?\s*("
        + _DATE_PAT
        + ")",
        text,
    )
    if m_start:
        start_d = _parse_date(m_start.group(1)) or start_d
    m_end = re.search(
        r"(?:(?:ينتهي|تنتهي)(?: (?:البرنامج|النشاط|الورشة|الدورة))?|تاريخ النهاية|\bends?(?: on)?|\bend date)\s*(?:يوم|في|:)?\s*("
        + _DATE_PAT
        + ")",
        text,
    )
    if m_end:
        end_d = _parse_date(m_end.group(1)) or end_d
    m_single = re.search(r"(?:نشاط ليوم واحد بتاريخ|يقام يوم|تقام يوم|عقدت يوم|اقيمت يوم)\s*(" + _DATE_PAT + ")", text)
    if m_single:
        d = _parse_date(m_single.group(1))
        if d:
            start_d = start_d or d
            end_d = end_d or d

    m_start_corr = re.search(
        r"(?:تغير الموعد|تم تعديل (?:موعد|تاريخ) البداية) من\s*" + _DATE_PAT + r"\s*الي\s*(" + _DATE_PAT + ")",
        text,
    )
    if m_start_corr:
        start_d = _parse_date(m_start_corr.group(1)) or start_d
    m_end_corr = re.search(
        r"(?:تغير (?:موعد|تاريخ) النهاية|تم تعديل (?:موعد|تاريخ) النهاية) من\s*"
        + _DATE_PAT
        + r"\s*الي\s*("
        + _DATE_PAT
        + ")",
        text,
    )
    if m_end_corr:
        end_d = _parse_date(m_end_corr.group(1)) or end_d
    return start_d, end_d


def _deadline_reasons(text: str, today: date, eval_time: datetime) -> list[str]:
    """An application deadline that has passed. An extension, then an exact instant, then a date."""
    reasons: list[str] = []
    m_dl_ext = re.search(
        r"(?:مدد|تم تمديد) اخر (?:يوم|موعد) للتقديم من\s*" + _DATE_PAT + r"\s*الي\s*(" + _DATE_PAT + ")",
        text,
    )
    m_dl_iso = re.search(
        r"(?:اخر (?:يوم|موعد(?: نهائي)?)(?: للتقديم)?|الموعد النهائي(?: للتقديم)?)\s*:?\s*(\d{4}-\d{2}-\d{2}t\d{2}:\d{2}(?::\d{2})?(?:z|[+-]\d{2}:\d{2}))",
        text,
    )
    m_dl = re.search(
        r"(?:اخر (?:يوم|موعد(?: نهائي)?)(?: للتقديم)?|الموعد النهائي(?: للتقديم)?|\b(?:application deadline|registration deadline|deadline|apply by|closes on))\s*:?\s*("
        + _DATE_PAT
        + ")",
        text,
    )
    if m_dl_ext:
        dl_d = _parse_date(m_dl_ext.group(1))
        if dl_d and today > dl_d:
            reasons.append("raw_deadline_passed")
    elif m_dl_iso:
        dl_dt = datetime.fromisoformat(m_dl_iso.group(1).upper().replace("Z", "+00:00"))
        if eval_time >= dl_dt:
            reasons.append("raw_deadline_passed")
    elif m_dl:
        dl_d = _parse_date(m_dl.group(1))
        if dl_d and today > dl_d:
            reasons.append("raw_deadline_passed")
    return reasons


def _stated_fee(text: str) -> float | None:
    raw_fee: float | None = None
    if re.search(r"مجاني|مجانا|بدون رسوم|لا توجد رسوم|\bfree\b", text):
        raw_fee = 0.0
    m_fee = re.search(
        r"(?:رسوم المشاركة|الرسوم|رسوم التسجيل|fee|cost|price)\s*:?\s*(\d+(?:[.,]\d+)?)\s*(?:ريال|sar|riyals?)",
        text,
    )
    if m_fee:
        raw_fee = float(m_fee.group(1).replace(",", "."))
    return raw_fee


def _lifted_reasons(latest_text: str) -> tuple[set[str], set[str]]:
    """Problems the latest announcement lifts: (in every source, in the earlier sources only)."""
    everywhere = (
        {"raw_cancelled"}
        if re.search(r"العدول عن الالغاء|الغاء قرار الالغاء|اعادة اقامة النشاط", latest_text)
        else set()
    )
    earlier: set[str] = set()
    if re.search(r"(?:مدد|تم تمديد) اخر (?:يوم|موعد)", latest_text):
        earlier.add("raw_deadline_passed")
    if re.search(r"(?:تغير|تم تعديل) (?:الموعد|موعد|تاريخ)", latest_text):
        earlier |= {"raw_ended", "raw_started_past"}
    return everywhere, earlier


@dataclass(frozen=True)
class RawAuditVerdict:
    source_id: str
    visible: bool
    available: bool
    reasons: tuple[str, ...]
    raw_fee: float | None


class IndependentRawAuditor:
    """Audit returned source IDs directly against raw CSV rows."""

    def __init__(self, raw_csv_path: Path):
        self.rows: dict[str, dict[str, str]] = {}
        with raw_csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                sid = row["source_id"].strip()
                self.rows[sid] = row

    def audit_source(self, source_id: str, eval_time: datetime) -> RawAuditVerdict:
        """Judge one announcement from its raw text alone: is it visible, and is anything stopping an application?"""
        row = self.rows.get(source_id)
        if row is None:
            return RawAuditVerdict(source_id, False, False, ("missing_source_id",), None)
        visible = datetime.fromisoformat(row["published_at"].replace("Z", "+00:00")) <= eval_time
        text = _norm(row["content"])
        today = eval_time.astimezone(_RIYADH_TZ).date()
        start_d, end_d = _activity_dates(text)
        reasons = [] if visible else ["future_published_at"]
        reasons += _status_reasons(text) + _opening_reasons(text, today)
        if end_d and end_d < today:
            reasons.append("raw_ended")
        elif not end_d and start_d and start_d < today:
            reasons.append("raw_started_past")
        reasons += _deadline_reasons(text, today, eval_time)
        return RawAuditVerdict(
            source_id=source_id,
            visible=visible,
            available=visible and not reasons,
            reasons=tuple(dict.fromkeys(reasons)),
            raw_fee=_stated_fee(text),
        )

    def audit_group_sources(
        self, source_ids: list[str], eval_time: datetime, constraints: dict[str, Any] | None = None
    ) -> tuple[bool, list[str]]:
        """Audit every source behind one recommendation. A later announcement can lift an earlier one's problem."""
        if not source_ids:
            return False, ["empty_source_ids"]
        verdicts = [self.audit_source(sid, eval_time) for sid in source_ids]
        violations = [f"{verdict.source_id}:future_published_at" for verdict in verdicts if not verdict.visible]
        known = sorted(
            (datetime.fromisoformat(self.rows[s]["published_at"].replace("Z", "+00:00")), s)
            for s in source_ids
            if s in self.rows
        )
        if not known:
            return False, ["missing_all_sources"]
        latest_sid = known[-1][1]
        everywhere, earlier = _lifted_reasons(_norm(self.rows[latest_sid]["content"]))
        for verdict in verdicts:
            for reason in verdict.reasons:
                lifted = reason in everywhere or (reason in earlier and verdict.source_id != latest_sid)
                if not lifted:
                    violations.append(f"{verdict.source_id}:{reason}")
        max_budget = (constraints or {}).get("max_budget_sar")
        fees = [verdict.raw_fee for verdict in verdicts if verdict.raw_fee is not None]
        if max_budget is not None and fees and fees[-1] > float(max_budget):
            violations.append(f"budget_exceeded:{fees[-1]}>{max_budget}")
        return not violations, list(dict.fromkeys(violations))
