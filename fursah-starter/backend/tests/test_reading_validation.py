from datetime import date, datetime

import pytest

from app import reading as rr
from app.availability import RIYADH
from app.interpretation import resolve_interpretation
from conftest import DEFAULT_CITIES as CITIES, chat_response, make_request, raw_reading
from model_fakes import discover_with_mock, discover_with_reading, match_titles_containing
from search_helpers import resolve_query


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"unexpected": 1},
        {"available_from": "2026-13-40"},
        {"available_from": "next month"},
        {"available_from": ""},
        {"available_from": "2026-11-20", "available_to": "2026-11-10"},
        {"clarify": {"reason": "contradiction", "quote": "x"}},
        {"max_budget_sar": -1},
        {"max_budget_sar": True},
        {"max_duration_days": 0},
        {"max_duration_days": -3},
        {"max_duration_days": 1.5},
        {"max_duration_days": True},
        {"cities": ["Atlantis"]},
    ],
)
def test_validation_rejects_malformed_readings(bad_payload):
    with pytest.raises(Exception):
        rr.RequestReading.model_validate(raw_reading(**bad_payload), context={"cities": CITIES})


def test_calendar_prompt_riyadh_dates():
    d1 = datetime.fromisoformat("2026-10-18T12:00:00+03:00").astimezone(RIYADH).date()
    assert d1 == date(2026, 10, 18)
    p1 = rr.prompt(d1)
    for span in (
        "2026-10-18..2026-10-24",
        "2026-10-25..2026-10-31",
        "2026-10-01..2026-10-31",
        "2026-11-01..2026-11-30",
    ):
        assert span in p1

    d2 = datetime.fromisoformat("2026-10-31T22:00:00+00:00").astimezone(RIYADH).date()
    assert d2 == date(2026, 11, 1)
    p2 = rr.prompt(d2)
    for span in (
        "2026-11-01..2026-11-07",
        "2026-11-08..2026-11-14",
        "2026-11-01..2026-11-30",
        "2026-12-01..2026-12-31",
    ):
        assert span in p2


def test_clarify_grounding():
    query = "ورشة قريبة مني"
    raw = raw_reading(clarify={"reason": "their_location", "quote": "not in query"})
    qv = rr.ground(rr.RequestReading.model_validate(raw, context={"cities": CITIES}), query)
    assert not resolve_interpretation(make_request(query), qv).clarification

    for query, quote in (("US policy workshops", "us"), ("ورشة احمد", "أحمد")):
        assert not resolve_query(query, clarify={"reason": "which_opportunity", "quote": quote}).clarification
    for quote in ("US", "US  policy"):
        assert (
            resolve_query("US policy workshops", clarify={"reason": "which_opportunity", "quote": quote}).clarification
            == rr.CLARIFY_QUESTIONS["which_opportunity"]
        )
    for query, quote in (
        ("دورة حوالي 100 ريال", "حوالي 100 ريال"),
        ("course under $50", "$50"),
        ("ورشة ليست في الرياض", "ليست في الرياض"),
    ):
        assert (
            resolve_query(query, clarify={"reason": "unsupported", "quote": quote}).clarification
            == (rr.CLARIFY_QUESTIONS["unsupported"])
        )


def test_grounding_keeps_unsupported_reason_when_quote_is_in_request():
    for query, quote, extra in (
        ("فرص تدريب لطلاب الثانوي", "لطلاب الثانوي", {}),
        (
            "دورة بايثون لطلاب الثانوي",
            "لطلاب الثانوي",
            {"opportunity_types": ["course"], "topic": "بايثون", "search_terms": ["بايثون", "Python"]},
        ),
    ):
        kept = rr.ground(
            rr.RequestReading.model_validate(
                raw_reading(clarify={"reason": "unsupported", "quote": quote}, **extra),
                context={"cities": CITIES},
            ),
            query,
        )
        assert kept.clarify_reason == "unsupported"
        assert kept.question == rr.CLARIFY_QUESTIONS["unsupported"]
        assert resolve_interpretation(make_request(query), kept).clarification == rr.CLARIFY_QUESTIONS["unsupported"]

    dropped = rr.ground(
        rr.RequestReading.model_validate(
            raw_reading(clarify={"reason": "unsupported", "quote": "للجامعيين"}),
            context={"cities": CITIES},
        ),
        "فرص تدريب لطلاب الثانوي",
    )
    assert dropped.clarify_reason == ""
    assert dropped.question == ""


def test_a_greeting_gets_the_not_a_search_reply_even_with_a_saved_city(tmp_path, monkeypatch):
    res = discover_with_reading(
        monkeypatch,
        tmp_path,
        "مرحبا",
        raw_reading(clarify={"reason": "not_a_search", "quote": "مرحبا"}),
        profile={"interests": [], "skills": None, "city": "جدة"},
        constraints={"location_preference": ["جدة"]},
    )
    body = res.json()
    assert res.status_code == 200 and body["status"] == "needs_info" and not body["recommendations"]
    assert body["missing_fields"] == ["query"]
    assert body["message"] == "أبحث لك عن الفرص فقط. اكتب ما تبحث عنه، مثل: أبي دورة في تحليل البيانات."


