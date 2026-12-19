import os
from pathlib import Path
import subprocess
import sys


BACKEND_DIR = Path(__file__).resolve().parents[1]


PHOENIX_MISSING = """
import sys
sys.modules["phoenix"] = None
sys.modules["phoenix.otel"] = None
"""


def _run_offline_subprocess(code: str, extra_env: dict[str, str]):
    return subprocess.run(
        [sys.executable, "-c", PHOENIX_MISSING + code],
        cwd=str(BACKEND_DIR),
        env={**os.environ, "FURSAH_PHOENIX_INSTRUMENT": "none", **extra_env},
        capture_output=True,
        text=True,
        check=False,
    )


def test_offline_tracing_and_disabled_imports():
    res_ok = _run_offline_subprocess(
        """
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from app.infrastructure.observability import setup_observability, start_span

assert setup_observability(export=False) == []
memory = InMemorySpanExporter()
trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(memory))
with start_span("offline.test", ok=True):
    pass
spans = memory.get_finished_spans()
assert len(spans) == 1 and spans[0].name == "offline.test"
""",
        {"FURSAH_PHOENIX_ENABLED": "true"},
    )
    assert res_ok.returncode == 0, res_ok.stderr

    res_err = _run_offline_subprocess(
        """
from app.infrastructure.observability import setup_observability

try:
    setup_observability(export=True)
except RuntimeError as exc:
    assert "requirements-observability.txt" in str(exc)
else:
    raise AssertionError("Expected RuntimeError when phoenix is missing with export=True")
""",
        {"FURSAH_PHOENIX_ENABLED": "true"},
    )
    assert res_err.returncode == 0, res_err.stderr

    res_disabled = _run_offline_subprocess(
        """
sys.modules["opentelemetry.sdk"] = None
from app.infrastructure.observability import setup_observability

assert setup_observability(export=True) == []
""",
        {"FURSAH_PHOENIX_ENABLED": "false"},
    )
    assert res_disabled.returncode == 0, res_disabled.stderr
