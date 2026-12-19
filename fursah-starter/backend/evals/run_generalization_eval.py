"""End-to-end generalization evaluation harness (regression + unseen + abstention + OOD)."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.infrastructure.config import get_settings
from app.infrastructure.errors import FursahError
from app.infrastructure.observability import start_span
from app.embeddings import vectors_path
from app import llm
from app.data import decode
from prepare.build import prepare, prepare_embeddings

from evals import case_files
from evals.case_files import BACKEND
from evals.in_process_app import client_for, output_hidden, spans_in_memory
from evals.raw_auditor import IndependentRawAuditor

PROJECT_ROOT = BACKEND.parent


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * q))))
    return ordered[idx]


def _build_augmented_data_dir(dest: Path, vectors: Path | None) -> Path:
    raw_dir = dest / "raw"
    prep_dir = dest / "prepared"
    raw_dir.mkdir(parents=True, exist_ok=True)
    prep_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_ROOT / "data/profile-options.json", dest / "profile-options.json")

    with (PROJECT_ROOT / "data/raw/raw_opportunities.csv").open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        base_rows = list(reader)

    ood_rows = json.loads((BACKEND / "evals/ood_records.json").read_text(encoding="utf-8"))
    all_rows = base_rows + ood_rows
    out_csv = raw_dir / "raw_opportunities.csv"
    with out_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_rows)

    if vectors and vectors.is_file():
        shutil.copy2(vectors, prep_dir / "embeddings.npz")
    return out_csv


@dataclass
class _Tally:
    """Running totals for one eval run."""

    slice_pass: Counter = field(default_factory=Counter)
    slice_total: Counter = field(default_factory=Counter)
    false_accepts: int = 0
    abstention_total: int = 0
    audit_violations: int = 0
    errors: int = 0
    total_cost: float = 0.0
    case_latencies_ms: list[float] = field(default_factory=list)
    stage_latencies: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    failures: list[str] = field(default_factory=list)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default=str(BACKEND / "evals/generalization_cases.jsonl"))
    parser.add_argument("--only", default="")
    parser.add_argument("--vectors", default="", help="Vectors file: used when it exists, else built and saved here.")
    parser.add_argument("--model", default="")
    parser.add_argument("--case-timeout", type=float, default=30.0)
    return parser.parse_args()


def _configure_environment(args: argparse.Namespace, data_dir: Path, evaluation_time: str) -> None:
    """Point the app at the augmented data and this run's settings. Must run before the app is imported."""
    os.environ["FURSAH_DATA_DIR"] = str(data_dir)
    os.environ["FURSAH_EVALUATION_TIME"] = evaluation_time
    os.environ["FURSAH_PHOENIX_ENABLED"] = "true"
    if args.model:
        os.environ["FURSAH_MODEL_NAME"] = args.model


async def _prepare_data(args: argparse.Namespace) -> None:
    """Prepare the augmented corpus, with the pages that are stored already extracted, and unless --vectors supplied
    them, embed it."""
    settings = get_settings()
    pages = json.loads((BACKEND / "evals/ood_prepared_pages.json").read_text(encoding="utf-8"), object_hook=decode)
    count = prepare(settings, extracted=pages)
    print(f"Prepared {count} records")
    if problem := llm.setup_problem(settings):
        raise SystemExit(f"The generalization eval calls the live model: {problem}.")
    if vectors_path(settings).is_file():
        return
    try:
        await prepare_embeddings(settings)
    except FursahError as exc:
        raise SystemExit(f"No embeddings were prepared. {exc.for_operator()}") from None
    if args.vectors:
        Path(args.vectors).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(vectors_path(settings), args.vectors)


async def _post_case(client, case: dict, index: int, memory, case_timeout: float, tally: _Tally):
    """Send one case and record its timings and cost. Returns None when the app did not answer.

    The first case pays for warm-up, so its timings are left out.
    """
    memory.clear()
    warm = index > 0
    payload = {
        "request_id": case["case_id"],
        "query": case["query"],
        "profile": case.get("profile") or {},
        "constraints": case.get("constraints") or {},
    }
    started = time.perf_counter()
    with start_span("eval.case", **{"eval.case_id": case["case_id"]}) as root:
        try:
            with output_hidden():
                reply = await asyncio.wait_for(client.post("/api/v1/discover", json=payload), case_timeout)
        except Exception as exc:
            tally.errors += 1
            tally.slice_total[case["slice"]] += 1
            tally.failures.append(f"{case['case_id']}: exception {exc}")
            return None
        if warm:
            tally.case_latencies_ms.append((time.perf_counter() - started) * 1000)
        trace_id = root.get_span_context().trace_id
        for span in memory.get_finished_spans():
            if span.context.trace_id != trace_id:
                continue
            if warm:
                tally.stage_latencies[span.name].append((span.end_time - span.start_time) / 1e6)
            cost = span.attributes.get("llm.cost.total")
            if isinstance(cost, (int, float)):
                tally.total_cost += float(cost)
    return reply


def _audit_violations(case: dict, cards: list[dict], auditor, eval_dt: datetime) -> list[str]:
    """What the independent reading of the raw announcements says is wrong with the recommended sources."""
    violations: list[str] = []
    for card in cards:
        ok_raw, found = auditor.audit_group_sources(card.get("source_ids") or [], eval_dt, case.get("constraints"))
        if not ok_raw:
            violations.extend(found)
    return violations


