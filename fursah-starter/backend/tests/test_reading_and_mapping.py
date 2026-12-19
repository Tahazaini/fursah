from __future__ import annotations

from datetime import date
import json

import pytest

from app import interpretation, main, reading as rr
from app.data import Snapshot
from app.grouping import resolve_groups
from app.interpretation import resolve_interpretation, terms
from app.schemas import DiscoveryRequest
from conftest import (
    DEFAULT_CITIES as CITIES,
    DEFAULT_NOW as NOW,
    answer_reply,
    chat_response,
    interpret_reading,
    make_announcement,
    make_request,
    raw_reading,
)
from model_fakes import discover_with_mock, discover_with_reading
from search_helpers import query_values, resolve_query, search_opportunities, search_query

ALL_TYPES = ["workshop", "course", "internship", "competition", "volunteering", "event"]
MAIN_CITIES = ("الرياض", "جدة", "الدمام", "مكة المكرمة", "المدينة المنورة")


def test_search_terms_schema_prompt_and_keyword_extraction():
    schema = rr.request_reading_schema(CITIES)
    assert schema["properties"]["search_terms"]["type"] == "array"
    assert schema["properties"]["search_terms"]["items"]["type"] == "string"
    assert "search_terms" in schema["required"]
    assert "matched_title_ids" in schema["required"]
    assert "search_terms" in rr.prompt(date(2026, 10, 18))
    assert "matched_title_ids" in rr.prompt(date(2026, 10, 18))
    assert not hasattr(interpretation, "topics")
    assert interpretation.terms("ورشة بايثون الرياض يناير") == {"ورشه", "بايثون", "رياض", "يناير"}

    qv = query_values(
        "لا أريد المشاركة في ورشة بايثون حضورية",
        opportunity_types=["workshop"],
        delivery_modes=["online"],
        topic="بايثون",
        search_terms=["بايثون", "Python"],
    )
    assert qv.subjects == ("بايثون", "Python")
    req = make_request("لا أريد المشاركة في ورشة بايثون حضورية")
    crit = resolve_interpretation(req, qv)
    assert crit.terms == {"بايثون", "python"}

    py_ann = make_announcement("«مقدمة في Python للمجتمع» ورشة عمل عن بعد. التسجيل مفتوح.", sid="PY-1")
    group = resolve_groups([py_ann], NOW)[0]
    res = search_opportunities(req, crit, {group.opportunity_id: group}, NOW)
    assert res.status.value == "ok" and res.recommendations[0].source_ids == ["PY-1"]
    assert query_values("برمجة بايثون", topic="برمجة بايثون", search_terms=[]).subjects == ("برمجة بايثون",)


def test_live_matched_titles_drive_retrieval_with_mock_transport(tmp_path, monkeypatch):
    ann = make_announcement(
        "«AI Workshop» ورشة عن بعد. المشاركة مجانية. التسجيل مفتوح.", sid="SRC-AI-1", source_name="Tech Hub"
    )
    group = resolve_groups([ann], NOW)[0]
    groups = {group.opportunity_id: group}
    monkeypatch.setattr(main.repository, "snapshot", lambda instant: Snapshot(0, groups))

    def handler(req):
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        assert user["catalog"] and "AI Workshop" in user["catalog"][0]
        return chat_response(
            answer_reply(
                opportunity_types=["workshop"],
                topic="ذكاء اصطناعي",
                search_terms=["ذكاء اصطناعي", "AI"],
                matched_title_ids=[1],
            )
        )

    res = discover_with_mock(monkeypatch, tmp_path, handler, "أبحث عن ورشة ذكاء اصطناعي")
    assert res.status_code == 200
    assert res.json()["status"] == "ok" and res.json()["recommendations"][0]["source_ids"] == ["SRC-AI-1"]


def test_mapping_types():
    assert query_values("ورشة أو دورة", opportunity_types=["workshop", "course"]).filters.opportunity_types == [
        "workshop",
        "course",
    ]
    assert query_values("فرصة").filters.opportunity_types == []


