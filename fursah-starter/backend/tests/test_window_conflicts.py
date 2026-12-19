from datetime import date

import pytest

from conftest import DEFAULT_CITIES as CITIES, interpret_reading, make_request
from search_helpers import search_query


def test_date_window_overlap_conflict_and_resolution():
    q = "ورشة خلال أكتوبر 2026"
    r_overlap = interpret_reading(
        make_request(q, constraints={"available_from": "2026-10-15", "available_to": "2026-11-15"}),
        catalog_cities=CITIES,
        opportunity_types=["workshop"],
        available_from="2026-10-01",
        available_to="2026-10-31",
    )
    assert (
        r_overlap.filters.available_from == date(2026, 10, 15)
        and r_overlap.filters.available_to == date(2026, 10, 31)
        and not r_overlap.conflict
    )

    d_disjoint = interpret_reading(
        make_request(q, constraints={"available_from": "2026-11-01", "available_to": "2026-11-30"}),
        catalog_cities=CITIES,
        opportunity_types=["workshop"],
        available_from="2026-10-01",
        available_to="2026-10-31",
    )
    assert d_disjoint.conflict and d_disjoint.conflicts[0].field == "constraints.available_to"

    p_model = interpret_reading(
        make_request(
            q, constraints={"available_from": "2026-10-01", "available_to": "2026-10-31"}, resolution="profile"
        ),
        catalog_cities=CITIES,
        opportunity_types=["workshop"],
        available_from="2026-10-10",
        available_to="2026-10-20",
    )
    assert p_model.filters.available_from == date(2026, 10, 1) and p_model.filters.available_to == date(2026, 10, 31)

    oct_kw = {"available_from": "2026-10-01", "available_to": "2026-10-31", "topic": "تحليل البيانات"}
    assert search_query(
        "تحليل البيانات خلال شهر أكتوبر 2026", {"available_from": "2026-11-01"}, **oct_kw
    ).constraint_conflict
    for resolution in ("query", "profile"):
        assert not search_query(
            "تحليل البيانات خلال شهر أكتوبر 2026", {"available_from": "2026-11-01"}, resolution, **oct_kw
        ).constraint_conflict


@pytest.mark.parametrize(
    "saved,expected_fields",
    [
        ({"available_from": "2026-11-01"}, {"constraints.available_from"}),
        (
            {"available_from": "2026-11-01", "available_to": "2026-12-15"},
            {"constraints.available_from", "constraints.available_to"},
        ),
    ],
)
def test_window_conflict_names_only_the_saved_dates_that_hold_values(saved, expected_fields):
    """The form highlights the saved date fields the user actually filled in."""
    request = make_request("Workshops ending by October 31", constraints=saved)
    interpretation = interpret_reading(request, opportunity_types=["workshop"], available_to="2026-10-31")
    assert {c.field for c in interpretation.conflicts} == expected_fields


def test_a_window_that_would_cross_is_a_conflict_until_the_user_chooses_a_side():
    saved = {"available_from": "2026-11-01", "available_to": "2026-11-30"}
    kw = {"available_from": "2026-12-05", "available_to": "2026-12-20"}
    assert interpret_reading(make_request("ورشة", constraints=saved), **kw).conflict
    query = interpret_reading(make_request("ورشة", constraints=saved, resolution="query"), **kw)
    assert not query.conflict and query.filters.available_from == date(2026, 12, 5)
    profile = interpret_reading(make_request("ورشة", constraints=saved, resolution="profile"), **kw)
    assert not profile.conflict and profile.filters.available_to == date(2026, 11, 30)
