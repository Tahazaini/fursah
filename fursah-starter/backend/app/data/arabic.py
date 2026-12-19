"""Shared helpers for reading Arabic announcement text.

Every pattern here runs on the original text, so a match can be quoted exactly.
`ar()` makes a pattern tolerant of the spelling differences that do not change
meaning: diacritics, tatweel, the forms of alef, ya/alef maqsura and ta marbuta.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

_MARKS = "[\u064b-\u065f\u0670\u0640]*"
_VARIANTS = {
    "ا": "[اأإآٱ]", "أ": "[اأإآٱ]", "إ": "[اأإآٱ]", "آ": "[اأإآٱ]",
    "ي": "[يى]", "ى": "[يى]",
    "ة": "[ةه]", "ه": "[ةه]",
}


def ar(pattern: str) -> str:
    """Return `pattern` with every Arabic letter allowed to carry marks and spelling variants."""
    out = []
    for char in pattern:
        if "\u0621" <= char <= "\u064a":
            out.append(_VARIANTS.get(char, char) + _MARKS)
        else:
            out.append(char)
    return "".join(out)


def search(pattern: str, text: str, flags: int = 0) -> re.Match[str] | None:
    return re.search(ar(pattern), text, flags)


def finditer(pattern: str, text: str, flags: int = 0):
    return re.finditer(ar(pattern), text, flags)


def normalize(text: str | None) -> str:
    """Loose form for comparing Arabic text: no marks, one alef, ya and ta marbuta, one space, lower case."""
    text = unicodedata.normalize("NFKC", str(text or "")).casefold()
    text = re.sub("[\u064b-\u065f\u0670\u0640]", "", text)
    text = text.translate(str.maketrans("أإآٱىة", "اااايه"))
    return " ".join(text.split())


MONTHS = {
    "يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "إبريل": 4, "ابريل": 4, "مايو": 5,
    "يونيو": 6, "يوليو": 7, "أغسطس": 8, "اغسطس": 8, "سبتمبر": 9, "أكتوبر": 10,
    "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12,
}
_MONTH_ALTERNATION = "|".join(sorted({ar(m) for m in MONTHS}, key=len, reverse=True))
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

DATE = rf"(?P<day>[0-9٠-٩]{{1,2}})\s+(?P<month>{_MONTH_ALTERNATION})\s+(?P<year>[0-9٠-٩]{{4}})"
"""A written date such as «23 أكتوبر 2026». Use with `re` directly: it is already spelling-tolerant."""

MONTH_WORD = rf"(?<![\u0621-\u064a])(?:{_MONTH_ALTERNATION})(?![\u0621-\u064a])"


def month_number(word: str) -> int | None:
    key = normalize(word)
    for name, number in MONTHS.items():
        if normalize(name) == key:
            return number
    return None


def to_date(day: str, month: str, year: str) -> date | None:
    """The calendar date, or None when it does not exist (31 فبراير)."""
    number = month_number(month)
    if number is None:
        return None
    try:
        return date(int(year.translate(_DIGITS)), number, int(day.translate(_DIGITS)))
    except ValueError:
        return None


def date_from(match: re.Match[str], prefix: str = "") -> date | None:
    return to_date(match.group(f"{prefix}day"), match.group(f"{prefix}month"), match.group(f"{prefix}year"))


def named_date(name: str) -> str:
    """DATE with its groups renamed, so two dates can share one pattern."""
    return DATE.replace("?P<day>", f"?P<{name}day>").replace("?P<month>", f"?P<{name}month>").replace(
        "?P<year>", f"?P<{name}year>"
    )
