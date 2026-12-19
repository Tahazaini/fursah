from collections import Counter
from datetime import datetime
import json
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from app import main, search
from app.cards import quote_in_sources
from app.data import OpportunityRepository, Snapshot
from app.grouping import Opportunity, resolve_groups
from app.infrastructure.errors import ErrorCode, FursahError
from app.main import app
from app.schemas import DiscoveryRequest
from conftest import (
    DEFAULT_NOW as NOW,
    answer_reply,
    api_request,
    chat_response,
    extract_text,
    group_of,
    interpret_reading,
    make_announcement,
    make_request,
)
from model_fakes import discover_with_mock, fake_readings, match_catalog_ids
from ranking_helpers import assess, sample_group
from search_helpers import search_opportunities


def test_temporary_budget_override_and_arabic_paraphrase():
    free = interpret_reading(
        make_request("تحليل البيانات مجاني", constraints={"max_budget_sar": 100}),
        max_budget_sar=0.0,
        topic="تحليل البيانات",
    )
    assert not free.conflict and free.filters.max_budget_sar == 0
    q = make_request("تحليل البيانات بحد 200 ريال", constraints={"max_budget_sar": 100})
    assert interpret_reading(q, max_budget_sar=200.0, topic="تحليل البيانات").conflict
    assert (
        interpret_reading(
            q.model_copy(update={"constraint_resolution": "query"}),
            max_budget_sar=200.0,
            topic="تحليل البيانات",
        ).filters.max_budget_sar
        == 200
    )
    assert q.constraints.max_budget_sar == 100

    para_q = make_request("أرغب في مقدمة في بايثون")
    assert assess(
        sample_group(title="مقدمة في Python"),
        para_q,
        topic="مقدمة في بايثون",
        search_terms=["بايثون", "Python"],
    )


def test_closed_registrations_are_counted_and_a_missing_store_is_unready(tmp_path):
    q = make_request("إدارة مشروع صغير في مكة المكرمة")
    records = main.repository.snapshot(NOW).groups
    rejections: Counter[str] = Counter()
    crit = interpret_reading(q, cities=["مكة المكرمة"], topic="إدارة مشروع صغير")
    search_opportunities(q, crit, records, NOW, rejections)
    assert rejections["registration_unavailable"] > 0
    assert not OpportunityRepository(tmp_path).is_ready()


@pytest.mark.parametrize(
    ("failure", "status", "code"),
    [
        (ErrorCode.MODEL, 503, "FURSAH_MODEL_ERROR"),
        (ErrorCode.INVALID_MODEL_OUTPUT, 502, "FURSAH_INVALID_MODEL_OUTPUT"),
    ],
)
def test_a_model_failure_is_an_error_answer(failure, status, code, monkeypatch):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)

    async def bad(*args, **kwargs):
        raise FursahError(failure)

    with patch("app.agent._ask", bad):
        res = api_request(
            "POST",
            "/api/v1/discover",
            json=make_request("إدارة مشروع صغير في مكة المكرمة", request_id="test").model_dump(mode="json"),
        )
    assert res.status_code == status
    assert res.json()["error_code"] == code and res.json()["status"] == "error"


def test_the_models_matched_title_is_returned_and_its_source_ids_are_traced(tmp_path, monkeypatch, memory_tracer):
    chosen_title = None

    def select_matched_title(req):
        nonlocal chosen_title
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        matches = match_catalog_ids(user["catalog"], ["تحليل البيانات"])
        assert len(matches) >= 2
        chosen_id = matches[1]
        chosen_title = user["catalog"][chosen_id - 1].split(". ", 1)[1].split(" — ", 1)[0]
        return chat_response(answer_reply(topic="تحليل البيانات", matched_title_ids=[chosen_id]))

    res = discover_with_mock(monkeypatch, tmp_path, select_matched_title, "تحليل البيانات")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok" and all(c["title"] == chosen_title for c in data["recommendations"])
    (check,) = [s for s in memory_tracer.get_finished_spans() if s.name == "validate_evidence"]
    shown = [source for card in data["recommendations"] for source in card["source_ids"]]
    assert list(check.attributes["source_ids"]) == shown


