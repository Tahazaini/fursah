"""Arabic wording for when an opportunity runs, when applications close and whether registration is open."""

from __future__ import annotations

import re
from datetime import date

from .announcement_reading import Reading

_MONTHS = {
    name: i
    for i, name in enumerate(
        "يناير فبراير مارس ابريل مايو يونيو يوليو اغسطس سبتمبر اكتوبر نوفمبر ديسمبر".split(),
        1,
    )
}


_MONTHS.update(
    {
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
    }
)


DATE = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}\s*(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\s*\d{4})"


_SHORT_DATE = r"\d{1,2}\s*(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + ")"


def parsed_date(x: Reading, value: str) -> date | None:
    """A date written as 2026-10-18 or as a day, an Arabic month name and a year. A date that cannot exist is recorded as a warning."""
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
        m = re.fullmatch(r"(\d+)\s*(.+?)\s*(\d{4})", value)
        return date(int(m[3]), _MONTHS[m[2]], int(m[1])) if m else None
    except (ValueError, KeyError):
        x.a.warnings.append("تاريخ غير صالح في المصدر: " + value)
        return None


def date_field(x: Reading, key, pattern, group=1, correction=False):
    """Read one date field. Two different dates are a conflict, unless the text is a correction."""
    a, s = x.a, x.s
    matches = list(re.finditer(pattern, s.text, re.I))
    m = matches[0] if matches else None
    if m:
        values = {parsed_date(x, match[group]) for match in matches}
        if len(values) > 1 and not correction:
            a.fields[key] = None
            a.warnings.append("تواريخ متعارضة في المصدر للحقل " + key)
        else:
            x.put(key, parsed_date(x, m[group]), m)
        if correction:
            a.update_fields.add(key)
            if key == "deadline_date":
                a.fields["deadline_instant"] = None
                a.evidence["deadline_instant"] = s.quote(m)
                a.update_fields.add("deadline_instant")
    return m


def activity_dates(x: Reading) -> None:
    """Start and end dates of the activity, including one-day and from-to forms."""
    a, s, put = x.a, x.s, x.put
    start_date_match = date_field(
        x,
        "start_date",
        r"(?:(?:يبدا|تبدا)(?: (?:البرنامج|النشاط|الورشة|الدورة))?|تاريخ البداية)\s*(?:يوم|في|:)\s*(" + DATE + ")",
    )
    end_date_match = date_field(
        x,
        "end_date",
        r"(?:(?:ينتهي|تنتهي)(?: (?:البرنامج|النشاط|الورشة|الدورة))?|تاريخ النهاية\s*:?)\s*(?:(?:يوم|في)\s*)?("
        + DATE
        + ")",
    )
    single = date_field(x, "start_date", r"(?:نشاط ليوم واحد بتاريخ|يقام يوم|تقام يوم)\s*(" + DATE + r")(?:\s*فقط)?")
    if single:
        put("end_date", a.fields["start_date"], single)
    activity_range = s.search(
        r"(?:^|[.]\s*|(?:يقام|تقام|النشاط|البرنامج)\s+)من\s*(" + DATE + "|" + _SHORT_DATE + r")\s*الي\s*(" + DATE + ")"
    )
    if activity_range:
        end = parsed_date(x, activity_range[2])
        start_value = activity_range[1]
        if end and not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", start_value) or re.search(r"\d{4}$", start_value)):
            start_value += " " + str(end.year)
        start = parsed_date(x, start_value)
        if start and end and start <= end:
            put("start_date", start, activity_range)
            put("end_date", end, activity_range)
        else:
            a.warnings.append("فترة نشاط غير صالحة او غامضة في المصدر")
    x.matches.update(start=start_date_match, end=end_date_match, single=single)


def deadline(x: Reading) -> None:
    """The last day to apply."""
    deadline_label = r"(?:اخر (?:يوم|موعد(?: نهائي)?)(?: للتقديم)?|الموعد النهائي(?: للتقديم)?)"
    date_field(x, "deadline_date", deadline_label + r"\s*:?\s*(" + DATE + ")")


def registration(x: Reading) -> None:
    """When registration opens, and its stated status."""
    s, put = x.s, x.put
    opening = date_field(
        x,
        "registration_opens_date",
        r"(?:يفتح|سيفتح|يعاد فتح|يبدا) (?:التسجيل (?:مجددا )?)?(?:يوم|بتاريخ|في)\s*(" + DATE + ")",
    )
    pause = s.search(r"(?:اوقفنا|تم ايقاف|ايقاف) استقبال الطلبات مؤقتا|التسجيل (?:متوقف|معلق) مؤقتا")
    statuses = [
        (
            "cancelled",
            r"الغيت هذه الفرصة|الغ[وا]ه|الغاء (?:البرنامج|النشاط|الفرصة)|اعتذر المنظمون عن اقامة البرنامج",
        ),
        (
            "paused",
            r"(?:اوقفنا|تم ايقاف|ايقاف) استقبال الطلبات مؤقتا|التسجيل (?:متوقف|معلق) مؤقتا",
        ),
        ("full", r"اغلق التسجيل لاكتمال المقاعد|اكتملت المقاعد"),
        ("closed", r"باب التقديم مغلق|التسجيل مغلق|اغلق التسجيل|انتهي استقبال الطلبات"),
        ("not_open_yet", r"لم يبدا التسجيل بعد|سيفتح التسجيل|لم يفتح بعد"),
        (
            "open",
            r"التسجيل مفتوح|تستقبل الطلبات الان|باب المشاركة مفتوح|باب التقديم مفتوح",
        ),
    ]
    for value, pattern in statuses:
        m = s.search(pattern)
        if m:
            put("registration_status", value, m)
            break
    x.matches.update(opening=opening, pause=pause)
