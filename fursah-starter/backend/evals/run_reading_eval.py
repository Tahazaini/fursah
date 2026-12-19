from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.availability import RIYADH
from app.data import catalog_cities
from app.infrastructure.config import Settings, get_settings
from app.interpretation import Asked, terms
from app.llm import setup_problem
from app.reading import read_request

from evals import case_files
from evals.case_files import BACKEND


def _same_members(actual: Any, expected: Any) -> tuple[bool, str] | None:
    """Compare two collections whatever their order, or None when their items cannot go in a set."""
    try:
        got, wanted = set(actual), set(expected)
    except TypeError:
        return None
    return got == wanted, f"expected {sorted(wanted, key=str)!r}, got {sorted(got, key=str)!r}"


def _check_value(actual: Any, field: str, expected: Any) -> tuple[bool, str]:
    """Compare one filter of the reading with the case, in the form the case file writes it (dates as ISO text, lists)."""
    if isinstance(actual, date):
        got = actual.isoformat()
    elif isinstance(actual, (tuple, frozenset, list)) and isinstance(expected, (list, tuple, set, frozenset)):
        unordered = _same_members(actual, expected)
        if unordered is not None:
            return unordered
        got = list(actual)
    elif isinstance(actual, (tuple, frozenset)):
        got = list(actual)
    else:
        got = actual
    return got == expected, f"expected {expected!r}, got {got!r}"


def _check_field(qv: Asked, field: str, expected: Any) -> tuple[bool, str]:
    """Whether the reading meets one expectation of a case, and why not.

    terms_contains looks in the search words of the subject, interest_terms_contains in those of the rewritten interests.
    """
    if field in ("terms_contains", "interest_terms_contains"):
        have = terms(" ".join(qv.subjects if field == "terms_contains" else qv.interest_terms))
        missing = [t for t in expected if t not in have]
        return not missing, f"missing terms {missing}" if missing else ""
    if field == "terms_excludes":
        present = [t for t in expected if t in terms(" ".join(qv.subjects))]
        return not present, f"unexpected terms {present}" if present else ""
    if field == "clarification_for":
        got = qv.clarify_reason
        return got == expected, f"expected the {expected} question, got {got or 'none'!r}"
    return _check_value(getattr(qv if hasattr(qv, field) else qv.filters, field), field, expected)


async def _case_result(
    case: Mapping[str, Any], settings: Settings, field_stats: dict[str, dict[str, int]]
) -> dict[str, Any]:
    """Read one case and check every expected field, counting each field once in field_stats."""
    case_id = case["case_id"]
    today = datetime.fromisoformat(case["evaluation_time"]).astimezone(RIYADH).date()
    error = ""
    mismatches: dict[str, str] = {}
    for field in case["expected"]:
        field_stats[field]["total"] += 1
    try:
        interests = (case.get("profile") or {}).get("interests") or ()
        qv = await read_request(
            case["query"], settings, today=today, cities=catalog_cities(settings.data_dir), interests=interests
        )
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        mismatches = dict.fromkeys(case["expected"], error)
    else:
        for field, expected in case["expected"].items():
            ok, reason = _check_field(qv, field, expected)
            if ok:
                field_stats[field]["passed"] += 1
            else:
                mismatches[field] = reason
    return {"case_id": case_id, "passed": not mismatches, "mismatches": mismatches, "error": error}


async def evaluate_readings(
    cases: Sequence[Mapping[str, Any]], settings: Settings, *, baseline: Mapping[str, bool] | None = None
) -> dict[str, Any]:
    """Run read_request across reading_cases and report per-field accuracy and changed cases."""
    field_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"passed": 0, "total": 0})
    results = [await _case_result(case, settings, field_stats) for case in cases]

    changed_cases = [
        row["case_id"]
        for row in results
        if baseline is not None and row["case_id"] in baseline and bool(baseline[row["case_id"]]) != row["passed"]
    ]
    return {
        "total": len(results),
        "passed": sum(1 for row in results if row["passed"]),
        "field_accuracy": dict(field_stats),
        "cases": results,
        "changed_cases": changed_cases,
    }


def main() -> None:
    """CLI entrypoint for evaluating request-reading accuracy against reading_cases.jsonl."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default=str(BACKEND / "evals" / "reading_cases.jsonl"))
    parser.add_argument("--model", default="")
    parser.add_argument("--compare", default="")
    parser.add_argument("--save", default="")
    args = parser.parse_args()

    cases = case_files.load_cases(Path(args.cases))
    base_settings = get_settings()
    settings = base_settings.model_copy(update={"model_name": args.model} if args.model else {})
    if problem := setup_problem(settings):
        raise SystemExit(f"The reading eval calls the live model: {problem}.")

    baseline_map: dict[str, bool] | None = None
    if args.compare:
        prev = json.loads(Path(args.compare).read_text(encoding="utf-8"))
        baseline_map = {row["case_id"]: bool(row["passed"]) for row in prev.get("cases", [])}

    report = asyncio.run(evaluate_readings(cases, settings, baseline=baseline_map))
    if args.save:
        Path(args.save).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Reading eval (model={settings.model_name}): {report['passed']}/{report['total']} passed")
    print(f"{'field':24s} {'passed':>6s} {'total':>5s} {'acc':>7s}")
    for field, counts in sorted(report["field_accuracy"].items()):
        acc = 100.0 * counts["passed"] / max(1, counts["total"])
        print(f"{field:24s} {counts['passed']:6d} {counts['total']:5d} {acc:6.1f}%")
    failing = [row for row in report["cases"] if not row["passed"]]
    if failing:
        print("\nFailing cases:")
        for row in failing:
            print(f"  {row['case_id']}: {row['mismatches']}")
    if report["changed_cases"]:
        print(f"\nChanged vs baseline: {', '.join(report['changed_cases'])}")
    if failing:
        sys.exit(1)


if __name__ == "__main__":
    main()
