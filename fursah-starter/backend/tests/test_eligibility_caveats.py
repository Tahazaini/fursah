from datetime import datetime

from app.grouping import resolve_groups
from app.schemas import DiscoveryRequest
from search_helpers import search_opportunities
from conftest import extract_text, interpret_reading, make_opportunity


NOW = datetime.fromisoformat("2026-10-18T12:00:00+03:00")


def test_unmodeled_citizenship_requirement_makes_eligibility_uncertain():
    text = "«ورشة تحليل البيانات» عن بعد. التسجيل مفتوح. يشترط إتقان SQL. ويشترط أن يكون المتقدم سعودي الجنسية."
    group = resolve_groups([extract_text(text)], NOW)[0]
    request = DiscoveryRequest(
        query="ورشة تحليل البيانات",
        profile={"skills": [{"name": "SQL"}]},
        constraints={},
    )
    result = search_opportunities(
        request,
        interpret_reading(request, opportunity_types=["workshop"], topic="تحليل البيانات"),
        {group.opportunity_id: group},
        NOW,
    )
    card = result.recommendations[0]
    assert card.eligibility_status.value == "uncertain"
    assert any("الجنسية" in c for c in card.caveats)


def _citizenship_card(sentence):
    text = "«ورشة تحليل البيانات» عن بعد. التسجيل مفتوح. " + sentence
    group = resolve_groups([extract_text(text)], NOW)[0]
    request = DiscoveryRequest(
        query="ورشة تحليل البيانات",
        profile={"education_level": "bachelor"},
        constraints={},
    )
    result = search_opportunities(
        request,
        interpret_reading(request, opportunity_types=["workshop"], topic="تحليل البيانات"),
        {group.opportunity_id: group},
        NOW,
    )
    return result.recommendations[0]


def test_recognized_condition_does_not_hide_unmodeled_requirement_in_same_sentence():
    card = _citizenship_card("يشترط أن يكون المتقدم طالبا جامعيا وسعودي الجنسية.")
    assert card.eligibility_status.value == "uncertain"
    assert any("سعودي" in caveat for caveat in card.caveats)


def _card_of(group, profile):
    request = DiscoveryRequest(query="ورشة تحليل البيانات", profile=profile, constraints={})
    return search_opportunities(
        request,
        interpret_reading(request, opportunity_types=["workshop"], topic="تحليل البيانات"),
        {group.opportunity_id: group},
        NOW,
    ).recommendations[0]


def test_unmodeled_clause_after_recognized_education_emits_caveat():
    card = _citizenship_card("يشترط أن يكون المتقدم طالبا جامعيا ويمتلك رخصة قيادة سارية.")
    assert card.eligibility_status.value == "uncertain"
    assert any("رخصة قيادة" in caveat for caveat in card.caveats)


def test_major_with_or_is_a_single_covered_clause():
    group = make_opportunity(
        title="ورشة تحليل البيانات",
        mandatory_requirements=["يشترط تخصص حاسب أو هندسة."],
        required_major="حاسب أو هندسة",
    )
    card = _card_of(group, {"field_of_study": "حاسب أو هندسة"})
    assert not any("يلزم التحقق من شرط" in caveat for caveat in card.caveats)
