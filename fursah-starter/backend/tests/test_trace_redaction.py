import json

import pytest

from app import main
from app.interpretation import EffectiveFilters
from conftest import DEFAULT_NOW as NOW, answer_reply, api_request, chat_response
from model_fakes import discover_over_http, discover_with_mock, fake_readings, match_catalog_ids

PRIVATE = "private-student-marker"


def _trace_text(spans) -> str:
    """Everything a trace viewer can show for these spans: names, attributes and events."""
    return str([(s.name, dict(s.attributes), [(e.name, dict(e.attributes)) for e in s.events]) for s in spans])


@pytest.mark.parametrize(
    "bad_payload",
    [
        answer_reply(opportunity_types=[f"wrong enum {PRIVATE}"]),
        answer_reply(available_from="31 November"),
        answer_reply(cities=["Out of catalog"]),
        answer_reply(matched_title_ids=[999999]),
        answer_reply(**{"team note": f"secret {PRIVATE}"}),
        None,
    ],
)
def test_a_reading_the_model_got_wrong_is_tried_twice_and_never_leaks(
    tmp_path, monkeypatch, memory_tracer, bad_payload
):
    res = discover_over_http(monkeypatch, tmp_path, lambda req: chat_response(bad_payload), "Paid workshops")
    assert res.status_code == 502
    spans = memory_tracer.get_finished_spans()
    assert len([s for s in spans if s.name == "llm.chat"]) == 2
    assert PRIVATE not in _trace_text(spans) and "Out of catalog" not in _trace_text(spans)


def test_a_full_search_never_puts_the_users_words_in_a_trace(tmp_path, monkeypatch, memory_tracer):
    def handler(req):
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        matched = match_catalog_ids(user["catalog"], ["Python"])
        return chat_response(
            answer_reply(
                clarify={"reason": "their_location", "quote": PRIVATE},
                opportunity_types=["workshop"],
                cities=["الرياض"],
                topic=PRIVATE,
                search_terms=["بايثون"],
                interest_search_terms=[PRIVATE],
                matched_title_ids=matched,
            )
        )

    res = discover_with_mock(
        monkeypatch, tmp_path, handler, f"ورشة {PRIVATE}", profile={"interests": [PRIVATE], "user_id": PRIVATE}
    )
    assert res.status_code == 200
    assert PRIVATE not in _trace_text(memory_tracer.get_finished_spans())


def test_a_city_outside_the_catalog_is_traced_as_other():
    filters = EffectiveFilters(location_preference=["الرياض", PRIVATE])
    assert filters.for_trace(("الرياض",))["location_preference"] == ["الرياض", "other"]


def test_multi_conflict_traces_conflict_fields_list(tmp_path, monkeypatch, memory_tracer):
    monkeypatch.setattr(main.settings, "evaluation_time", NOW)
    fake_readings(
        monkeypatch,
        {"ورشة في جدة بحد 100 ريال": {"opportunity_types": ["workshop"], "max_budget_sar": 100.0, "cities": ["جدة"]}},
    )
    res = api_request(
        "POST",
        "/api/v1/discover",
        json={
            "query": "ورشة في جدة بحد 100 ريال",
            "profile": {},
            "constraints": {"location_preference": ["الرياض"], "max_budget_sar": 0},
        },
    )
    assert res.status_code == 200
    spans = memory_tracer.get_finished_spans()
    assert {s.name for s in spans} == {"workflow.discover", "model.choose_action", "resolve_constraints"}
    rc = next(s for s in spans if s.name == "resolve_constraints")
    assert list(rc.attributes["conflict_fields"]) == ["constraints.location_preference", "constraints.max_budget_sar"]
