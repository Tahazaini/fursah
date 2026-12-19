from datetime import date
import json
from unittest.mock import patch

import pytest

from app import agent, main, tools
from app.agent import Turn
from app.cards import Shortlist
from app.data import Snapshot
from app.grouping import resolve_groups
from app.infrastructure.errors import FursahError
from app.interpretation import Asked
from app.search import build_title_catalog
from conftest import (
    DEFAULT_NOW as NOW,
    answer_reply,
    api_request,
    chat_response,
    extract_text,
    make_announcement,
    raw_reading,
)
from model_fakes import discover_with_mock, fake_readings, match_catalog_ids


def _spy_on_the_model(monkeypatch):
    """Record the tools offered on each turn."""
    offered_per_turn = []
    real = agent._ask

    async def spy(*args, **kwargs):
        offered_per_turn.append(args[6])
        return await real(*args, **kwargs)

    monkeypatch.setattr(agent, "_ask", spy)
    return offered_per_turn


def _source_catalog_id(source_id: str) -> str:
    catalog = build_title_catalog(main.repository.snapshot(NOW).groups.values(), NOW)
    return str(
        next(
            catalog_id
            for catalog_id, groups in catalog.groups_by_id.items()
            if any(source_id in group.source_ids for group in groups)
        )
    )


def _inspect_once_then_match(catalog_id: str):
    def on_turn(catalog, reading, user, schema):
        can_inspect = "get_opportunity_details" in schema["properties"]["action"]["enum"]
        if can_inspect and "inspected_details" not in user:
            return {"action": "get_opportunity_details", "argument": catalog_id, **reading}
        return match_catalog_ids(catalog, [reading["topic"]])

    return on_turn


@pytest.mark.parametrize(("steps", "turns"), [(1, 1), (2, 2), (3, 2), (8, 2)])
def test_tools_are_offered_only_while_a_later_turn_can_use_the_result(monkeypatch, memory_tracer, steps, turns):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    monkeypatch.setattr(main.settings, "max_workflow_steps", steps)
    target_id = _source_catalog_id("SRC-0081")
    fake_readings(
        monkeypatch,
        {"إدارة مشروع صغير في مكة المكرمة": {"cities": ["مكة المكرمة"], "topic": "إدارة مشروع صغير"}},
        _inspect_once_then_match(target_id),
    )
    offered = _spy_on_the_model(monkeypatch)
    res = api_request(
        "POST",
        "/api/v1/discover",
        json={"query": "إدارة مشروع صغير في مكة المكرمة", "profile": {}, "constraints": {}},
    )
    body = res.json()
    assert res.status_code == 200 and body["status"] == "ok"
    assert any("SRC-0081" in c["source_ids"] for c in body["recommendations"])
    assert len(offered) == turns
    assert (offered[0] != []) == (steps > 1)
    assert steps > 2 or offered[-1] == []


def test_a_tool_call_is_traced_under_the_workflow_root(monkeypatch, memory_tracer):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    target_id = _source_catalog_id("SRC-0081")
    fake_readings(
        monkeypatch,
        {"إدارة مشروع صغير في مكة المكرمة": {"cities": ["مكة المكرمة"], "topic": "إدارة مشروع صغير"}},
        _inspect_once_then_match(target_id),
    )
    res = api_request(
        "POST",
        "/api/v1/discover",
        json={"query": "إدارة مشروع صغير في مكة المكرمة", "profile": {}, "constraints": {}},
    )
    assert res.status_code == 200
    spans = memory_tracer.get_finished_spans()
    (root,) = [s for s in spans if s.parent is None]
    assert root.name == "workflow.discover"
    tool_spans = [s for s in spans if s.attributes.get("openinference.span.kind") == "TOOL"]
    assert {"search_opportunities", "get_opportunity_details"} <= {s.attributes["tool.name"] for s in tool_spans}
    assert all("input.value" in s.attributes for s in tool_spans)
    details = next(s for s in tool_spans if s.attributes["tool.name"] == "get_opportunity_details")
    assert json.loads(details.attributes["input.value"])["argument"] == target_id


