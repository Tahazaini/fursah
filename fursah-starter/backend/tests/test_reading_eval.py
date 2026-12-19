import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from app.interpretation import Asked, EffectiveFilters
from app.infrastructure.config import Settings
from conftest import chat_response, raw_reading
from model_fakes import fake_chat

BACKEND_DIR = Path(__file__).resolve().parents[1]
SETTINGS = Settings(_env_file=None, model_api_key="test-key", model_name="primary/m:free", reasoning_effort="low")


def load_eval_cases(filename: str) -> list[dict]:
    lines = (BACKEND_DIR / "evals" / filename).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _grade(eval_cases, handler, baseline=None):
    from evals.run_reading_eval import evaluate_readings

    with patch("app.llm.chat", fake_chat(handler)):
        return asyncio.run(evaluate_readings(eval_cases, SETTINGS, baseline=baseline))


def _always_reads(**reading):
    def handler(req):
        return chat_response(raw_reading(**reading))

    return handler


def _load_reading_cases():
    cases = {row["case_id"]: row for row in load_eval_cases("reading_cases.jsonl")}
    assert len(cases) >= 20
    return cases


def _check_accuracy_and_changed_cases_against_a_baseline():
    subset = [
        {
            "case_id": "R1",
            "query": "ورشة بايثون مجانية",
            "evaluation_time": "2026-10-18T12:00:00+03:00",
            "expected": {"opportunity_types": ["workshop"], "max_budget_sar": 0.0},
        },
        {
            "case_id": "R2",
            "query": "دورة في جدة",
            "evaluation_time": "2026-10-18T12:00:00+03:00",
            "expected": {"opportunity_types": ["course"], "location_preference": ["جدة"]},
        },
    ]

    def subset_handler(req):
        user_q = json.loads(json.loads(req.content)["messages"][1]["content"])["request"]
        return chat_response(
            raw_reading(opportunity_types=["workshop"], max_budget_sar=0.0, topic="Python")
            if "بايثون" in user_q
            else raw_reading(opportunity_types=["workshop"], cities=["الرياض"])
        )

    report = _grade(subset, subset_handler, baseline={"R1": False, "R2": True})
    assert report["field_accuracy"]["opportunity_types"] == {"passed": 1, "total": 2, "accuracy": 0.5} or (
        report["field_accuracy"]["opportunity_types"]["passed"] == 1
        and report["field_accuracy"]["opportunity_types"]["total"] == 2
    )
    assert report["field_accuracy"]["max_budget_sar"]["passed"] == 1 and report["changed_cases"] == ["R1", "R2"]


def _check_attendance_modes_compare_as_a_set(cases):
    for modes, expected_pass in (([], 0), (["online"], 0), (["in_person", "hybrid"], 1), (["hybrid", "in_person"], 1)):
        graded = _grade([cases["READ-05"]], _always_reads(opportunity_types=["workshop"], delivery_modes=modes))
        assert graded["passed"] == expected_pass


def _check_a_clarification_passes_only_for_its_own_reason(cases):
    reasons = ["not_a_search", "which_opportunity", "their_location", "their_own_dates", "unsupported"]
    for cid, reason in (("READ-32", "unsupported"), ("READ-35", "their_location")):
        quote = cases[cid]["query"]
        for given in reasons:
            graded = _grade([cases[cid]], _always_reads(clarify={"reason": given, "quote": quote}))
            assert graded["passed"] == int(given == reason), (cid, given)
        assert _grade([cases[cid]], _always_reads())["passed"] == 0, cid


def _check_list_fields_compare_in_any_order():
    from evals.run_reading_eval import _check_field

    filters = EffectiveFilters(
        opportunity_types=["course", "workshop"],
        delivery_modes=["hybrid", "in_person"],
        location_preference=["جدة", "الرياض"],
    )
    for field, value in (
        ("opportunity_types", ["workshop", "course"]),
        ("delivery_modes", ["in_person", "hybrid"]),
        ("location_preference", ["الرياض", "جدة"]),
    ):
        assert _check_field(Asked(filters=filters), field, value)[0] is True


def test_reading_eval_reports_accuracy_and_set_comparison():
    cases = _load_reading_cases()
    _check_accuracy_and_changed_cases_against_a_baseline()
    _check_attendance_modes_compare_as_a_set(cases)
    _check_a_clarification_passes_only_for_its_own_reason(cases)
    _check_list_fields_compare_in_any_order()


def test_reading_eval_sends_saved_interests_and_grades_their_rewrites():
    cases = {
        row["case_id"]: row for row in load_eval_cases("reading_cases.jsonl") if row["category"] == "saved_interests"
    }
    assert len(cases) >= 4 and all(
        "interest_terms" in str(row["expected"]) or "terms_excludes" in row["expected"] for row in cases.values()
    )
    case, sent = cases["READ-44"], []

    def live(rewrites):
        def handler(req):
            sent.append(json.loads(json.loads(req.content)["messages"][1]["content"]))
            return chat_response(raw_reading(opportunity_types=["workshop"], interest_search_terms=rewrites))

        return _grade([case], handler)

    assert live(["بايثون", "Python"])["passed"] == 1
    assert sent[0] == {"request": case["query"], "saved_interests": case["profile"]["interests"]}
    assert "python" in live(["بايثون"])["cases"][0]["mismatches"]["interest_terms_contains"], "no English spelling"


def test_every_expectation_in_the_reading_cases_can_be_graded():
    from evals.run_reading_eval import _check_field

    for case in _load_reading_cases().values():
        for field, expected in case["expected"].items():
            _check_field(Asked(), field, expected)