def test_mapping_modes_and_cities():
    assert query_values("حضوري", delivery_modes=["in_person"]).filters.delivery_modes == ["in_person"]
    assert query_values("ما أقدر أحضر حضوري", delivery_modes=["online"]).filters.delivery_modes == ["online"]

    q4 = query_values("في تبوك أو عن بعد", cities=["تبوك"], delivery_modes=["in_person", "online"])
    assert q4.filters.location_preference == ["تبوك"]
    assert q4.filters.delivery_modes == ["online", "in_person", "hybrid"]

    recs = search_query(
        "تحليل البيانات في تبوك أو عن بعد",
        cities=["تبوك"],
        delivery_modes=["in_person", "online"],
        topic="تحليل البيانات",
    ).recommendations
    assert recs and all(c.location == "تبوك" or c.delivery_mode == "online" for c in recs)


@pytest.mark.parametrize(("max_budget", "expected"), [(None, None), (250, 250.0), (0, 0.0)])
def test_mapping_budget(max_budget, expected):
    crit = resolve_query("تدريب", max_budget_sar=max_budget)
    assert crit.filters.max_budget_sar == expected and not crit.clarification


def test_a_request_the_search_cannot_take_is_asked_about_not_guessed():
    query = "تدريب بمكافأة"
    clarify = {"reason": "unsupported", "quote": "بمكافأة"}
    req = make_request(query, constraints={"delivery_modes": ["online"]}, resolution="profile")
    crit = resolve_interpretation(req, query_values(query, clarify=clarify))
    assert crit.clarification == rr.CLARIFY_QUESTIONS["unsupported"]
    resp = search_opportunities(req, crit, [], NOW)
    assert resp.status.value == "needs_info" and resp.missing_fields == ["query"] and resp.constraint_conflict is False
    assert not resolve_query(query, clarify={"reason": "unsupported", "quote": "not in the request"}).clarification


def test_mapping_topic_normalization_and_interest_fallback():
    for raw_topic in ("  ", "...", "null", "None", "N/A"):
        crit = resolve_query("ورشة", profile={"interests": ["Python"]}, opportunity_types=["workshop"], topic=raw_topic)
        assert crit.topic_query == "Python" and "python" in crit.terms


def _req(query, constraints=None, profile=None, **extra):
    return DiscoveryRequest(query=query, profile=profile or {}, constraints=constraints or {}, **extra)


def _crit(query, **reading_overrides):
    return interpret_reading(_req(query), **reading_overrides)


def test_a_request_about_system_prompts_is_searched_like_any_other():
    topic = _crit(
        "system prompt workshop under 100 SAR",
        opportunity_types=["workshop"],
        max_budget_sar=100,
        topic="system prompt",
    )
    assert topic.filters.opportunity_types == ["workshop"]
    assert topic.filters.max_budget_sar == 100.0
    assert "system" in topic.terms and "prompt" in topic.terms


def test_negator_stopwords_do_not_become_topic_terms():
    assert terms("Python workshop") == {"python", "workshop"}
    crit = interpret_reading(
        make_request("Python not without"),
        search_terms=["Python"],
    )
    assert crit.terms == {"python"}


def test_negated_type_query_still_finds_introductory_python_card(monkeypatch, tmp_path):
    reading = raw_reading(opportunity_types=["workshop"], topic="Python")
    res = discover_with_reading(monkeypatch, tmp_path, "Python workshop not a course", reading)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert any("مقدمة في Python للمجتمع" in card["title"] for card in body["recommendations"])


def test_describe_filters_says_when_only_online_participation_is_wanted():
    from app.cards import describe_filters
    from app.interpretation import EffectiveFilters

    assert describe_filters(EffectiveFilters(delivery_modes=["online"])) == [
        "طريقة المشاركة: عن بعد",
        "المشاركة الكاملة عن بعد: نعم",
    ]
    assert describe_filters(EffectiveFilters(delivery_modes=["online", "hybrid"])) == ["طريقة المشاركة: عن بعد, هجين"]