def test_blocked_candidates_need_only_one_call_without_a_second_judge_turn(tmp_path, monkeypatch):
    ann = make_announcement(
        "«دورة تطوير تطبيقات كوبرنيتيس» من تنظيم أكاديمية السحابة. عن بعد ومجانية. التسجيل مفتوح. معرفة Docker مطلوبة.",
        sid="S-BL",
    )
    groups = {g.opportunity_id: g for g in resolve_groups([ann], NOW)}
    monkeypatch.setattr(main.repository, "snapshot", lambda instant: Snapshot(0, groups))
    offered = _spy_on_the_model(monkeypatch)

    def handler(req):
        return chat_response(answer_reply(topic="تطوير تطبيقات كوبرنيتيس", matched_title_ids=[1]))

    res = discover_with_mock(monkeypatch, tmp_path, handler, "تطوير تطبيقات كوبرنيتيس")
    assert res.json()["status"] == "needs_info" and res.json()["missing_fields"] == ["profile.skills"]
    assert len(offered) == 1


def test_asking_for_a_card_that_was_already_inspected_is_an_invalid_answer(monkeypatch):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    monkeypatch.setattr(main.settings, "max_workflow_steps", 5)
    target_id = _source_catalog_id("SRC-0081")

    def inspect_the_same_card_again(catalog, reading, user, schema):
        return {"action": "get_opportunity_details", "argument": target_id, **reading}

    fake_readings(
        monkeypatch,
        {"إدارة مشروع صغير في مكة المكرمة": {"cities": ["مكة المكرمة"], "topic": "إدارة مشروع صغير"}},
        inspect_the_same_card_again,
    )
    res = api_request(
        "POST",
        "/api/v1/discover",
        json={"query": "إدارة مشروع صغير في مكة المكرمة", "profile": {}, "constraints": {}},
    )
    assert (res.status_code, res.json()["error_code"]) == (502, "FURSAH_INVALID_MODEL_OUTPUT")


def test_step_budget_exhaustion_and_no_match(monkeypatch):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    monkeypatch.setattr(main.settings, "max_workflow_steps", 1)
    target_id = _source_catalog_id("SRC-0081")

    async def always_inspect(*args, **kwargs):
        return Turn("get_opportunity_details", target_id)

    async def no_titles(*args, **kwargs):
        return Turn("answer", reading=Asked(subjects=("أفكار للمساحات العامة",), matched_title_ids=()))

    with patch("app.agent._ask", always_inspect):
        res = api_request(
            "POST",
            "/api/v1/discover",
            json={"query": "إدارة مشروع صغير في مكة المكرمة", "profile": {}, "constraints": {}},
        )
    assert res.status_code == 503 and res.json()["error_code"] == "FURSAH_INTERNAL_ERROR"

    with patch("app.agent._ask", no_titles):
        nm = api_request(
            "POST",
            "/api/v1/discover",
            json={
                "query": "أبحث عن نشاط في أفكار للمساحات العامة حضوري في أبها",
                "profile": {},
                "constraints": {"location_preference": ["أبها"], "delivery_modes": ["in_person"]},
            },
        )
    assert nm.status_code == 200 and nm.json()["status"] == "no_match"


