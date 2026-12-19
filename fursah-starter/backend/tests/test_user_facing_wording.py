import re

import pytest

from conftest import answer_reply, chat_response
from model_fakes import discover_with_mock


@pytest.mark.parametrize(
    ("constraints", "awkward"),
    [
        ({"max_budget_sar": 100}, r"\d\.0(?!\d)"),
        ({"max_budget_sar": -0.0}, r"-0"),
        ({"max_duration_days": 1}, r"(?<!\d)1 أيام"),
    ],
)
def test_amounts_and_durations_read_naturally_in_filters_and_reasons(tmp_path, monkeypatch, constraints, awkward):
    body = discover_with_mock(
        monkeypatch, tmp_path, lambda req: chat_response(answer_reply()), "ورشة", constraints=constraints
    ).json()
    assert body["status"] == "ok" and body["recommendations"]
    shown = [*body["interpreted_filters"], *(card["reason"] for card in body["recommendations"])]
    assert [text for text in shown if re.search(awkward, text)] == []


def test_every_fact_a_source_can_dispute_has_a_name_a_user_can_read():
    from prepare.announcement_reading import FIELD_KEYS
    from app.grouping import _NOT_FACTS
    from app.text import FACT_LABELS

    assert {*FIELD_KEYS, "date_interval"} - _NOT_FACTS == set(FACT_LABELS)


@pytest.mark.parametrize(
    ("value", "shown"),
    [(100.0, "100"), (-0.0, "0"), (99.5, "99.5"), (1250.75, "1250.75"), (99.999, "100"), (0, "0")],
)
def test_an_amount_is_written_as_a_person_writes_it(value, shown):
    from app.text import amount

    assert amount(value) == shown


@pytest.mark.parametrize(
    ("count", "shown"),
    [
        (1, "يوم واحد"),
        (2, "يومان"),
        (3, "3 أيام"),
        (10, "10 أيام"),
        (11, "11 يومًا"),
        (30, "30 يومًا"),
        (100, "100 يوم"),
        (103, "103 أيام"),
    ],
)
def test_a_day_count_agrees_with_its_number(count, shown):
    from app.text import day_count

    assert day_count(count) == shown
