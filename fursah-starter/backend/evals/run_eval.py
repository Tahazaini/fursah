"""Day 4 · 2.3: send every case in dev_cases.jsonl to your app and grade the answers.

    cd fursah-starter/backend
    python -m evals.run_eval --label baseline

In-process evaluation: your FastAPI app (`app.main:app`, or --app module:attribute) is
started with its own lifespan, and each case is POSTed to /api/v1/discover through
httpx's ASGI transport. No network and no server process, but the same route, request
validation, dependencies and startup code as the UI. FURSAH_EVALUATION_TIME is set from
the cases, exactly as the hidden test set is graded.

Each case is wrapped in an `eval.case` span: a failing case prints its trace_id, which you
can open in Phoenix (Traces tab, filter: trace_id == "<trace_id>").
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import inspect
import os
import sys
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any

import httpx
from app.infrastructure.config import get_settings
from fastapi.responses import JSONResponse
from opentelemetry import trace

from evals import case_files
from evals.case_files import BACKEND
from evals.case_run import Run, run_suite, start_watchdog
from evals.case_verdict import OUTCOME_ORDER
from evals.in_process_app import spans_in_memory


def passed_every_run(outcomes: dict[str, list[str]]) -> list[str]:
    """pass^k: the cases that passed on every one of their k runs. Passing 2 runs out of 3 is not reliable."""
    return [case_id for case_id, runs in outcomes.items() if runs and all(outcome == "PASS" for outcome in runs)]


def pass_k_line(outcomes: dict[str, list[str]], repeats: int) -> str:
    """The pass^k summary. A case no grader measured is left out of the count and reported beside it."""
    measured = {
        case_id: runs for case_id, runs in outcomes.items() if any(outcome != "NOT EVALUATED" for outcome in runs)
    }
    skipped = len(outcomes) - len(measured)
    line = f"pass^{repeats}: {len(passed_every_run(measured))}/{len(measured)} cases passed all {repeats} runs"
    return line + (f" ({skipped} not evaluated)" if skipped else "")


def load_app(spec: str):
    module, _, attribute = spec.partition(":")
    return getattr(importlib.import_module(module), attribute or "app")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default=str(BACKEND / "evals" / "dev_cases.jsonl"))
    parser.add_argument("--graders", default="evals.graders", help="module that defines GRADERS")
    parser.add_argument("--app", default="app.main:app", help="your FastAPI app, if you moved it")
    parser.add_argument("--label", default="", help="e.g. baseline or after-fix-1")
    parser.add_argument("--only", default="", help="comma-separated case IDs, e.g. DEV-03,DEV-07")
    parser.add_argument(
        "--repeats",
        type=int,
        default=1,
        help="runs per case, e.g. 3 against a live model, whose answers vary between runs",
    )
    parser.add_argument("--project", default="fursah-eval", help="Phoenix project for these traces")
    parser.add_argument(
        "--results-dir",
        default=str(BACKEND / "evals" / "results"),
        help="directory where the JSONL results file is written",
    )
    parser.add_argument(
        "--case-timeout", type=float, default=100, help="seconds per case; 100 matches how long the UI waits"
    )
    return parser.parse_args()


def _cases_and_clock(args: argparse.Namespace) -> tuple[list[dict], str]:
    """Load the cases, and return them with the one instant they were labelled at.

    The run always uses that instant. It is compared with what the app uses when started normally
    (the environment or backend/.env), so the UI and the evaluation do not silently disagree.
    """
    print(f"Evaluation cases: {case_files.shown(Path(args.cases))}")
    cases = case_files.load_cases(
        Path(args.cases), case_files.named(args.only), extra_fields=("profile", "constraints")
    )
    times = {c["evaluation_time"] for c in cases}
    if len(times) != 1:
        raise SystemExit(f"All cases must share one evaluation_time (the API reads it once per server): {times}")
    case_time = times.pop()
    configured = get_settings().evaluation_time
    if configured is None:
        print(
            f"Note: FURSAH_EVALUATION_TIME is blank, so your app uses the real clock when started normally.\n"
            f"      This run uses the cases' instant {case_time}. For the UI to behave the same, add to backend/.env:\n"
            f"      FURSAH_EVALUATION_TIME={case_time}\n"
        )
    elif configured != datetime.fromisoformat(case_time):
        print(
            f"Warning: your app is configured with FURSAH_EVALUATION_TIME={configured.isoformat()},\n"
            f"         but the cases were labelled at {case_time}. This run uses {case_time};\n"
            f"         the UI will disagree until you set the same value in backend/.env.\n"
        )
    return cases, case_time


def _checked_repeats(repeats: int) -> int:
    """A live model does not answer the same way twice, so one pass proves little: --repeats 3 runs each case 3 times."""
    if repeats < 1:
        raise SystemExit("--repeats must be 1 or more")
    if repeats == 1:
        print(
            "Note: a live model's answers vary between runs. Add --repeats 3 to see how many cases pass every time.\n"
        )
    return repeats


def _trace_to_memory() -> tuple[Any, bool]:
    """Keep spans in memory for the graders, and send them to Phoenix too when it is running, to inspect failures."""
    endpoint = get_settings().phoenix_endpoint
    try:
        httpx.get(endpoint.split("/v1/")[0], timeout=2)
        phoenix_up = True
    except httpx.HTTPError:
        phoenix_up = False
        print(
            f"Phoenix is not reachable at {endpoint}: grading continues, but traces are not saved.\n"
            f"Start it with `phoenix serve` to open failing cases in Phoenix.\n"
        )
    return spans_in_memory(export=phoenix_up), phoenix_up


def _record_crashes(app) -> list[str]:
    """The app's own handler turns any exception into a generic 500 (right for production).
    Record the exception first, so a crash shows its real cause here."""
    app_errors: list[str] = []
    original_handler = app.exception_handlers.get(Exception)

    async def record_exception(request, exc):
        app_errors.append(f"{type(exc).__name__}: {exc}")
        if original_handler is None:
            return JSONResponse({"message": "Internal Server Error"}, status_code=500)
        result = original_handler(request, exc)
        return await result if inspect.isawaitable(result) else result

    app.exception_handlers[Exception] = record_exception
    return app_errors


def _print_summary(run: Run) -> None:
    print(f"\n{'metric':30} {'score':>6} {'n':>3}  failing cases")
    for metric in sorted(run.scores):
        values = run.scores[metric]
        print(f"{metric:30} {mean(values):6.2f} {len(values):3}  {', '.join(dict.fromkeys(run.failures[metric]))}")
    counts = ", ".join(f"{run.outcomes[o]} {o}" for o in OUTCOME_ORDER if run.outcomes[o])
    print(f"\n{len(run.cases)} cases{f' x {run.repeats} runs' if run.repeats > 1 else ''}: " + counts)
    if run.repeats > 1:
        print(pass_k_line(run.runs_by_case, run.repeats))
    print(f"Results: {run.out_display}   Traces: Phoenix project '{run.args.project}', run '{run.label}'")
    if run.phoenix_up:
        print('Open a failing case: Phoenix -> Traces -> filter: trace_id == "<trace_id>"')


def _prepared_run(args: argparse.Namespace) -> Run:
    """Everything the run needs, built in the order the app requires.

    The environment is set before the app is loaded: the app reads its settings when it is imported.
    """
    cases, case_time = _cases_and_clock(args)
    os.environ["FURSAH_EVALUATION_TIME"] = case_time
    os.environ["FURSAH_PHOENIX_ENABLED"] = "true"
    os.environ["FURSAH_PHOENIX_PROJECT"] = args.project
    repeats = _checked_repeats(args.repeats)
    memory, phoenix_up = _trace_to_memory()
    app = load_app(args.app)
    out_dir = Path(args.results_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Run(
        args,
        cases,
        repeats,
        app,
        importlib.import_module(args.graders).GRADERS,
        memory,
        phoenix_up,
        label=args.label or stamp,
        out_path=out_dir / f"{stamp}{'-' + args.label if args.label else ''}.jsonl",
        app_errors=_record_crashes(app),
    )


def main() -> None:
    """Run every case and exit with status 1 unless each one was graded and passed."""
    run = _prepared_run(_parse_args())
    start_watchdog(run)
    asyncio.run(run_suite(run))
    trace.get_tracer_provider().force_flush()
    _print_summary(run)
    if run.outcomes["GRADER ERROR"]:
        print("\nSome graders raised or returned invalid scores: fix them before reading the table.")
        sys.exit(1)
    if any(run.outcomes[name] for name in ("FAIL", "ERROR", "PROTOCOL ERROR", "TIMEOUT")):
        sys.exit(1)
    if run.outcomes["NOT EVALUATED"] == len(run.cases) * run.repeats:
        print("\nNo case was evaluated: every grader returned None.")
        sys.exit(1)


if __name__ == "__main__":
    main()
