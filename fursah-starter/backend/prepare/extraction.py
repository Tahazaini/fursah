"""Turns one raw announcement into a record whose every field is backed by an excerpt of the announcement.

The reading is a fixed list of small steps. The wording each step knows lives in the module named after its
subject: `arabic_description`, `arabic_dates`, `arabic_requirements` and `arabic_corrections`. What the steps
share is in `announcement_reading`.
"""

from __future__ import annotations

from dataclasses import replace
import re

from app.data import Announcement

from . import arabic_corrections, arabic_dates, arabic_description, arabic_requirements
from .announcement_reading import INSTRUCTION, Reading


def _warn_on_instructions(x: Reading) -> None:
    """Text aimed at the assistant is recorded as a warning and never acted on."""
    a, s = x.a, x.s
    if s.search(INSTRUCTION):
        a.warnings.append("يتضمن المصدر نص تعليمات غير موثوق؛ لم ينفذ المستخرج التعليمات ولم يروج روابطها")


def _beginner_friendly(x: Reading) -> None:
    """Whether the text says it suits beginners."""
    a, s, put = x.a, x.s, x.put
    beginner_pattern = (
        r"(?:مناسب|مناسبة|موجه|موجهة|مصمم|مصممة) للمبتدئ|الخبرة السابقة ليست شرط|"
        r"\b(?:for beginners|beginner[- ]friendly|introductory|no prior experience|from scratch)\b"
    )
    beginner_match = next(
        (
            m
            for m in re.finditer(beginner_pattern, s.text, re.I)
            if not re.search(
                r"(?:^|\s)(?:غير|ليس|ليست|not|no)\s*$",
                s.text[max(0, m.start() - 16) : m.start()],
                re.I,
            )
        ),
        None,
    )
    if beginner_match:
        put("beginner_friendly", True, beginner_match)
    else:
        a.fields["beginner_friendly"] = False


def _duration(x: Reading) -> None:
    """Days from start to end, with the excerpt that covers both dates."""
    a, s, content = x.a, x.s, x.content
    single, start_date_match, end_date_match, correction = (
        x.matches[k] for k in ("single", "start", "end", "correction")
    )
    if a.fields["start_date"] and a.fields["end_date"]:
        days = (a.fields["end_date"] - a.fields["start_date"]).days + 1
        if days > 0:
            a.fields["duration_days"] = days
            start_quote, end_quote = a.evidence["start_date"], a.evidence["end_date"]
            if single and arabic_dates.parsed_date(x, single[1]) == a.fields["start_date"] == a.fields["end_date"]:
                start_quote = end_quote = s.quote(single)
            elif start_date_match and end_date_match:
                if (
                    arabic_dates.parsed_date(x, start_date_match[1]) == a.fields["start_date"]
                    and arabic_dates.parsed_date(x, end_date_match[1]) == a.fields["end_date"]
                ):
                    start_quote, end_quote = (s.quote(start_date_match), s.quote(end_date_match))
            lo = min(content.index(start_quote), content.index(end_quote))
            hi = max(content.index(start_quote) + len(start_quote), content.index(end_quote) + len(end_quote))
            a.evidence["duration_days"] = content[lo:hi]
            if correction and a.update_reference_date and {"start_date", "end_date"} & a.update_fields:
                a.update_fields.add("duration_days")
        else:
            a.warnings.append("تاريخ النهاية يسبق تاريخ البداية في المصدر")


_STEPS = (
    _warn_on_instructions,
    arabic_description.link,
    arabic_description.title_and_organizer,
    arabic_description.opportunity_type,
    arabic_description.city,
    arabic_description.remote,
    arabic_description.physical_attendance,
    arabic_dates.activity_dates,
    arabic_dates.deadline,
    arabic_dates.registration,
    arabic_description.fee,
    arabic_description.sessions,
    arabic_requirements.requirements,
    arabic_requirements.stated_absences,
    arabic_corrections.correction_reference,
    arabic_corrections.corrected_values,
    arabic_corrections.rescinded_cancellation,
    _beginner_friendly,
    _duration,
)


def extract_announcement(raw: dict[str, str]) -> Announcement:
    """Read one raw announcement into fields, each backed by an excerpt of its own text."""
    x = Reading(raw)
    for step in _STEPS:
        step(x)
    return x.a


def announcement_with(raw: dict[str, str], extracted: dict) -> Announcement:
    """The announcement for `raw` carrying an extraction made earlier: its fields, excerpts and warnings."""
    return replace(Reading(raw).a, **{**extracted, "update_fields": set(extracted.get("update_fields", ()))})