def test_an_out_of_range_title_id_from_the_model_is_rejected(tmp_path, monkeypatch):
    seen_models = []

    def out_of_range(req):
        body = json.loads(req.content)
        seen_models.append(body["model"])
        user = json.loads(body["messages"][1]["content"])
        return chat_response(answer_reply(topic="تحليل البيانات", matched_title_ids=[len(user["catalog"]) + 5]))

    res = discover_with_mock(monkeypatch, tmp_path, out_of_range, "تحليل البيانات")
    assert res.status_code == 502
    assert res.json()["status"] == "error" and res.json()["error_code"] == "FURSAH_INVALID_MODEL_OUTPUT"
    assert seen_models == ["primary/model:free"]


def test_a_fabricated_quote_is_rejected_when_the_search_answers_without_the_model(monkeypatch, memory_tracer):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    fake_readings(monkeypatch, {"ورشة": {"opportunity_types": ["workshop"]}})
    original = search.finalize_recommendations
    monkeypatch.setattr(
        search,
        "finalize_recommendations",
        lambda *a, **k: [c.model_copy(update={"title": "a title no source contains"}) for c in original(*a, **k)],
    )
    res = api_request("POST", "/api/v1/discover", json={"query": "ورشة", "profile": {}, "constraints": {}})
    assert (res.status_code, res.json()["error_code"]) == (503, "FURSAH_VALIDATION_ERROR")
    (check,) = [s for s in memory_tracer.get_finished_spans() if s.name == "validate_evidence"]
    assert "source_ids" in check.attributes and list(check.attributes["source_ids"]) == []


def test_abstain_and_unrelated_blocked_candidates(tmp_path, monkeypatch):
    deps = main
    monkeypatch.setattr(deps.settings, "evaluation_time", NOW)
    fake_readings(monkeypatch, {"غوص في الشعاب المرجانية": {"topic": "غوص في الشعاب المرجانية"}})
    assert (
        api_request(
            "POST", "/api/v1/discover", json={"query": "غوص في الشعاب المرجانية", "profile": {}, "constraints": {}}
        ).json()["status"]
        == "no_match"
    )

    ann_el = make_announcement(
        "«ورشة خزف وفخار» من تنظيم مركز الفنون. عن بعد ومجانية. التسجيل مفتوح. لا توجد شروط.", sid="S-EL"
    )
    ann_bl = make_announcement(
        "«دورة تطوير تطبيقات كوبرنيتيس» من تنظيم أكاديمية السحابة. عن بعد ومجانية. التسجيل مفتوح. معرفة Docker مطلوبة.",
        sid="S-BL",
    )
    groups = {g.opportunity_id: g for g in resolve_groups([ann_el, ann_bl], NOW)}
    monkeypatch.setattr(deps.repository, "snapshot", lambda instant: Snapshot(0, groups))
    calls = 0

    def handler(req):
        nonlocal calls
        calls += 1
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        matched = [i for i, line in enumerate(user["catalog"], start=1) if "كوبرنيتيس" in line]
        return chat_response(answer_reply(topic="تطوير تطبيقات كوبرنيتيس", matched_title_ids=matched))

    res = discover_with_mock(monkeypatch, tmp_path, handler, "تطوير تطبيقات كوبرنيتيس")
    assert res.status_code == 200
    assert res.json()["status"] == "needs_info" and res.json()["missing_fields"] == ["profile.skills"]
    assert calls == 1


