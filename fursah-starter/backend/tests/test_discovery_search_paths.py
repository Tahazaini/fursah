import asyncio
from datetime import datetime
import json

import httpx

from app import main
from app.data import Snapshot
from app.grouping import resolve_groups
from app.main import app
from conftest import answer_reply, chat_response, extract_text
from model_fakes import fake_chat, fake_readings, match_titles_containing

NOW = datetime.fromisoformat("2026-10-18T12:00:00+03:00")
AR_APPS = "«ورشة تصميم تطبيقات» مجانية وعن بعد. التسجيل مفتوح. لا توجد شروط."


def _serve(monkeypatch, announcements):
    groups = {g.opportunity_id: g for g in resolve_groups(announcements, NOW)}
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    monkeypatch.setattr(main.repository, "snapshot", lambda instant: Snapshot(0, groups))
    return groups


async def _discover(query, *, profile=None):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as api:
        body = {"query": query, "profile": profile or {}, "constraints": {}}
        return await api.post("/api/v1/discover", json=body)


def test_blocked_candidate_invariants_marine_biology(monkeypatch):
    pottery = [
        extract_text(f"«ورشة فخار {i}» مجانية وعن بعد. التسجيل مفتوح. لا توجد شروط.", f"P-{i}") for i in range(25)
    ]
    insurance = "«Marine Insurance Seminar» عن بعد. المشاركة مجانية. التسجيل مفتوح."
    biology = "«Marine Biology Field Lab» عن بعد. المشاركة مجانية. التسجيل مفتوح."
    needs_python = " معرفة Python مطلوبة."

    _serve(monkeypatch, pottery + [extract_text(insurance + needs_python, "MI-1")])
    fake_readings(monkeypatch, {"marine biology": {"topic": "marine biology"}}, match_titles_containing("Biology"))
    res = asyncio.run(_discover("marine biology"))
    assert res.status_code == 200
    assert res.json()["status"] == "no_match"

    open_insurance = extract_text(insurance, "MI-2")
    blocked_biology = extract_text(biology + needs_python, "MB-1")
    _serve(monkeypatch, pottery + [open_insurance, blocked_biology])
    res = asyncio.run(_discover("marine biology"))
    assert res.status_code == 200
    assert res.json()["status"] == "needs_info"
    assert res.json()["missing_fields"] == ["profile.skills"]


def test_the_model_rejects_partial_three_word_overlap_deep_sea_diving(monkeypatch):
    mining = extract_text("«Deep Sea Mining» عن بعد. المشاركة مجانية. التسجيل مفتوح.", "DS-1")
    diving = extract_text(
        "«Deep Sea Diving» عن بعد. المشاركة مجانية. التسجيل مفتوح. معرفة Python مطلوبة.",
        "DS-2",
    )
    _serve(monkeypatch, [mining, diving])
    fake_readings(monkeypatch, {"deep sea diving": {"topic": "deep sea diving"}}, match_titles_containing("Diving"))
    res = asyncio.run(_discover("deep sea diving"))
    assert res.status_code == 200
    assert res.json()["status"] == "needs_info"
    assert res.json()["missing_fields"] == ["profile.skills"]


def test_discovery_makes_one_chat_call_and_no_embedding_call(tmp_path, monkeypatch):
    ann = extract_text(AR_APPS, "AR-1")
    _serve(monkeypatch, [ann])
    monkeypatch.setattr(main.settings, "data_dir", tmp_path)
    calls = 0

    def handler(req):
        nonlocal calls
        calls += 1
        return chat_response(answer_reply(topic="تصميم تطبيقات", matched_title_ids=[1]))

    monkeypatch.setattr("app.llm.chat", fake_chat(handler))
    res = asyncio.run(_discover("mobile apps"))
    assert res.status_code == 200
    assert res.json()["status"] == "ok" and calls == 1


def test_discovery_finds_an_inflected_latin_title(monkeypatch):
    art = extract_text("«Botanical Paintings» ورشة عن بعد. المشاركة مجانية. التسجيل مفتوح.", "ART-1")
    _serve(monkeypatch, [art])
    query = "Looking for workshops about paintings"
    fake_readings(
        monkeypatch,
        {query: {"opportunity_types": ["workshop"], "topic": "paintings", "search_terms": ["لوحات فنية", "paintings"]}},
    )
    res = asyncio.run(_discover(query))
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    assert "Botanical Paintings" in json.dumps(res.json(), ensure_ascii=False)


