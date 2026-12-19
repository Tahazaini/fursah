from __future__ import annotations

import pytest

from app.eligibility import evaluate
from app.interpretation import EffectiveFilters
from app import main
from conftest import (
    DEFAULT_CITIES as CITIES,
    DEFAULT_NOW as NOW,
    api_request,
    interpret_reading,
    make_opportunity,
    make_request,
    raw_reading,
)
from model_fakes import discover_with_reading, fake_readings
from search_helpers import search_query, source_ids


def test_multi_conflict_reports_all_fields_in_order():
    res = search_query(
        "ورشة في جدة بحد 100 ريال",
        {"location_preference": ["الرياض"], "max_budget_sar": 0},
        opportunity_types=["workshop"],
        max_budget_sar=100.0,
        cities=["جدة"],
    )
    assert res.status.value == "needs_info" and res.constraint_conflict is True
    assert res.missing_fields == ["constraints.location_preference", "constraints.max_budget_sar"]
    assert "المدن المفضلة" in res.message and "أقصى رسوم" in res.message

    five = search_query(
        "ورشة حضورية في جدة بحد 100 ريال لا تتجاوز 5 أيام",
        {
            "location_preference": ["الرياض"],
            "opportunity_types": ["course"],
            "delivery_modes": ["online"],
            "max_budget_sar": 0,
            "max_duration_days": 2,
        },
        opportunity_types=["workshop"],
        delivery_modes=["in_person"],
        max_budget_sar=100.0,
        cities=["جدة"],
        max_duration_days=5,
    )
    assert five.missing_fields == [
        "constraints.location_preference",
        "constraints.opportunity_types",
        "constraints.delivery_modes",
        "constraints.max_budget_sar",
        "constraints.max_duration_days",
    ]

    for resolution in ("query", "profile"):
        assert not search_query(
            "ورشة في جدة بحد 100 ريال",
            {"location_preference": ["الرياض"], "max_budget_sar": 0},
            resolution=resolution,
            opportunity_types=["workshop"],
            max_budget_sar=100.0,
            cities=["جدة"],
        ).constraint_conflict


def _assert_asks_to_fix_the_query(res):
    assert res.status.value == "needs_info" and res.missing_fields == ["query"] and not res.constraint_conflict


def _assert_a_request_the_search_cannot_take_is_a_query_problem_not_a_conflict():
    for resolution in (None, "query", "profile"):
        _assert_asks_to_fix_the_query(
            search_query(
                "ورشة ميزانيتي حوالي مئة ريال في جدة",
                {"location_preference": ["الرياض"], "delivery_modes": ["online"]},
                resolution,
                opportunity_types=["workshop"],
                cities=["جدة"],
                clarify={"reason": "unsupported", "quote": "حوالي مئة ريال"},
            )
        )


def _assert_the_home_city_is_a_default_not_a_saved_choice():
    reading = {"opportunity_types": ["workshop"], "delivery_modes": ["in_person"], "cities": ["جدة"]}
    elsewhere = interpret_reading(make_request("ورشة حضورية في جدة", profile={"city": "الرياض"}), **reading)
    assert not elsewhere.conflict and elsewhere.filters.location_preference == ["جدة"]
    at_home = interpret_reading(
        make_request("ورشة حضورية", profile={"city": "الرياض"}),
        opportunity_types=["workshop"],
        delivery_modes=["in_person"],
    )
    assert not at_home.conflict and at_home.filters.location_preference == ["الرياض"]
    saved_req = make_request("ورشة حضورية في جدة", constraints={"location_preference": ["الرياض"]})
    assert interpret_reading(saved_req, **reading).conflict is True
    on_profile = saved_req.model_copy(update={"constraint_resolution": "profile"})
    assert interpret_reading(on_profile, **reading).filters.location_preference == ["الرياض"]
    on_query = saved_req.model_copy(update={"constraint_resolution": "query"})
    assert interpret_reading(on_query, **reading).filters.location_preference == ["جدة"]


def _assert_a_wider_budget_is_one_conflict_and_free_fits_any_budget():
    dup = interpret_reading(
        make_request("ورشة ميزانيتي 200 ريال", constraints={"max_budget_sar": 0}),
        opportunity_types=["workshop"],
        max_budget_sar=200,
    )
    assert isinstance(dup.filters, EffectiveFilters) and [c.field for c in dup.conflicts] == [
        "constraints.max_budget_sar"
    ]
    free = interpret_reading(make_request("ورشة مجانية", constraints={"max_budget_sar": 100}), max_budget_sar=0.0)
    assert not free.conflicts and free.filters.max_budget_sar == 0


def test_multi_conflict_malformed_query_and_disjoint_query_months():
    _assert_a_request_the_search_cannot_take_is_a_query_problem_not_a_conflict()
    _assert_the_home_city_is_a_default_not_a_saved_choice()
    _assert_a_wider_budget_is_one_conflict_and_free_fits_any_budget()


