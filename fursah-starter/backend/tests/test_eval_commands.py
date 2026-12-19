from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import httpx
import pytest

from app import llm
from model_fakes import reads_each_query_as_its_topic

REAL_CHAT, REAL_EMBED = llm.chat, llm.embed


BACKEND_DIR = Path(__file__).resolve().parents[1]


def _run_without_a_key(module: str, *args: str, **env: str) -> subprocess.CompletedProcess:
    unset = {"OPENROUTER_API_KEY": "", "FURSAH_MODEL_API_KEY": "", "FURSAH_PHOENIX_ENABLED": "false"}
    return subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=BACKEND_DIR,
        env={**os.environ, **unset, **env},
        capture_output=True,
        text=True,
        timeout=300,
    )


def _shipped_cases() -> list[dict]:
    text = (BACKEND_DIR / "evals" / "generalization_cases.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


class _Reply:
    status_code = 200

    def __init__(self, status: str, source_ids: list[str]):
        self._body = {"status": status, "recommendations": [{"source_ids": source_ids}] if source_ids else []}

    def json(self) -> dict:
        return self._body


class _NothingWrongInTheRawText:
    def audit_group_sources(self, source_ids, eval_time, constraints=None):
        return True, []


def _graded(case: dict, reply: _Reply):
    from evals.run_generalization_eval import _grade_case, _Tally

    tally = _Tally()
    _grade_case({"case_id": "C-1", "slice": "s", **case}, reply, _NothingWrongInTheRawText(), None, tally)
    return tally


_WANTS_A = {"expected": {"status": "ok", "acceptable_source_ids": ["SRC-A"]}}


def test_a_case_that_wants_a_match_fails_when_the_app_abstains():
    tally = _graded(_WANTS_A, _Reply("no_match", []))
    assert tally.failures == ["C-1 (s): expected ok, got no_match"] and tally.slice_pass["s"] == 0


def test_a_wrong_recommendation_fails():
    tally = _graded(_WANTS_A, _Reply("ok", ["SRC-B"]))
    assert tally.failures == ["C-1 (s): recommended ['SRC-B'], none of the acceptable ['SRC-A']"]


def test_a_right_recommendation_passes():
    tally = _graded(_WANTS_A, _Reply("ok", ["SRC-A", "SRC-B"]))
    assert (tally.failures, tally.slice_pass["s"]) == ([], 1)


def test_a_malformed_case_line_is_reported_in_one_line(tmp_path):
    cases = tmp_path / "team_cases.jsonl"
    cases.write_text('{"case_id": "T-1"\n', encoding="utf-8")
    proc = _run_without_a_key("evals.run_eval", "--cases", str(cases), "--results-dir", str(tmp_path))
    assert proc.returncode != 0
    assert "line 1 is not valid JSON" in proc.stderr and "Traceback" not in proc.stderr


@pytest.mark.parametrize(
    ("module", "line", "message"),
    [
        ("evals.run_eval", "null", "line 1 is not a case"),
        ("evals.run_reading_eval", '{"case_id": "R-1", "query": "ورشة"}', "is missing evaluation_time, expected"),
    ],
)
def test_an_incomplete_case_line_is_reported_in_one_line(tmp_path, module, line, message):
    cases = tmp_path / "team_cases.jsonl"
    cases.write_text(line + "\n", encoding="utf-8")
    proc = _run_without_a_key(module, "--cases", str(cases))
    assert proc.returncode != 0 and message in proc.stderr and "Traceback" not in proc.stderr


def test_a_missing_case_file_is_reported_in_one_line(tmp_path):
    proc = _run_without_a_key(
        "evals.run_eval", "--cases", str(tmp_path / "team_cases.jsonl"), "--results-dir", str(tmp_path)
    )
    assert proc.returncode != 0
    assert "Case file not found" in proc.stderr and "Traceback" not in proc.stderr


def test_the_reading_eval_without_a_key_stops_in_one_line():
    proc = _run_without_a_key("evals.run_reading_eval")
    assert proc.returncode != 0
    assert "The reading eval calls the live model: no API key is set" in proc.stderr and "Traceback" not in proc.stderr


def test_the_live_generalization_eval_without_a_key_stops_in_one_line():
    proc = _run_without_a_key("evals.run_generalization_eval")
    assert proc.returncode != 0
    assert "The generalization eval calls the live model: no API key is set" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_the_generalization_eval_with_a_vectors_file_but_no_key_stops_in_one_line(tmp_path):
    vectors = tmp_path / "embeddings.npz"
    vectors.write_bytes((BACKEND_DIR.parent / "data" / "prepared" / "embeddings.npz").read_bytes())
    proc = _run_without_a_key("evals.run_generalization_eval", "--vectors", str(vectors))
    assert proc.returncode != 0
    assert "The generalization eval calls the live model: no API key is set" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_preparing_embeddings_without_a_key_stops_in_one_line(tmp_path):
    data = tmp_path / "data"
    (data / "raw").mkdir(parents=True)
    for name in ("profile-options.json", "raw/raw_opportunities.csv"):
        (data / name).write_bytes((BACKEND_DIR.parent / "data" / name).read_bytes())
    proc = _run_without_a_key("prepare", "--embed", FURSAH_DATA_DIR=str(data))
    assert proc.returncode != 0 and "Prepared 1000 source records." in proc.stdout
    assert "No embeddings were prepared: no API key is set" in proc.stderr and "Traceback" not in proc.stderr


def test_a_case_missing_a_field_is_reported_with_its_id_and_line(tmp_path):
    cases = [
        json.loads(line)
        for line in (BACKEND_DIR / "evals" / "dev_cases.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    del cases[1]["evaluation_time"]
    path = tmp_path / "team.jsonl"
    path.write_text("\n".join(json.dumps(case, ensure_ascii=False) for case in cases), encoding="utf-8")
    proc = _run_without_a_key("evals.run_eval", "--cases", str(path), "--results-dir", str(tmp_path))
    assert proc.returncode != 0 and "Traceback" not in proc.stderr
    assert f"line 2 (case {cases[1]['case_id']}) is missing evaluation_time" in proc.stderr


def test_a_selected_case_is_graded_while_another_case_in_the_file_is_unfinished(tmp_path):
    lines = (BACKEND_DIR / "evals" / "dev_cases.jsonl").read_text(encoding="utf-8").splitlines()[:2]
    unfinished = json.loads(lines[1])
    del unfinished["evaluation_time"]
    path = tmp_path / "team.jsonl"
    path.write_text(lines[0] + "\n" + json.dumps(unfinished, ensure_ascii=False) + "\n", encoding="utf-8")
    chosen = _run_without_a_key(
        "evals.run_eval", "--cases", str(path), "--only", "DEV-01", "--results-dir", str(tmp_path)
    )
    assert "1 cases:" in chosen.stdout and "is missing" not in chosen.stderr, (
        chosen.stdout[-400:] + chosen.stderr[-400:]
    )
    everything = _run_without_a_key("evals.run_eval", "--cases", str(path), "--results-dir", str(tmp_path))
    assert everything.returncode != 0 and "line 2 (case DEV-02) is missing evaluation_time" in everything.stderr


@pytest.mark.parametrize(
    ("module", "case_file", "field", "extra"),
    [
        ("evals.run_eval", "dev_cases.jsonl", "profile", "--results-dir"),
        ("evals.run_eval", "dev_cases.jsonl", "constraints", "--results-dir"),
        ("evals.run_generalization_eval", "generalization_cases.jsonl", "slice", "--vectors"),
        ("evals.run_generalization_eval", "generalization_cases.jsonl", "expected.status", "--vectors"),
    ],
)
def test_every_field_an_eval_reads_is_reported_when_missing(tmp_path, module, case_file, field, extra):
    case = json.loads((BACKEND_DIR / "evals" / case_file).read_text(encoding="utf-8").splitlines()[0])
    parent, _, leaf = field.rpartition(".")
    del (case[parent] if parent else case)[leaf]
    path = tmp_path / "team.jsonl"
    path.write_text(json.dumps(case, ensure_ascii=False) + "\n", encoding="utf-8")
    proc = _run_without_a_key(module, "--cases", str(path), extra, str(tmp_path / "out"))
    assert proc.returncode != 0 and "Traceback" not in proc.stderr, proc.stderr[-400:]
    assert f"line 1 (case {case['case_id']}) is missing {field}" in proc.stderr


def test_a_generalization_case_may_leave_out_profile_and_constraints(tmp_path):
    from evals import case_files

    case = next(row for row in _shipped_cases() if row["case_id"] == "ABST-01")
    del case["profile"], case["constraints"]
    path = tmp_path / "team.jsonl"
    path.write_text(json.dumps(case, ensure_ascii=False) + "\n", encoding="utf-8")
    assert case_files.load_cases(path, extra_fields=("slice", "expected.status")) == [case]


def test_a_course_case_without_a_status_runs_when_the_chosen_grader_does_not_read_it(tmp_path):
    case = json.loads((BACKEND_DIR / "evals" / "dev_cases.jsonl").read_text(encoding="utf-8").splitlines()[0])
    del case["expected"]["status"]
    (tmp_path / "source_grader.py").write_text(
        "from evals.graders import grade_sources\nGRADERS = [grade_sources]\n", encoding="utf-8"
    )
    path = tmp_path / "team.jsonl"
    path.write_text(json.dumps(case, ensure_ascii=False) + "\n", encoding="utf-8")
    proc = _run_without_a_key(
        "evals.run_eval",
        "--cases",
        str(path),
        "--graders",
        "source_grader",
        "--results-dir",
        str(tmp_path / "out"),
        PYTHONPATH=os.pathsep.join([str(tmp_path), os.environ.get("PYTHONPATH", "")]),
    )
    assert "1 cases:" in proc.stdout and "is missing" not in proc.stderr, proc.stdout[-400:] + proc.stderr[-400:]


class _LoopBoundTransport(httpx.AsyncBaseTransport):
    def __init__(self, handler):
        self._handler = handler
        self._loop: asyncio.AbstractEventLoop | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        elif self._loop.is_closed():
            raise RuntimeError("Event loop is closed")
        elif self._loop is not loop:
            raise RuntimeError("Bound to a different event loop")
        return self._handler(request)


def test_generalization_eval_keeps_shared_http_client_on_open_loop_after_preparing_embeddings(monkeypatch, capsys):
    from evals import run_generalization_eval

    chat_handler = reads_each_query_as_its_topic()

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == llm.EMBED_URL:
            texts = json.loads(request.content)["input"]
            vector = [1.0] + [0.0] * 1023
            return httpx.Response(200, json={"data": [{"index": i, "embedding": vector} for i in range(len(texts))]})
        return chat_handler(request)

    def fake_http() -> httpx.AsyncClient:
        if llm._client is None:
            llm._client = httpx.AsyncClient(transport=_LoopBoundTransport(handler))
        return llm._client

    monkeypatch.setattr("app.llm.chat", REAL_CHAT)
    monkeypatch.setattr("app.llm.embed", REAL_EMBED)
    monkeypatch.setattr("app.llm._client", None)
    monkeypatch.setattr("app.llm._http", fake_http)
    monkeypatch.setattr("app.main.setup_observability", lambda *a, **kw: [])
    monkeypatch.setattr(
        run_generalization_eval,
        "spans_in_memory",
        lambda *, export: SimpleNamespace(clear=lambda: None, get_finished_spans=lambda: []),
    )
    monkeypatch.setattr(sys, "argv", ["run_generalization_eval", "--only", "DEV-01"])
    for var in (
        "FURSAH_DATA_DIR",
        "FURSAH_EVALUATION_TIME",
        "FURSAH_PHOENIX_ENABLED",
        "FURSAH_MODEL_NAME",
        "OPENROUTER_API_KEY",
    ):
        monkeypatch.setenv(var, "")
        monkeypatch.delenv(var)
    monkeypatch.setenv("FURSAH_MODEL_API_KEY", "test-key")

    try:
        run_generalization_eval.main()
    except SystemExit:
        pass

    output = capsys.readouterr().out
    assert "Provider/HTTP err : 0" in output, output
    assert "HTTP 500" not in output, output
    assert llm._client is None
