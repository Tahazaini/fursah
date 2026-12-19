import json
import os
from pathlib import Path
import subprocess
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _run_eval_module(args, env, timeout=None):
    return subprocess.run(
        [sys.executable, "-m", "evals.run_eval", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


REPEAT_THREE = ["--only", "DEV-01,DEV-02", "--repeats", "3", "--results-dir"]


def _assert_cases_that_no_grader_measured_are_left_out_of_the_count():
    from evals.run_eval import pass_k_line, passed_every_run

    assert passed_every_run({"A": ["PASS", "PASS", "PASS"], "B": ["PASS", "FAIL", "PASS"], "C": ["ERROR"]}) == ["A"]
    runs = {"A": ["PASS"] * 3, "B": ["PASS", "FAIL", "PASS"], "C": ["NOT EVALUATED"] * 3}
    assert pass_k_line(runs, 3) == "pass^3: 1/2 cases passed all 3 runs (1 not evaluated)"


def _assert_no_key_runs_each_case_three_times(tmp_path, live):
    proc = _run_eval_module([*REPEAT_THREE, str(tmp_path)], live, timeout=120)
    rows = [
        json.loads(line) for path in tmp_path.glob("*.jsonl") for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert sorted((row["case_id"], row["trial"]) for row in rows) == [
        (c, n) for c in ("DEV-01", "DEV-02") for n in (1, 2, 3)
    ]
    assert "pass^3: 0/2 cases passed all 3 runs" in proc.stdout, proc.stdout[-600:] + proc.stderr[-600:]


def _assert_graders_that_measure_nothing_fail_the_run(tmp_path, live):
    (tmp_path / "none_graders.py").write_text("GRADERS = [lambda case, response, spans: None]\n", encoding="utf-8")
    args = ["--only", "DEV-01", "--repeats", "2", "--graders", "none_graders", "--results-dir", str(tmp_path / "none")]
    unmeasured = _run_eval_module(args, {**live, "PYTHONPATH": str(tmp_path)}, timeout=120)
    assert unmeasured.returncode == 1 and "No case was evaluated" in unmeasured.stdout, (
        unmeasured.stdout[-600:] + unmeasured.stderr[-600:]
    )


def _assert_one_run_per_case_unless_asked(tmp_path, env):
    once = _run_eval_module(["--only", "DEV-01", "--results-dir", str(tmp_path / "once")], env, timeout=120)
    assert "pass^" not in once.stdout and "1 cases:" in once.stdout


def test_run_eval_repeats_each_case_and_reports_how_many_passed_every_run(tmp_path):
    _assert_cases_that_no_grader_measured_are_left_out_of_the_count()
    env = {**os.environ, "FURSAH_PHOENIX_ENDPOINT": "http://127.0.0.1:1/v1/traces"}
    live = {**env, "FURSAH_MODEL_API_KEY": "", "OPENROUTER_API_KEY": ""}
    _assert_no_key_runs_each_case_three_times(tmp_path, live)
    _assert_graders_that_measure_nothing_fail_the_run(tmp_path, live)
    _assert_one_run_per_case_unless_asked(tmp_path, live)


def test_a_case_that_failed_a_run_counts_in_the_pass_k_line_when_another_run_was_not_graded():
    from evals.run_eval import pass_k_line

    line = pass_k_line({"A": ["FAIL", "NOT EVALUATED"], "B": ["PASS", "PASS"]}, 2)
    assert line.startswith("pass^2: 1/2 cases passed all 2 runs")