def test_clarify_dates_and_location_only_cancelled_by_saved_data(tmp_path, monkeypatch):
    dates_q = "Workshops after my exams"
    res = discover_with_reading(
        monkeypatch,
        tmp_path,
        dates_q,
        raw_reading(
            opportunity_types=["workshop"],
            clarify={"reason": "their_own_dates", "quote": "after my exams"},
        ),
    )
    assert res.status_code == 200 and res.json()["status"] == "needs_info"
    assert (
        res.json()["missing_fields"] == ["query"] and res.json()["message"] == rr.CLARIFY_QUESTIONS["their_own_dates"]
    )

    q_dates = (
        "Workshops in November after my exams",
        dict(
            opportunity_types=["workshop"],
            available_from="2026-11-01",
            clarify={"reason": "their_own_dates", "quote": "after my exams"},
        ),
    )
    assert resolve_query(q_dates[0], **q_dates[1]).clarification == rr.CLARIFY_QUESTIONS["their_own_dates"]
    assert not resolve_query(q_dates[0], constraints={"available_to": "2026-11-30"}, **q_dates[1]).clarification

    q_loc = (
        "Workshops in Riyadh or near me",
        dict(
            opportunity_types=["workshop"],
            cities=[{"name": "الرياض", "quote": "Riyadh"}],
            clarify={"reason": "their_location", "quote": "near me"},
        ),
    )
    assert resolve_query(q_loc[0], **q_loc[1]).clarification == rr.CLARIFY_QUESTIONS["their_location"]
    assert not resolve_query(q_loc[0], profile={"city": "جدة"}, **q_loc[1]).clarification
    assert not resolve_query(q_loc[0], constraints={"location_preference": ["الرياض"]}, **q_loc[1]).clarification


def test_every_list_in_the_reading_schema_is_bounded():
    """Unbounded lists let a model repeat one value until it runs out of tokens."""
    from app.reading import request_reading_schema

    schema = request_reading_schema(("الرياض", "جدة"))
    arrays = {name: spec for name, spec in schema["properties"].items() if spec.get("type") == "array"}
    assert arrays
    for name, spec in arrays.items():
        assert spec.get("maxItems"), name


def test_clarify_is_one_nullable_object_in_the_reading_schema():
    from app.reading import request_reading_schema

    clarify = request_reading_schema(("الرياض",))["properties"]["clarify"]
    assert clarify["type"] == ["object", "null"] and set(clarify["properties"]) == {"reason", "quote"}


@pytest.mark.parametrize(
    ("reason", "query", "quote", "kept"),
    [
        ("their_location", "إدارة مشروع صغير قريب مني", "قريب مني", True),
        ("their_own_dates", "إدارة مشروع صغير بعد إجازتي", "بعد إجازتي", True),
        ("not_a_search", "مرحبا إدارة مشروع صغير", "مرحبا إدارة مشروع صغير", False),
        ("unsupported", "إدارة مشروع صغير لطلاب الثانوي", "لطلاب الثانوي", False),
        ("which_opportunity", "تلك الورشة في إدارة مشروع صغير", "تلك الورشة", False),
    ],
)
def test_grounding_keeps_subject_only_for_clarifications_saved_data_can_answer(reason, query, quote, kept):
    reading = rr.RequestReading.model_validate(
        raw_reading(
            topic="إدارة مشروع صغير",
            search_terms=["إدارة مشروع صغير", "small business management"],
            clarify={"reason": reason, "quote": quote},
        ),
        context={"cities": CITIES},
    )
    asked = rr.ground(reading, query)
    assert asked.clarify_reason == reason
    assert bool(asked.subjects) is kept


def test_discover_with_location_clarify_and_subject_uses_profile_city_and_recommends_cards(tmp_path, monkeypatch):
    import json

    query = "إدارة مشروع صغير قريب مني"
    reading = raw_reading(
        topic="إدارة مشروع صغير",
        search_terms=["إدارة مشروع صغير", "small business management"],
        clarify={"reason": "their_location", "quote": "قريب مني"},
    )
    match = match_titles_containing("إدارة مشروع صغير")

    def handler(req):
        body = json.loads(req.content)
        user = json.loads(body["messages"][1]["content"])
        matched = match(user["catalog"], reading, user, body["response_format"]["json_schema"]["schema"])
        return chat_response({"action": "answer", "argument": None, **reading, "matched_title_ids": matched})

    res = discover_with_mock(monkeypatch, tmp_path, handler, query, profile={"city": "مكة المكرمة"})
    body = res.json()
    assert res.status_code == 200 and body["status"] == "ok" and body["recommendations"]
    assert all("إدارة مشروع صغير" in card["title"] for card in body["recommendations"])
    assert "SRC-0081" in body["recommendations"][0]["source_ids"]

    without_city = discover_with_mock(monkeypatch, tmp_path, handler, query)
    assert without_city.status_code == 200 and without_city.json()["status"] == "needs_info"
    assert without_city.json()["message"] == rr.CLARIFY_QUESTIONS["their_location"]
