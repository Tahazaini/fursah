"""`python -m prepare`: rebuild the prepared opportunities; `--embed` also rebuilds the vectors."""

from __future__ import annotations

import argparse
import asyncio

from app.infrastructure.config import get_settings
from app.infrastructure.errors import FursahError
from app.llm import setup_problem

from .build import prepare, prepare_embeddings


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m prepare")
    parser.add_argument(
        "--embed",
        action="store_true",
        help="Also rebuild data/prepared/embeddings.npz through the embedding model.",
    )
    args = parser.parse_args()
    settings = get_settings()
    count = prepare(settings)
    print(f"Prepared {count} source records.")
    if args.embed:
        if problem := setup_problem(settings):
            raise SystemExit(f"No embeddings were prepared: {problem}.")
        try:
            count = asyncio.run(prepare_embeddings(settings))
        except FursahError as exc:
            raise SystemExit(f"No embeddings were prepared. {exc.for_operator()}") from None
        print(f"Prepared {count} embeddings (model={settings.embedding_model}).")


if __name__ == "__main__":
    main()
