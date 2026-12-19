import json

from app import interpretation
from app.text import saved_interests
from conftest import answer_reply, chat_response, raw_reading
from model_fakes import discover_with_mock, discover_with_reading, match_catalog_ids
from search_helpers import resolve_query


def test_users_own_subject_words_are_searched_beside_the_model_rewrites(monkeypatch, tmp_path):
    """The model may rewrite صحية as صحة; the user's verbatim topic still reaches search."""
    reading = raw_reading(
        topic="صحية", search_terms=["صحة", "health"], cities=["أبها"], delivery_modes=["in_person", "online"]
    )
    response = discover_with_reading(monkeypatch, tmp_path, "فرص صحية في أبها أو عن بعد", reading)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert all("صحية" in card["title"] for card in body["recommendations"])


def test_saved_interests_are_read_by_the_model_in_both_languages(tmp_path, monkeypatch):
    """The reader sees saved interests and writes them the way announcements do, so «بايثون» finds Python titles."""
    seen: list[dict] = []

    def handler(req):
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        seen.append({"request": user["request"], "saved_interests": user["saved_interests"]})
        matched = match_catalog_ids(user["catalog"], ["بايثون", "Python"])
        return chat_response(
            answer_reply(
                opportunity_types=["workshop"], interest_search_terms=["بايثون", "Python"], matched_title_ids=matched
            )
        )

    res = discover_with_mock(monkeypatch, tmp_path, handler, "ورشة", profile={"interests": ["بايثون"]})
    assert seen == [{"request": "ورشة", "saved_interests": ["بايثون"]}]
    assert res.status_code == 200 and res.json()["status"] == "ok"
    assert "SRC-0139" in str(res.json())


def test_saved_interests_reach_the_model_single_spaced_sorted_and_without_repeats(tmp_path, monkeypatch):
    sent: list[dict] = []

    def handler(req):
        user = json.loads(json.loads(req.content)["messages"][1]["content"])
        sent.append({"request": user["request"], "saved_interests": user["saved_interests"]})
        matched = match_catalog_ids(user["catalog"], ["Python"])
        return chat_response(
            answer_reply(opportunity_types=["workshop"], interest_search_terms=["Python"], matched_title_ids=matched)
        )

    profile = {"interests": ["data\n science", "Python", "  Python ", "data  science"]}
    res = discover_with_mock(monkeypatch, tmp_path, handler, "ورشة", profile=profile)
    assert res.status_code == 200 and len(sent) == 1
    assert sent[0] == {"request": "ورشة", "saved_interests": ["Python", "data science"]}


def test_a_saved_interest_the_model_did_not_rewrite_is_still_searched(tmp_path, monkeypatch):
    reading = raw_reading(opportunity_types=["workshop"], interest_search_terms=["optics", "البصريات"])
    res = discover_with_reading(monkeypatch, tmp_path, "ورشة", reading, profile={"interests": ["optics", "Python"]})
    assert res.status_code == 200 and res.json()["status"] == "ok"
    assert "SRC-0139" in str(res.json())


def test_saved_interests_stay_beside_the_models_rewrites():
    """The model rewrites at most MAX_SEARCH_TERMS interests, so a rewrite list never stands in for the saved ones."""
    terms = interpretation.terms
    crit = resolve_query(
        "ورشة",
        profile={"interests": ["optics", "Python"]},
        opportunity_types=["workshop"],
        interest_search_terms=["البصريات", "optics"],
    )
    assert crit.alternatives == [
        terms("Python"),
        terms("optics"),
        terms("البصريات"),
    ], "the user's words first, no repeats"
    assert crit.topic_query == "Python optics البصريات" and crit.terms == terms("optics Python البصريات")


def test_saved_interests_are_single_spaced_sorted_and_deduplicated_once():
    assert saved_interests(["Python", "  ", "Design", "Python", " data   science "]) == [
        "Design",
        "Python",
        "data science",
    ]
    crit = resolve_query(
        "ورشة",
        profile={"interests": ["Python", " Python "]},
        opportunity_types=["workshop"],
        interest_search_terms=["Python"],
    )
    assert crit.topic_query == "Python" and crit.alternatives == [interpretation.terms("Python")]
