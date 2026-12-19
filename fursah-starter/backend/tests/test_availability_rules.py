from datetime import date, datetime

import pytest

from app.availability import availability
from app.cards import details
from app.grouping import resolve_groups
from conftest import assert_values, extract_text, group_of


NOW = datetime.fromisoformat("2026-10-18T12:00:00+03:00")


OPEN = ("open", None, None)


def _avail(text, instant=NOW):
    return availability(group_of(extract_text(text), instant=instant), instant)


EXCLUSIONS = {
    "registration_unavailable": [
        "«ورشة السحابة». التسجيل مغلق.",
        "«ورشة السحابة». باب التقديم مغلق.",
        "«ورشة السحابة». اغلق التسجيل لاكتمال المقاعد.",
        "«ورشة السحابة». اكتملت المقاعد.",
        "«ورشة السحابة». انتهى استقبال الطلبات.",
        "«ورشة السحابة». الغيت هذه الفرصة.",
        "«ورشة السحابة». اعتذر المنظمون عن اقامة البرنامج.",
        "«ورشة السحابة». التسجيل مفتوح. لكن التسجيل مغلق الان.",
    ],
    "not_open": [
        "«ورشة السحابة». التسجيل متوقف مؤقتا.",
        "«مؤتمر المستقبل». يفتح التسجيل يوم 1 يناير 2027.",
        "«ورشة السحابة». لم يبدأ التسجيل بعد.",
    ],
    "deadline_passed": [
        "«ورشة السحابة». آخر موعد للتقديم: 1 مارس 2026.",
        "«ورشة السحابة». الموعد النهائي للتقديم 1 اكتوبر 2026.",
        "«ورشة السحابة». آخر يوم للتقديم: 2026-10-01.",
    ],
    "ended": ["«لقاء الذكاء الاصطناعي». يقام يوم 5 أكتوبر 2025 فقط. عن بعد."],
}


@pytest.mark.parametrize(("code", "text"), [(code, text) for code, texts in EXCLUSIONS.items() for text in texts])
def test_availability_exclusion_code(code, text):
    assert _avail(text)[1] == code


@pytest.mark.parametrize(
    "text",
    [
        "«ورشة السحابة». التسجيل مفتوح. تعاد الرسوم كاملة عند الغاء الحجز.",
        "«ورشة السحابة». التسجيل مفتوح. يمكن الغاء الحجز قبل الموعد.",
    ],
)
def test_a_cancelled_booking_does_not_cancel_the_activity(text):
    assert _avail(text) == OPEN


def test_paused_registration_beats_opening_date():
    text = (
        "«معسكر الذكاء». يفتح التسجيل يوم 2026-01-01. اوقفنا استقبال الطلبات مؤقتا. "
        "تبدأ الورشة يوم 2027-02-01 وتنتهي يوم 2027-02-05."
    )
    assert _avail(text) == ("paused", "not_open", "registration_status")


def test_future_opening_is_not_marked_open():
    ann = extract_text("«مؤتمر المستقبل». يفتح التسجيل يوم 1 يناير 2027.")
    assert ann.fields["registration_status"] != "open"


@pytest.mark.parametrize(
    ("text", "dates"),
    [
        (
            "«ورشة السحابة». عن بعد. التسجيل مفتوح. آخر موعد للتقديم: 1 يناير 2027.",
            {"deadline_date": date(2027, 1, 1)},
        ),
        (
            "«ورشة السحابة». تبدأ الورشة يوم 5 مايو 2027. عن بعد. التسجيل مفتوح.",
            {"start_date": date(2027, 5, 5)},
        ),
        ("«ورشة تعلم الآلة». آخر موعد: مفتوح. 5 جلسات. عن بعد. التسجيل مفتوح.", {}),
    ],
)
def test_date_labels_parse_without_warnings_and_stay_open(text, dates):
    ann = extract_text(text)
    assert_values(ann.fields.__getitem__, dates)
    assert not ann.warnings
    assert availability(group_of(ann), NOW) == OPEN


@pytest.mark.parametrize(
    ("text", "dates"),
    [
        (
            "«ورشة السحابة». تاريخ النشر: 1 مايو 2026. عن بعد. التسجيل مفتوح.",
            {"start_date": None, "end_date": None},
        ),
        (
            "«قمة السحابة». آخر موعد للتقديم: 1 ديسمبر 2026. التسجيل مفتوح.",
            {"deadline_date": date(2026, 12, 1)},
        ),
        (
            "«معسكر البرمجة». تعاد الرسوم حتى 1 اكتوبر 2026. تبدأ الورشة يوم 1 يونيو 2027 وتنتهي يوم 3 يونيو 2027. "
            "التسجيل مفتوح.",
            {"end_date": date(2027, 6, 3)},
        ),
    ],
)
def test_unrelated_dates_do_not_close_registration(text, dates):
    ann = extract_text(text)
    assert_values(ann.fields.__getitem__, dates)
    assert availability(group_of(ann), NOW) == OPEN


def test_later_update_without_status_clears_stale_pause():
    first = extract_text(
        "«مختبر الكم». عن بعد. اوقفنا استقبال الطلبات مؤقتا. يفتح التسجيل يوم 2026-01-10. "
        "تبدأ الورشة يوم 2026-02-01 وتنتهي يوم 2026-02-05. للمعلومات: https://guild.example/quantum",
        "LAB-1",
        "2026-01-01T10:00:00+03:00",
        "guild",
    )
    update = extract_text(
        "«مختبر الكم». تم تحديث المنهج ليشمل تمارين Qiskit العملية. للمعلومات: https://guild.example/quantum",
        "LAB-2",
        "2026-01-20T10:00:00+03:00",
        "guild",
    )
    instant = datetime.fromisoformat("2026-01-25T12:00:00+03:00")
    group = group_of(first, update, instant=instant)
    assert availability(group, instant) == ("unknown", None, None)
    assert "Qiskit" in (details(group, instant).description or "")


def test_same_link_groups_and_newer_closure_wins():
    opened = extract_text(
        "«مختبر السحابة». التسجيل مفتوح. عن بعد. للتقديم: https://x.org/lab",
        "CLOUD-1",
        "2026-10-01T10:00:00+03:00",
        "guild",
    )
    closed = extract_text(
        "«مختبر السحابة». التسجيل مغلق. للتقديم: https://x.org/lab",
        "CLOUD-2",
        "2026-10-05T10:00:00+03:00",
        "guild",
    )
    groups = resolve_groups([opened, closed], NOW)
    assert len(groups) == 1
    assert availability(groups[0], NOW)[1] == "registration_unavailable"
