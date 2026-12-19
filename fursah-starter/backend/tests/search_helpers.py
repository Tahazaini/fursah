from app import main
from app.cards import (
    collect_candidate_pools,
    describe_filters,
    finalize_recommendations,
    needs_info,
    no_match,
    ok,
    question,
)
from app.interpretation import resolve_interpretation
from app.reading import RequestReading, ground
from conftest import DEFAULT_CITIES as CITIES, DEFAULT_NOW as NOW, interpret_reading, make_request, raw_reading


def query_values(query: str, **overrides):
    reading = RequestReading.model_validate(raw_reading(**overrides), context={"cities": CITIES})
    return ground(reading, query)


def resolve_query(query: str, constraints=None, profile=None, resolution=None, **overrides):
    return resolve_interpretation(
        make_request(query, constraints=constraints, profile=profile, resolution=resolution),
        query_values(query, **overrides),
    )


def search_opportunities(request, criteria, records, instant, rejections=None):
    """The answer the rules alone give, without the model's pick: a question, missing profile data, no match or cards."""
    common = {
        "request_id": request.request_id or "unassigned",
        "interpreted_filters": describe_filters(criteria.filters),
    }
    if criteria.conflict:
        return question(common, criteria)
    groups = records.values() if hasattr(records, "values") else records
    eligible, blocked = collect_candidate_pools(request, criteria, groups, instant, rejections)
    if eligible:
        eligible.sort(key=lambda item: item.group.opportunity_id)
        return ok(common, finalize_recommendations(eligible, criteria, request.query, max_cards=3))
    return needs_info(common, blocked) if blocked else no_match(common)


def search_query(query: str, constraints=None, resolution=None, **reading_overrides):
    req = make_request(query, constraints=constraints, resolution=resolution)
    records = main.repository.snapshot(NOW).groups
    return search_opportunities(req, interpret_reading(req, **reading_overrides), records, NOW)


def source_ids(result):
    return [sid for card in result.recommendations for sid in card.source_ids]
