"""Every case of one eval run: sent to the app inside its own span, graded, saved as a row and printed as a line."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.infrastructure.observability import start_span

from evals.case_files import BACKEND
from evals.case_reply import as_error, run_case, summarize
from evals.case_verdict import CaseSpans, Verdict, run_graders
from evals.in_process_app import client_for

WATCHDOG_GRACE_SECONDS = 10


@dataclass
class Run:
    """What one eval run shares between its steps: its inputs, its output file and its running totals."""

    args: argparse.Namespace
    cases: list[dict]
    repeats: int
    app: Any
    graders: list
    memory: Any
    phoenix_up: bool
    label: str
    out_path: Path
    app_errors: list[str]
    scores: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    failures: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    outcomes: Counter = field(default_factory=Counter)
    runs_by_case: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    case_in_flight: dict = field(default_factory=dict)

    @property
    def out_display(self) -> Path:
        return self.out_path.relative_to(BACKEND) if self.out_path.is_relative_to(BACKEND) else self.out_path


def _stop_blocked_run(run: Run, case_id: str) -> None:
    """Save the case as a timeout, say why on the real stdout (a running case redirects sys.stdout), and end the process."""
    timeout = run.args.case_timeout
    why = (
        f"{case_id} blocked the event loop for over {timeout + WATCHDOG_GRACE_SECONDS:.0f}s, so its "
        f"{timeout:.0f}s deadline could not stop it. Look for blocking calls inside "
        f"async code (time.sleep, requests, heavy loops): use their async versions."
    )
    with run.out_path.open("a", encoding="utf-8") as out:
        out.write(json.dumps({"case_id": case_id, "outcome": "TIMEOUT", "timeout": why}, ensure_ascii=False) + "\n")
    print(
        f"{case_id:7} TIMEOUT   (blocking code)\n        {why}\n"
        f"Run stopped: the remaining cases were not run. Results so far: {run.out_display}",
        file=sys.__stdout__,
        flush=True,
    )
    os._exit(3)


def start_watchdog(run: Run) -> None:
    """Stop the process when a case blocks the event loop past its timeout and the grace period.

    Code that blocks the loop (time.sleep, synchronous HTTP, heavy CPU inside async code) cannot be
    cancelled by asyncio, so the case's own deadline never fires.
    """

    def watchdog():
        while True:
            time.sleep(0.5)
            case_id, started = run.case_in_flight.get("case"), run.case_in_flight.get("started")
            if case_id and time.monotonic() - started > run.args.case_timeout + WATCHDOG_GRACE_SECONDS:
                _stop_blocked_run(run, case_id)

    threading.Thread(target=watchdog, daemon=True).start()


async def _answer(run: Run, client, case: dict) -> tuple[Any, tuple | None]:
    """Send one case, giving up at the case timeout as the UI would."""
    timeout = run.args.case_timeout
    run.case_in_flight.update(case=case["case_id"], started=time.monotonic())
    try:
        return await asyncio.wait_for(run_case(client, case), timeout)
    except asyncio.TimeoutError:
        why = f"no reply within {timeout:.0f}s: the UI gives up at 100s (the workflow budget is 90s)"
        return as_error(case, why, "EVAL_TIMEOUT"), ("timeout", why)
    finally:
        run.case_in_flight.clear()


def _result_row(case: dict, trial: int, verdict: Verdict, response, trace_id: int, finished: list) -> dict:
    return {
        "case_id": case["case_id"],
        "trial": trial,
        "outcome": verdict.outcome,
        "trace_id": format(trace_id, "032x"),
        "sources": [r.source_ids for r in response.recommendations],
        "steps": [
            {
                "name": s.name,
                "ms": round((s.end_time - s.start_time) / 1e6, 2),
                "model": s.attributes.get("llm.model_name"),
                "cost": s.attributes.get("llm.cost.total"),
                "prompt_tokens": s.attributes.get("llm.token_count.prompt"),
                "completion_tokens": s.attributes.get("llm.token_count.completion"),
            }
            for s in finished
        ],
        "status": response.status.value,
        "message": summarize(response.message, 300),
        "execution_error": summarize(verdict.crash, 300) if verdict.crash else None,
        "protocol_error": summarize(verdict.protocol, 300) if verdict.protocol else None,
        "timeout": verdict.timed_out,
        "grader_errors": verdict.grader_errors,
        "grades": [g.__dict__ for g in verdict.grades],
    }


def _print_case(run: Run, tag: str, verdict: Verdict, response, trace_id: int) -> None:
    if verdict.outcome == "PASS":
        print(f"{tag} PASS")
        return
    trace_note = f"trace_id={format(trace_id, '032x')}" if run.phoenix_up else "(trace not saved)"
    print(f"{tag} {verdict.outcome}   {trace_note}")
    for g in verdict.failed:
        print(f"        {g.metric:28} {g.reason}")
    for error in verdict.grader_errors:
        print(f"        grader error: {error}")
    if verdict.crash:
        print(f"        execution error: {summarize(verdict.crash)}")
    elif verdict.timed_out:
        print(f"        timeout: {verdict.timed_out}")
    elif verdict.protocol:
        print(f"        protocol error: {summarize(verdict.protocol, 260)}")
    elif response.status.value == "error":
        print(f"        your app returned an error: {summarize(response.message)}")
    if verdict.outcome == "NOT EVALUATED":
        print("        every grader returned None: nothing was measured for this case")


def _verdict(run: Run, case: dict, response, problem: tuple | None, spans: CaseSpans) -> Verdict:
    """Grade the reply. A crash the app recorded wins over the generic error its own handler returned."""
    grades, grader_errors = run_graders(run.graders, case, response, spans)
    kind, why = problem or (None, None)
    return Verdict(
        grades,
        grader_errors,
        crash=run.app_errors[-1] if run.app_errors else (why if kind == "execution" else None),
        protocol=why if kind == "protocol" else None,
        timed_out=why if kind == "timeout" else None,
    )


def _count(run: Run, case: dict, verdict: Verdict) -> None:
    for g in verdict.grades:
        run.scores[g.metric].append(g.score)
        if g.score < 1:
            run.failures[g.metric].append(case["case_id"])
    run.outcomes[verdict.outcome] += 1
    run.runs_by_case[case["case_id"]].append(verdict.outcome)


async def _run_one(run: Run, client, case: dict, trial: int, out) -> None:
    """Run one case once inside its own `eval.case` span, grade it, save its row and print its line."""
    run.memory.clear()
    run.app_errors.clear()
    with start_span(
        "eval.case",
        **{
            "eval.case_id": case["case_id"],
            "eval.run": run.label,
            "eval.trial": trial,
            "eval.clock": case["evaluation_time"],
        },
    ) as root:
        response, problem = await _answer(run, client, case)
        trace_id = root.get_span_context().trace_id
        finished = sorted(
            (s for s in run.memory.get_finished_spans() if s.context.trace_id == trace_id), key=lambda s: s.start_time
        )
        spans = CaseSpans(
            [(s.name, {k: list(v) if isinstance(v, tuple) else v for k, v in s.attributes.items()}) for s in finished]
        )
        verdict = _verdict(run, case, response, problem, spans)
        root.set_attribute("eval.outcome", verdict.outcome)
        root.set_attribute("eval.failed_metrics", [g.metric for g in verdict.failed])
        root.set_attribute("output.value", response.status.value)

    _count(run, case, verdict)
    out.write(json.dumps(_result_row(case, trial, verdict, response, trace_id, finished), ensure_ascii=False) + "\n")
    out.flush()
    tag = f"{case['case_id']:7}" + (f" run {trial}/{run.repeats}" if run.repeats > 1 else "")
    _print_case(run, tag, verdict, response, trace_id)


async def run_suite(run: Run) -> None:
    """Start the app once and run every case, each as many times as the run repeats."""
    async with client_for(run.app) as client:
        with run.out_path.open("a", encoding="utf-8") as out:
            for case in run.cases:
                for trial in range(1, run.repeats + 1):
                    await _run_one(run, client, case, trial, out)
