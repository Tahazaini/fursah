import json

from app import main
from app.cards import finalize_recommendations
from app.data import Snapshot
from app.eligibility import CandidateItem, evaluate
from conftest import DEFAULT_NOW as NOW, answer_reply, chat_response, interpret_reading, make_opportunity, make_request
from model_fakes import discover_with_mock
from ranking_helpers import workshop_opp


def test_matched_titles_promote_beginner_matches_over_non_beginner_peers(tmp_path, monkeypatch, memory_tracer):
    groups_list = [
        workshop_opp(
            f"opp-{i:02d}",
            "Python workshop",
            "Python workshop, advanced only." if i < 9 else "Python workshop, beginner friendly.",
            beginner_friendly=(i == 9),
        )
        for i in range(1, 10)
    ]
    query = "Python workshops for beginners"
    groups = {g.opportunity_id: g for g in groups_list}
    monkeypatch.setattr(main.repository, "snapshot", lambda instant: Snapshot(0, groups))
    calls = 0

    def handler(req):
        nonlocal calls
        calls += 1
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        all_ids = list(range(1, len(user["catalog"]) + 1))
        return chat_response(
            answer_reply(
                opportunity_types=["workshop"],
                beginner=True,
                topic="Python workshop",
                matched_title_ids=all_ids,
            )
        )

    res = discover_with_mock(monkeypatch, tmp_path, handler, query)
    assert res.status_code == 200 and calls == 1
    body = res.json()
    assert body["status"] == "ok" and body["recommendations"][0]["opportunity_id"] == "opp-09"
    search_span = next(s for s in memory_tracer.get_finished_spans() if s.name == "search_opportunities")
    assert list(search_span.attributes["shortlist"])[0] == "opp-09"


def test_exact_title_match_ranks_first(tmp_path, monkeypatch, memory_tracer):
    title = "صياغة سؤال بحثي من الفكرة إلى التطبيق"
    query = f"أبحث عن «{title}» بالاسم وأفضل المشاركة عن بعد"
    expected_oid = "opp-ccf70f384f479008356a"

    def handler(req):
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        matched = [i for i, line in enumerate(user["catalog"], start=1) if title in line]
        assert matched
        return chat_response(answer_reply(topic=title, matched_title_ids=matched))

    res = discover_with_mock(monkeypatch, tmp_path, handler, query)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok" and body["recommendations"][0]["opportunity_id"] == expected_oid
    search_span = next(s for s in memory_tracer.get_finished_spans() if s.name == "search_opportunities")
    assert list(search_span.attributes["shortlist"])[0] == expected_oid


def test_finalize_puts_the_card_titled_as_the_request_first():
    related = make_opportunity("opp-rel", title="مقدمة في Python", registration_status="open")
    exact = make_opportunity(
        "opp-exact",
        title="مقدمة في Python للمجتمع",
        registration_status=None,
        mandatory_requirements=None,
    )
    req_exact = make_request("مقدمة في Python للمجتمع")
    crit_exact = interpret_reading(req_exact, topic="مقدمة في Python للمجتمع")
    items = [
        CandidateItem(exact, evaluate(exact, req_exact, crit_exact, NOW)),
        CandidateItem(related, evaluate(related, req_exact, crit_exact, NOW)),
    ]
    ordered = finalize_recommendations(items, crit_exact, req_exact.query)
    assert [card.title for card in ordered] == ["مقدمة في Python للمجتمع", "مقدمة في Python"]

    req_other = make_request("ورشة بايثون")
    crit_other = interpret_reading(req_other, topic="ورشة بايثون")
    items_other = [
        CandidateItem(exact, evaluate(exact, req_other, crit_other, NOW)),
        CandidateItem(related, evaluate(related, req_other, crit_other, NOW)),
    ]
    ordered_other = finalize_recommendations(items_other, crit_other, req_other.query)
    assert [card.title for card in ordered_other] == ["مقدمة في Python", "مقدمة في Python للمجتمع"]
