"""Arabic text: how spellings are folded before they are compared, and the wording every user-facing text shares."""

from __future__ import annotations

from collections.abc import Sequence
import unicodedata

ALEF_AND_YAA_FOLDS = {"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي"}
DIGIT_FOLDS = {
    **{chr(0x0660 + digit): str(digit) for digit in range(10)},
    **{chr(0x06F0 + digit): str(digit) for digit in range(10)},
}
FOLDS = str.maketrans({**ALEF_AND_YAA_FOLDS, **DIGIT_FOLDS})
TATWEEL = "ـ"


def is_ignorable(char: str) -> bool:
    """Whether the character is a diacritic or a tatweel: it changes how a word looks, not which word it is."""
    return unicodedata.category(char) == "Mn" or char == TATWEEL


def normalize_text(value: object) -> str:
    """The key under which two spellings of the same words are the same text.

    NFKC and lower case, no diacritics or tatweel, one alef, one yaa, one set of digits and single spaces.
    Grouping and every comparison of a request with a record use it; search adds one more fold of its own.
    """
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    kept = "".join(char for char in text if not is_ignorable(char))
    return " ".join(kept.translate(FOLDS).split())


BASE_CITY_ALIASES = ("مكة", "المدينة")


def city_key(value: str | None) -> str:
    """Normalize a Saudi city name to its canonical comparison key."""
    return {"مكة المكرمة": "مكة", "المدينة المنورة": "المدينة"}.get(normalize_text(value), normalize_text(value))


def display_city(value: str | None) -> str | None:
    """Return the full Arabic display form for a normalized city name."""
    if value is None:
        return None
    return {"مكة": "مكة المكرمة", "المدينة": "المدينة المنورة"}.get(value, value)


def single_spaced(text: str) -> str:
    """The text on one line with single spaces: how a request or a saved interest is sent and searched."""
    return " ".join(text.split())


def saved_interests(interests: Sequence[str]) -> list[str]:
    """Saved interests as the search and the model see them: single-spaced, sorted, no repeats."""
    return sorted({spaced for interest in interests if (spaced := single_spaced(interest))})


FACT_LABELS: dict[str, str] = {
    "title": "العنوان",
    "application_url": "رابط التقديم",
    "opportunity_type": "نوع الفرصة",
    "delivery_mode": "طريقة المشاركة",
    "city": "المدينة",
    "remote_participation_allowed": "إتاحة المشاركة عن بعد",
    "physical_attendance_required": "اشتراط الحضور الفعلي",
    "start_date": "تاريخ البداية",
    "end_date": "تاريخ النهاية",
    "date_interval": "تاريخا البداية والنهاية",
    "deadline_date": "آخر موعد للتقديم",
    "deadline_instant": "آخر موعد للتقديم",
    "registration_status": "حالة التسجيل",
    "registration_opens_date": "موعد فتح التسجيل",
    "fee_sar": "الرسوم",
    "duration_days": "المدة",
    "session_count": "عدد الجلسات",
    "hours_per_session": "ساعات الجلسة",
    "required_skills": "المهارات المطلوبة",
    "required_major": "التخصص المطلوب",
    "mandatory_requirements": "الشروط الإلزامية",
    "preferred_requirements": "الشروط المفضلة",
    "organizer": "الجهة المنظمة",
    "beginner_friendly": "الملاءمة للمبتدئين",
}


def amount(value: float) -> str:
    """A number as a person writes it: no trailing .0, at most two decimals, and zero without a sign."""
    rounded = round(value, 2)
    if rounded == int(rounded):
        return str(int(rounded))
    return f"{rounded:.2f}".rstrip("0")


def day_count(count: int) -> str:
    """A number of days with Arabic number agreement."""
    if count == 1:
        return "يوم واحد"
    if count == 2:
        return "يومان"
    tail = count % 100
    if 3 <= tail <= 10:
        return f"{count} أيام"
    if 11 <= tail <= 99:
        return f"{count} يومًا"
    return f"{count} يوم"


def clip(text: str, limit: int) -> str:
    """The first `limit` characters of `text`, cut at the last space when that is past the middle of them."""
    cut = text[:limit]
    space = cut.rfind(" ")
    return cut[:space] if len(text) > limit and space > limit // 2 else cut