def test_numeric_constraints_duration_and_budget():
    shorter = interpret_reading(
        make_request("ورشة لا تتجاوز 2 أيام", constraints={"max_duration_days": 5}),
        opportunity_types=["workshop"],
        max_duration_days=2,
    )
    assert not shorter.conflict and shorter.filters.max_duration_days == 2

    conflict = search_query(
        "ورشة لا تتجاوز 5 أيام", {"max_duration_days": 2}, opportunity_types=["workshop"], max_duration_days=5
    )
    assert conflict.status.value == "needs_info" and conflict.constraint_conflict is True
    assert conflict.missing_fields == ["constraints.max_duration_days"]

    for resolution, expected in (("query", 5), ("profile", 2)):
        res = interpret_reading(
            make_request("ورشة لا تتجاوز 5 أيام", constraints={"max_duration_days": 2}, resolution=resolution),
            opportunity_types=["workshop"],
            max_duration_days=5,
        )
        assert res.filters.max_duration_days == expected and not res.conflict

    under = search_query("ورشة بأقل من 200 ريال", opportunity_types=["workshop"], max_budget_sar=200)
    assert under.status.value == "ok"
    assert source_ids(under) == source_ids(
        search_query("ورشة", {"max_budget_sar": 200}, opportunity_types=["workshop"])
    )

    req = make_request("ورشة بأقل من 200 ريال")
    crit = interpret_reading(req, opportunity_types=["workshop"], max_budget_sar=200)
    assert crit.filters.max_budget_sar == 200.0
    for price, allowed in [(199, True), (200, True), (201, False)]:
        assert (evaluate(make_opportunity(fee_sar=price), req, crit, NOW) is not None) == allowed


def test_all_modes_accepted_are_kept_under_query_resolution(tmp_path, monkeypatch):
    query = "I can attend workshops in person in Tabuk, or online from anywhere"
    raw = {
        "opportunity_types": ["workshop"],
        "cities": [{"name": "تبوك", "quote": "Tabuk"}],
        "delivery_modes": ["in_person", "online"],
    }
    deps = main
    monkeypatch.setattr(deps.settings, "evaluation_time", NOW)
    fake_readings(monkeypatch, {query: raw})
    saved = {"location_preference": ["جدة"], "delivery_modes": ["in_person"]}

    conflict_res = api_request("POST", "/api/v1/discover", json={"query": query, "profile": {}, "constraints": saved})
    assert conflict_res.status_code == 200 and conflict_res.json()["constraint_conflict"] is True

    query_res = api_request(
        "POST",
        "/api/v1/discover",
        json={"query": query, "profile": {}, "constraints": saved, "constraint_resolution": "query"},
    )
    assert query_res.status_code == 200
    recs = query_res.json()["recommendations"]
    assert recs and all(r["location"] == "تبوك" or r["delivery_mode"] == "online" for r in recs)


def test_remote_only_query_resolution_and_mode_merge(tmp_path, monkeypatch):
    reading_payload = raw_reading(opportunity_types=["workshop"], delivery_modes=["online"])
    r_conflict = discover_with_reading(
        monkeypatch, tmp_path, "ورشة ما أقدر أحضر حضوري", reading_payload, constraints={"delivery_modes": ["in_person"]}
    )
    d_conflict = r_conflict.json()
    assert (
        r_conflict.status_code == 200
        and d_conflict["status"] == "needs_info"
        and d_conflict["constraint_conflict"] is True
    )
    assert d_conflict["missing_fields"] == ["constraints.delivery_modes"]

    r_resolved = discover_with_reading(
        monkeypatch,
        tmp_path,
        "ورشة ما أقدر أحضر حضوري",
        reading_payload,
        constraints={"delivery_modes": ["in_person"]},
        resolution="query",
    )
    assert (
        r_resolved.status_code == 200 and r_resolved.json()["status"] == "ok" and r_resolved.json()["recommendations"]
    )

    narrowed = interpret_reading(
        make_request("I can only attend remotely", constraints={"delivery_modes": ["online", "in_person"]}),
        catalog_cities=CITIES,
        opportunity_types=["workshop"],
        delivery_modes=["online"],
    )
    assert not narrowed.conflict and narrowed.filters.delivery_modes == ["online"]

    prof = interpret_reading(
        make_request("I can only attend remotely", constraints={"delivery_modes": ["in_person"]}, resolution="profile"),
        catalog_cities=CITIES,
        opportunity_types=["workshop"],
        delivery_modes=["online"],
    )
    assert not prof.conflict and prof.filters.delivery_modes == ["in_person"]


@pytest.mark.parametrize(
    ("field", "stored", "query", "resolution", "expected", "reading_kw"),
    [
        ("opportunity_types", "course", "أبحث عن ورشة", "query", "workshop", {"opportunity_types": ["workshop"]}),
        (
            "delivery_modes",
            "in_person",
            "تحليل البيانات، لا أريد حضوري",
            "profile",
            "in_person",
            {"delivery_modes": ["online"], "topic": "تحليل البيانات"},
        ),
    ],
)
def test_choose_query_type_and_profile_attendance(field, stored, query, resolution, expected, reading_kw):
    assert search_query(query, {field: [stored]}, **reading_kw).status.value == "needs_info"
    cards = search_query(query, {field: [stored]}, resolution, **reading_kw).recommendations
    attr = "opportunity_type" if field == "opportunity_types" else "delivery_mode"
    assert cards and all(getattr(c, attr) == expected for c in cards)


def test_a_city_the_request_never_names_is_dropped(tmp_path, monkeypatch):
    """A reader that adds Jeddah to a Riyadh-only request must not hide the saved-city conflict."""
    query = "Quantum computing and Qiskit bootcamp in Riyadh"
    raw = {
        "topic": "Quantum computing and Qiskit",
        "search_terms": ["Quantum computing and Qiskit"],
        "cities": [{"name": "الرياض", "quote": "Riyadh"}, {"name": "جدة", "quote": "Jeddah"}],
    }
    deps = main
    monkeypatch.setattr(deps.settings, "evaluation_time", NOW)
    fake_readings(monkeypatch, {query: raw})
    res = api_request(
        "POST",
        "/api/v1/discover",
        json={"query": query, "profile": {}, "constraints": {"location_preference": ["جدة"]}},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "needs_info" and data["constraint_conflict"] is True
    assert "constraints.location_preference" in str(data)