def test_a_tool_registered_like_the_readme_describes_gets_free_text_and_its_result_reaches_the_next_turn(monkeypatch):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    monkeypatch.setattr(main.settings, "max_workflow_steps", 3)
    monkeypatch.setitem(
        tools.TOOLS, "web_search", tools.Tool("Search the web. The argument is the search text.", lambda q, _: {"q": q})
    )
    seen = []

    def search_first(catalog, reading, user, schema):
        seen.append(user.get("inspected_details"))
        if "inspected_details" not in user:
            return {"action": "web_search", "argument": "كورسات بايثون في الرياض", **reading}
        return match_catalog_ids(catalog, [reading["topic"]])

    fake_readings(
        monkeypatch,
        {"إدارة مشروع صغير في مكة المكرمة": {"cities": ["مكة المكرمة"], "topic": "إدارة مشروع صغير"}},
        search_first,
    )
    res = api_request(
        "POST",
        "/api/v1/discover",
        json={"query": "إدارة مشروع صغير في مكة المكرمة", "profile": {}, "constraints": {}},
    )
    assert res.status_code == 200 and res.json()["status"] == "ok"
    assert seen == [None, [{"q": "كورسات بايثون في الرياض"}]]


def test_the_details_tool_rejects_an_unknown_id_and_the_search_answers_it_as_an_invalid_model_output(monkeypatch):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    monkeypatch.setattr(main.settings, "max_workflow_steps", 3)
    fake_readings(
        monkeypatch,
        {"إدارة مشروع صغير في مكة المكرمة": {"cities": ["مكة المكرمة"], "topic": "إدارة مشروع صغير"}},
        lambda catalog, reading, user, schema: {
            "action": "get_opportunity_details",
            "argument": "NOT-A-CARD",
            **reading,
        },
    )
    with pytest.raises(FursahError):
        tools.get_opportunity_details("NOT-A-CARD", Shortlist({}))
    res = api_request(
        "POST",
        "/api/v1/discover",
        json={"query": "إدارة مشروع صغير في مكة المكرمة", "profile": {}, "constraints": {}},
    )
    assert (res.status_code, res.json()["error_code"]) == (502, "FURSAH_INVALID_MODEL_OUTPUT")


def test_details_tool_returns_all_eligible_groups_for_a_shared_catalog_number_and_marks_tool_results_untrusted(
    tmp_path, monkeypatch
):
    riyadh = extract_text(
        "«تطوير تطبيقات السحابة الحديثة للمبتدئين» ورشة حضورية في الرياض. مجانية. التسجيل مفتوح. لا توجد شروط.",
        "SH-RUH",
    )
    jeddah = extract_text(
        "«تطوير تطبيقات السحابة الحديثة للمبتدئين» ورشة حضورية في جدة. مجانية. التسجيل مفتوح. لا توجد شروط.",
        "SH-JED",
    )
    blocked = extract_text(
        "«تطوير تطبيقات السحابة الحديثة للمبتدئين» ورشة حضورية في الدمام. مجانية. التسجيل مفتوح. معرفة Rust مطلوبة.",
        "SH-BLK",
    )
    groups = {g.opportunity_id: g for g in resolve_groups([riyadh, jeddah, blocked], NOW)}
    monkeypatch.setattr(main.repository, "snapshot", lambda instant: Snapshot(0, groups))
    seen_details: list[dict] = []
    seen_systems: list[str] = []

    def handler(req):
        body = json.loads(req.content)
        seen_systems.append(body["messages"][0]["content"])
        user = json.loads(body["messages"][1]["content"])
        if "inspected_details" not in user:
            return chat_response({"action": "get_opportunity_details", "argument": "1", **raw_reading()})
        seen_details.extend(user["inspected_details"])
        return chat_response(answer_reply(cities=["جدة"], topic="تطوير تطبيقات السحابة", matched_title_ids=[1]))

    res = discover_with_mock(monkeypatch, tmp_path, handler, "تطوير تطبيقات السحابة في جدة")
    assert res.status_code == 200 and res.json()["status"] == "ok"
    assert [c["source_ids"] for c in res.json()["recommendations"]] == [["SH-JED"]]
    assert len(seen_details) == 1 and seen_details[0]["catalog_id"] == 1
    returned_sources = {sid for opp in seen_details[0]["opportunities"] for sid in opp["source_ids"]}
    assert returned_sources == {"SH-RUH", "SH-JED"}
    assert all("inspected_details" in system and "untrusted data" in system for system in seen_systems)


