"""Run evals.run_eval with the offline stand-in model (evals/offline_reader.py).

    cd fursah-starter/backend
    python -m evals.run_offline --label offline
    python -m evals.run_offline --cases evals/team_cases.jsonl

Same arguments as run_eval. No key and no network: the stand-in answers in
place of OpenRouter, below ModelClient, so the client, its LLM span and its
schema check still run. Use it to measure everything after the model; use
run_eval with your key to measure the model's reading too.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

os.environ.setdefault("OPENROUTER_API_KEY", "offline-stand-in")
os.environ.setdefault("FURSAH_MODEL", "offline/rule-reader")

from app.clock import CLASSROOM_NOW  # noqa: E402
from app.llm import client as model_client  # noqa: E402
from evals import offline_reader  # noqa: E402


def _offline_post(self, body: dict, allow_fallback: bool = True) -> dict:
    self.calls += 1
    return offline_reader.chat_reply(body["messages"], CLASSROOM_NOW.date())


def main() -> None:
    model_client.ModelClient._post = _offline_post
    from evals import run_eval

    if "--label" not in sys.argv:
        sys.argv += ["--label", "offline"]
    run_eval.main()


if __name__ == "__main__":
    main()
