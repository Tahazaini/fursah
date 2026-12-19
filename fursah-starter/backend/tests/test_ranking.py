from __future__ import annotations

from datetime import timedelta

import pytest

from app.cards import finalize_recommendations
from app.eligibility import CandidateItem, evaluate
from app.grouping import Opportunity
from app import main
from search_helpers import search_opportunities
from conftest import DEFAULT_NOW as NOW, interpret_reading, make_opportunity, make_request
from ranking_helpers import assess, sample_group, workshop_opp


@pytest.mark.parametrize("delta,allowed", [(-1, True), (0, False), (1, False)])
def test_deadline_boundary(delta, allowed):
    assert (assess(sample_group(deadline_instant=NOW), instant=NOW + timedelta(seconds=delta)) is not None) == allowed


def test_unknown_fee_and_conflicting_closed_registration_and_same_day_deadline():
    assert assess(sample_group(fee_sar=None), make_request(constraints={"max_budget_sar": 100})) is None
    assert assess(sample_group(fee_sar=0), make_request(constraints={"max_budget_sar": 0}))

    closed = sample_group(fee_sar=0, registration_status=None)
    closed.conflict_values["registration_status"] = ["closed", "open"]
    assert assess(closed) is None

    same_day = assess(sample_group(deadline_date=NOW.date()))
    assert any("اليوم" in warning for warning in same_day.caveats)


def test_negative_attendance_is_enforced():
    q = make_request("تحليل البيانات، ما أقدر أحضر حضوري")
    assert (
        assess(
            sample_group(delivery_mode="hybrid", physical_attendance_required=True),
            q,
            delivery_modes=["online"],
            topic="تحليل البيانات",
        )
        is None
    )


def test_unknown_profile_is_distinct_from_declaring_no_skills():
    item = sample_group(required_skills=["SQL"])
    q = make_request()
    assert assess(item, q).missing == ["profile.skills"]
    q.profile.skills = []
    assert assess(item, q) is None


def test_assessment_parity_tiebreak_and_blocked():
    q = make_request()
    closed = Opportunity("opp-a", "v1", {**sample_group().fields, "registration_status": "closed"}, ["S1"], [])
    blocked = Opportunity("opp-b", "v1", {**sample_group().fields, "required_skills": ["SQL"]}, ["S2"], [])
    tie_b = Opportunity("opp-z", "v1", {**sample_group().fields}, ["S3"], [])
    tie_a = Opportunity("opp-c", "v1", {**sample_group().fields}, ["S4"], [])
    records = {o.opportunity_id: o for o in (closed, blocked, tie_b, tie_a)}
    res = search_opportunities(q, interpret_reading(q, topic="تحليل البيانات"), records, NOW)
    assert [r.opportunity_id for r in res.recommendations] == ["opp-c", "opp-z"]
    assert all(r.eligibility_status.value == "uncertain" for r in res.recommendations)


def test_beginners_required_ranks_and_caveats():
    req = make_request("ورشة بايثون للمبتدئين")
    crit_beg = interpret_reading(req, opportunity_types=["workshop"], beginner=True, topic="بايثون")
    crit_plain = interpret_reading(req, opportunity_types=["workshop"], beginner=False, topic="بايثون")

    suited = workshop_opp("a-suited", "ورشة بايثون", "ورشة بايثون مناسبة للمبتدئين.", beginner_friendly=True)
    plain_true = workshop_opp("true-plain", "ورشة بايثون", "ورشة بايثون عملية.", beginner_friendly=True)
    false_pos = workshop_opp("false-pos", "ورشة بايثون", "ورشة بايثون مناسبة للمبتدئين.", beginner_friendly=False)
    false_neg = workshop_opp("false-neg", "ورشة بايثون", "ورشة بايثون غير مناسبة للمبتدئين.", beginner_friendly=False)

    res_plain = evaluate(plain_true, req, crit_plain, NOW)
    res_true = evaluate(plain_true, req, crit_beg, NOW)
    res_fp = evaluate(false_pos, req, crit_beg, NOW)
    res_fn = evaluate(false_neg, req, crit_beg, NOW)
    assert res_true.score == res_plain.score + 10 and res_true.caveats == []
    assert res_fp.caveats == ["مناسبته للمبتدئين غير مؤكدة"] and res_fp.score == res_plain.score - 5
    assert res_fn.caveats == ["مناسبته للمبتدئين غير مؤكدة"] and res_fn.score == res_fp.score

    ranked = finalize_recommendations(
        [
            CandidateItem(false_neg, evaluate(false_neg, req, crit_beg, NOW)),
            CandidateItem(suited, evaluate(suited, req, crit_beg, NOW)),
        ],
        crit_beg,
        req.query,
    )
    assert [r.opportunity_id for r in ranked] == ["a-suited", "false-neg"]


def test_open_profile_strings_are_read_as_the_user_wrote_them():
    common = dict(start_date=NOW.date(), end_date=NOW.date())
    med_opp = make_opportunity(
        "opp-med",
        source_ids=["SRC-1"],
        title="ورشة طبية",
        mandatory_requirements=["تخصص الطب"],
        required_major="الطب",
        **common,
    )
    biz_opp = make_opportunity(
        "opp-biz",
        source_ids=["SRC-2"],
        title="ورشة أعمال",
        mandatory_requirements=["تخصص الأعمال"],
        required_major="الأعمال",
        **common,
    )

    for bad_major in ("ليس الطب", "لم أدرس الطب", "المختبرات الطبية", "الهندسة الطبية الحيوية", "الطب البيطري"):
        req = make_request("ورشة طبية", profile={"field_of_study": bad_major})
        assert (
            search_opportunities(
                req, interpret_reading(req, opportunity_types=["workshop"], topic="طبية"), [med_opp], NOW
            ).status.value
            == "no_match"
        )

    biz_req = make_request("ورشة أعمال", profile={"field_of_study": "إدارة الأعمال"})
    biz_res = search_opportunities(
        biz_req, interpret_reading(biz_req, opportunity_types=["workshop"], topic="أعمال"), [biz_opp], NOW
    )
    assert biz_res.status.value == "ok" and biz_res.recommendations[0].eligibility_status.value == "confirmed"

    req = make_request("ورشة")
    crit = interpret_reading(req, opportunity_types=["workshop"])
    records = main.repository.snapshot(NOW).groups
    assert search_opportunities(req, crit, records, NOW).status.value == "ok"