def test_card_then_expired_drawer(tmp_path, monkeypatch):
    settings = main.settings
    t1 = datetime.fromisoformat("2026-10-27T23:59:59+03:00")
    t2 = datetime.fromisoformat("2026-10-28T00:00:01+03:00")
    with TestClient(app) as api:
        monkeypatch.setattr(settings, "evaluation_time", t1)
        fake_readings(monkeypatch, {"تحليل البيانات": {"topic": "تحليل البيانات"}})
        payload = {"query": "تحليل البيانات", "constraints": {"delivery_modes": ["in_person"]}, "profile": {}}
        card = next(
            c
            for c in api.post("/api/v1/discover", json=payload).json()["recommendations"]
            if "SRC-0873" in c["source_ids"]
        )
        assert card["application_status"] == "open"

        monkeypatch.setattr(settings, "evaluation_time", t2)
        fake_readings(monkeypatch, {"تحليل البيانات": {"topic": "تحليل البيانات"}})
        detail = api.get("/api/v1/opportunities/" + card["opportunity_id"]).json()
        assert detail["application_status"] == "closed" and detail["evidence_version"] == card["evidence_version"]
        assert any("انتهت مهلة" in w for w in detail["data_warnings"])
        assert card["opportunity_id"] not in [
            r["opportunity_id"] for r in api.post("/api/v1/discover", json=payload).json()["recommendations"]
        ]


def test_evidence_quotes_must_match_verbatim():
    marine = group_of(extract_text("Title: Marine Biology Workshop\nFormat: Online."))
    assert quote_in_sources("Marine Biology", marine)
    assert not quote_in_sources("marine biology", marine)

    arabic = group_of(extract_text("تعلّم الفلك   للمبتدئين"))
    assert quote_in_sources("تعلّم الفلك", arabic)
    assert not quote_in_sources("تعلم الفلك", arabic)
    assert not quote_in_sources("الفلك للمبتدئين", arabic)


def test_false_model_reason_does_not_replace_verified_fee_reason():
    title = "تحليل البيانات"
    group = Opportunity(
        "paid",
        "v1",
        {
            "title": title,
            "registration_status": "open",
            "mandatory_requirements": [],
            "delivery_mode": "online",
            "remote_participation_allowed": True,
            "fee_sar": 50,
        },
        ["source-a"],
        [],
    )
    request = DiscoveryRequest(query=title, profile={}, constraints={}, request_id="audit")
    result = search_opportunities(request, interpret_reading(request, topic=title), {"paid": group}, NOW)
    assert "50" in result.recommendations[0].reason


def test_the_validate_evidence_span_lists_only_the_sources_of_the_three_recommendations_shown(
    tmp_path, monkeypatch, memory_tracer
):
    def match_many_titles(req):
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        matched = match_catalog_ids(user["catalog"], ["تحليل البيانات"])
        assert len(matched) > 3
        return chat_response(answer_reply(topic="تحليل البيانات", matched_title_ids=matched))

    res = discover_with_mock(monkeypatch, tmp_path, match_many_titles, "تحليل البيانات")
    assert res.status_code == 200
    shown = [source for card in res.json()["recommendations"] for source in card["source_ids"]]
    assert len(res.json()["recommendations"]) == 3
    (check,) = [s for s in memory_tracer.get_finished_spans() if s.name == "validate_evidence"]
    assert list(check.attributes["source_ids"]) == shown


def test_a_base_city_missing_from_the_catalog_is_known_to_the_trace_filters(tmp_path, monkeypatch, memory_tracer):
    monkeypatch.setattr(main, "catalog_cities", lambda directory: ["الرياض"])
    fake_readings(monkeypatch, {"ورشة في مكة": {"opportunity_types": ["workshop"]}})
    api_request(
        "POST",
        "/api/v1/discover",
        json={"query": "ورشة في مكة", "profile": {}, "constraints": {"location_preference": ["مكة"]}},
    )
    (search_span,) = [s for s in memory_tracer.get_finished_spans() if s.name == "search_opportunities"]
    assert json.loads(search_span.attributes["input.value"])["location_preference"] == ["مكة"]