def test_programming_course_needs_skills_then_recommends_with_python(monkeypatch, memory_tracer):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    fake_readings(
        monkeypatch,
        {"دورة برمجة": {"opportunity_types": ["course"], "topic": "برمجة"}},
        match_titles_containing("Python"),
    )

    without_skills = asyncio.run(_discover("دورة برمجة"))
    assert without_skills.status_code == 200
    assert without_skills.json()["status"] == "needs_info"
    assert "profile.skills" in without_skills.json()["missing_fields"]
    assert [s for s in memory_tracer.get_finished_spans() if s.name == "validate_evidence"] == []

    memory_tracer.clear()
    with_python = asyncio.run(_discover("دورة برمجة", profile={"skills": [{"name": "Python"}]}))
    assert with_python.status_code == 200
    body = with_python.json()
    assert body["status"] == "ok"
    assert any("SRC-0428" in card["source_ids"] for card in body["recommendations"])
    (check,) = [s for s in memory_tracer.get_finished_spans() if s.name == "validate_evidence"]
    assert "SRC-0428" in list(check.attributes["source_ids"])


def test_blocked_card_reaches_one_call_catalog_or_returns_no_match(monkeypatch):
    eligible = extract_text("«ورشة تصميم» مجانية وعن بعد. التسجيل مفتوح. لا توجد شروط.", "EL-LOW")
    blocked = extract_text("«مقدمة في Python» دورة مجانية وعن بعد. التسجيل مفتوح. معرفة Python مطلوبة.", "BL-LOW")
    _serve(monkeypatch, [eligible, blocked])
    seen: list[list[str]] = []

    def inspect_and_match(word):
        def match(catalog, reading, user, schema):
            seen.append(list(catalog))
            return [index for index, line in enumerate(catalog, start=1) if word in line]

        return match

    fake_readings(monkeypatch, {"دورة برمجة": {"topic": "برمجة"}}, inspect_and_match("Python"))
    res = asyncio.run(_discover("دورة برمجة"))
    assert res.status_code == 200
    assert res.json()["status"] == "needs_info" and res.json()["missing_fields"] == ["profile.skills"]
    assert len(seen) == 1 and any("Python" in line for line in seen[0])

    seen.clear()
    fake_readings(monkeypatch, {"دورة برمجة": {"topic": "برمجة"}}, inspect_and_match("Quantum"))
    unrelated = asyncio.run(_discover("دورة برمجة"))
    assert unrelated.status_code == 200 and unrelated.json()["status"] == "no_match" and len(seen) == 1


def test_eligible_priority_keeps_blocked_sources_out_of_validate_evidence(monkeypatch, memory_tracer):
    eligible = [
        extract_text(f"«ورشة برمجة متاحة {i}» مجانية وعن بعد. التسجيل مفتوح. لا توجد شروط.", f"EL-{i}")
        for i in range(10)
    ]
    blocked = [
        extract_text(f"«ورشة برمجة بشروط {i}» مجانية وعن بعد. التسجيل مفتوح. معرفة Python مطلوبة.", f"BL-{i}")
        for i in range(6)
    ]
    groups = _serve(monkeypatch, eligible + blocked)
    chosen_eligible_id = ""

    def pick_blocked_first_then_eligible(catalog, reading, user, schema):
        nonlocal chosen_eligible_id
        blocked_ids = [i for i, line in enumerate(catalog, start=1) if "بشروط" in line]
        eligible_id = next(i for i, line in enumerate(catalog, start=1) if "متاحة 0" in line)
        chosen_eligible_id = next(oid for oid, g in groups.items() if g.source_ids == ["EL-0"])
        return [*blocked_ids, eligible_id]

    fake_readings(monkeypatch, {"ورشة برمجة": {"topic": "برمجة"}}, pick_blocked_first_then_eligible)
    res = asyncio.run(_discover("ورشة برمجة"))
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok" and [c["opportunity_id"] for c in body["recommendations"]] == [chosen_eligible_id]
    (check,) = [s for s in memory_tracer.get_finished_spans() if s.name == "validate_evidence"]
    assert list(check.attributes["source_ids"]) == body["recommendations"][0]["source_ids"]
    assert not any(sid.startswith("BL-") for sid in check.attributes["source_ids"])


def test_details_tool_rejects_a_blocked_candidate_id(monkeypatch):
    eligible = extract_text("«ورشة برمجة متاحة» مجانية وعن بعد. التسجيل مفتوح. لا توجد شروط.", "EL-T")
    blocked = extract_text("«ورشة برمجة مقيدة» مجانية وعن بعد. التسجيل مفتوح. معرفة Python مطلوبة.", "BL-T")
    _serve(monkeypatch, [eligible, blocked])

    def inspect_blocked(catalog, reading, user, schema):
        blocked_catalog_id = str(next(i for i, line in enumerate(catalog, start=1) if "مقيدة" in line))
        return {"action": "get_opportunity_details", "argument": blocked_catalog_id, **reading}

    fake_readings(monkeypatch, {"ورشة برمجة": {"topic": "برمجة"}}, inspect_blocked)
    res = asyncio.run(_discover("ورشة برمجة"))
    assert (res.status_code, res.json()["error_code"]) == (502, "FURSAH_INVALID_MODEL_OUTPUT")
