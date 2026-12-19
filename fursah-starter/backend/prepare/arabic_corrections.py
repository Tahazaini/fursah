"""Arabic wording of an announcement that corrects, updates or takes back an earlier one."""

from __future__ import annotations

from .announcement_reading import Reading
from .arabic_dates import DATE, date_field, parsed_date


def correction_reference(x: Reading) -> None:
    """Whether this announcement corrects an earlier one, and which."""
    a, s, put = x.a, x.s, x.put
    opening, pause = x.matches["opening"], x.matches["pause"]
    correction = s.search(r"(?:تحديث|تصحيح) من (.+?) (?:بتاريخ|لفرصة|بشان)")
    if correction:
        put("explicit_correction", True, correction)
        reference = s.search(r"المعلن(?:ة)? يوم\s*(" + DATE + ")")
        if reference:
            a.update_reference_date = parsed_date(x, reference[1])
        if a.update_reference_date is not None and pause:
            a.update_fields.add("registration_status")
            if opening:
                a.update_fields.add("registration_opens_date")
    x.matches["correction"] = correction


def corrected_values(x: Reading) -> None:
    """Values a correction replaces: dates and session count."""
    a, s, put = x.a, x.s, x.put
    correction = x.matches["correction"]
    date_field(
        x,
        "start_date",
        r"(?:تغير الموعد|تم تعديل (?:موعد|تاريخ) البداية) من\s*" + DATE + r"\s*الي\s*(" + DATE + ")",
        correction=True,
    )
    date_field(
        x,
        "deadline_date",
        r"(?:مدد|تم تمديد) اخر (?:يوم|موعد) للتقديم من\s*" + DATE + r"\s*الي\s*(" + DATE + ")",
        correction=True,
    )
    if correction and a.update_reference_date and {"start_date", "end_date"} & a.update_fields:
        if a.fields["end_date"] is not None:
            a.update_fields.add("end_date")
    m = s.search(r"تم تعديل عدد اللقاءات من \d+ الي (\d+)")
    if m:
        put("session_count", int(m[1]), m)
        a.update_fields.add("session_count")


def rescinded_cancellation(x: Reading) -> None:
    """A cancellation that was taken back."""
    a, s, put = x.a, x.s, x.put
    m = s.search(r"(?:العدول عن الالغاء|الغاء قرار الالغاء|اعادة اقامة النشاط)")
    if m:
        put("cancellation_rescinded", True, m)
        reopen = s.search(r"(?:سيفتح التسجيل|سيُفتح التسجيل|اعادة فتح التسجيل)")
        put("registration_status", "not_open_yet" if reopen and "سيفتح" in reopen[0] else "unknown", reopen or m)
        a.update_fields.add("registration_status")