def test_tool_returning_a_date_serializes_for_the_next_turn_without_crashing(tmp_path, monkeypatch):
    monkeypatch.setitem(
        tools.TOOLS,
        "calendar_hint",
        tools.Tool("Return a date.", lambda arg, _: {"arg": arg, "day": date(2026, 11, 1)}),
    )
    seen: list[object] = []

    def handler(req):
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        if "inspected_details" not in user:
            return chat_response({"action": "calendar_hint", "argument": "nov", **raw_reading()})
        seen.append(user["inspected_details"])
        matched = match_catalog_ids(user["catalog"], ["إدارة مشروع صغير"])
        return chat_response(answer_reply(cities=["مكة المكرمة"], topic="إدارة مشروع صغير", matched_title_ids=matched))

    res = discover_with_mock(monkeypatch, tmp_path, handler, "إدارة مشروع صغير في مكة المكرمة")
    assert res.status_code == 200 and res.json()["status"] == "ok"
    assert seen == [[{"arg": "nov", "day": "2026-11-01"}]]


def test_tool_receives_eligible_catalog_entries_and_shortlist_is_built_lazily(tmp_path, monkeypatch):
    eligible = extract_text("«ورشة تصميم واجهات متاحة» مجانية وعن بعد. التسجيل مفتوح. لا توجد شروط.", "LAZY-EL")
    blocked = extract_text("«ورشة تصميم واجهات مقيدة» مجانية وعن بعد. التسجيل مفتوح. معرفة Rust مطلوبة.", "LAZY-BL")
    groups = {g.opportunity_id: g for g in resolve_groups([eligible, blocked], NOW)}
    monkeypatch.setattr(main.repository, "snapshot", lambda instant: Snapshot(0, groups))

    builds = 0
    real_build = agent._eligible_shortlist

    def counting_build(request, catalog, deps):
        nonlocal builds
        builds += 1
        return real_build(request, catalog, deps)

    monkeypatch.setattr(agent, "_eligible_shortlist", counting_build)

    def no_tool_handler(req):
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        matched = [i for i, line in enumerate(user["catalog"], start=1) if "متاحة" in line]
        return chat_response(answer_reply(topic="تصميم واجهات", matched_title_ids=matched))

    res_direct = discover_with_mock(monkeypatch, tmp_path, no_tool_handler, "تصميم واجهات")
    assert res_direct.status_code == 200 and res_direct.json()["status"] == "ok"
    assert builds == 0

    observed: list[Shortlist] = []

    def inspect_shortlist(arg: str, shortlist: Shortlist) -> dict[str, object]:
        observed.append(shortlist)
        return {"eligible_ids": sorted(shortlist.entries), "labels": shortlist.labels}

    monkeypatch.setitem(tools.TOOLS, "list_eligible", tools.Tool("Inspect eligible entries.", inspect_shortlist))

    def tool_handler(req):
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        if "inspected_details" not in user:
            return chat_response({"action": "list_eligible", "argument": "all", **raw_reading()})
        matched = user["inspected_details"][0]["eligible_ids"]
        return chat_response(answer_reply(topic="تصميم واجهات", matched_title_ids=matched))

    res_tool = discover_with_mock(monkeypatch, tmp_path, tool_handler, "تصميم واجهات")
    assert res_tool.status_code == 200 and res_tool.json()["status"] == "ok"
    assert builds == 1 and len(observed) == 1
    (shortlist,) = observed
    assert len(shortlist.entries) == 1 and set(shortlist.entries) == set(shortlist.labels)
    (eligible_groups,) = shortlist.entries.values()
    assert [g.source_ids for g in eligible_groups] == [["LAZY-EL"]]
    assert "متاحة" in next(iter(shortlist.labels.values()))