def _miss(expected: dict, got_status: str, cards: list[dict]) -> str | None:
    """Why the reply does not meet what the case expects, or None when it does."""
    if got_status != expected["status"]:
        return f"expected {expected['status']}, got {got_status}"
    if got_status != "ok":
        return None
    shown = {source_id for card in cards for source_id in (card.get("source_ids") or [])}
    excluded = sorted(shown & set(expected.get("excluded_source_ids") or {}))
    if excluded:
        return f"recommended {excluded}, which the case excludes"
    acceptable = set(expected.get("acceptable_source_ids") or [])
    if acceptable and not shown & acceptable:
        return f"recommended {sorted(shown)}, none of the acceptable {sorted(acceptable)}"
    return None if cards else "status ok with no recommendation"


def _grade_case(case: dict, reply, auditor, eval_dt: datetime, tally: _Tally) -> None:
    """Compare one reply with what the case expects, and audit every recommended source against the raw text."""
    label = f"{case['case_id']} ({case['slice']})"
    tally.slice_total[case["slice"]] += 1
    if reply.status_code != 200:
        tally.errors += 1
        tally.failures.append(f"{label}: HTTP {reply.status_code} {reply.text[:120]}")
        return
    body = reply.json()
    got_status = body.get("status")
    if got_status == "error":
        tally.errors += 1
        tally.failures.append(f"{label}: error {body.get('error_code')}")
        return
    expected = case["expected"]
    cards = body.get("recommendations") or []
    if expected["status"] in {"no_match", "needs_info"}:
        tally.abstention_total += 1
        tally.false_accepts += got_status == "ok"
    violations = _audit_violations(case, cards, auditor, eval_dt) if got_status == "ok" else []
    tally.audit_violations += len(violations)
    problems = [
        text for text in (_miss(expected, got_status, cards), f"audit: {violations}" if violations else None) if text
    ]
    if not problems:
        tally.slice_pass[case["slice"]] += 1
    else:
        tally.failures.append(f"{label}: " + "; ".join(problems))


async def _run_cases(cases: list[dict], memory, auditor, eval_dt: datetime, case_timeout: float, tally: _Tally) -> None:
    """Start the app once, as a server would, and send every case through its real route.

    The app is imported here, after the environment is set: it reads its settings when it is imported.
    """
    from app.main import app

    async with client_for(app) as client:
        for index, case in enumerate(cases):
            reply = await _post_case(client, case, index, memory, case_timeout, tally)
            if reply is not None:
                _grade_case(case, reply, auditor, eval_dt, tally)


def _print_summary(tally: _Tally) -> None:
    total_cases = sum(tally.slice_total.values())
    total_passed = sum(tally.slice_pass.values())
    print("\n=== Generalization Eval Summary ===")
    for name, total in tally.slice_total.items():
        print(f"  {name:18s}: {tally.slice_pass[name]:2d}/{total:2d} ({100.0 * tally.slice_pass[name] / total:5.1f}%)")
    print(
        f"  OVERALL           : {total_passed:2d}/{total_cases:2d} ({100.0 * total_passed / max(1, total_cases):5.1f}%)"
    )
    print(
        f"  False accepts     : {tally.false_accepts}/{tally.abstention_total} "
        f"({100.0 * tally.false_accepts / max(1, tally.abstention_total):.1f}%)"
    )
    print(f"  Availability and fee audit violations: {tally.audit_violations}")
    print(f"  Provider/HTTP err : {tally.errors}")
    latencies = tally.case_latencies_ms
    if latencies:
        print(
            f"  Warm E2E latency  : p50={statistics.median(latencies):.1f}ms p95={_pct(latencies, 0.95):.1f}ms max={max(latencies):.1f}ms"
        )
    for stage in (
        "resolve_constraints",
        "llm.chat",
        "llm.embed",
        "search_opportunities",
        "model.choose_action",
        "validate_evidence",
    ):
        vals = tally.stage_latencies.get(stage)
        if vals:
            print(
                f"    stage {stage:22s}: n={len(vals):2d} p50={statistics.median(vals):.1f}ms p95={_pct(vals, 0.95):.1f}ms"
            )
    print(f"  Recorded API cost : ${tally.total_cost:.5f}")
    if tally.failures:
        print("\nFailures:")
        for line in tally.failures:
            print("  -", line)


async def _execute(
    args: argparse.Namespace,
    cases: list[dict],
    auditor: IndependentRawAuditor,
    evaluation_time: str,
    tally: _Tally,
) -> None:
    """Prepare embeddings and run every case on one event loop so the shared HTTP client stays usable."""
    try:
        await _prepare_data(args)
        await _run_cases(
            cases,
            spans_in_memory(export=False),
            auditor,
            datetime.fromisoformat(evaluation_time),
            args.case_timeout,
            tally,
        )
    finally:
        await llm.close()


def main() -> None:
    """Run the cases and exit with status 1 when any of them fails."""
    args = _parse_args()
    cases = case_files.load_cases(
        Path(args.cases), case_files.named(args.only), extra_fields=("slice", "expected.status")
    )
    evaluation_time = cases[0]["evaluation_time"]
    tmp_dir = Path(tempfile.mkdtemp(prefix="fursah-gen-eval-"))
    try:
        raw_csv = _build_augmented_data_dir(tmp_dir, Path(args.vectors) if args.vectors else None)
        auditor = IndependentRawAuditor(raw_csv)
        _configure_environment(args, tmp_dir, evaluation_time)
        tally = _Tally()
        asyncio.run(_execute(args, cases, auditor, evaluation_time, tally))
        _print_summary(tally)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    if tally.failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
