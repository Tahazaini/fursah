"""Reading a case file (one JSON case per line) for every eval command."""

from __future__ import annotations

import json
from pathlib import Path


def shown(path: Path) -> str:
    """The path as the user would type it from the folder they are in."""
    try:
        return str(path.resolve().relative_to(Path.cwd()))
    except ValueError:
        return str(path)


BACKEND = Path(__file__).resolve().parents[1]
REQUIRED_FIELDS = ("case_id", "query", "evaluation_time", "expected")


def _numbered_rows(path: Path) -> list[tuple[int, dict]]:
    """Every case in the file with its line number. Stops with one line when the file is missing or a line is no case."""
    if not path.is_file():
        raise SystemExit(
            f"Case file not found: {path}. Create it first, one JSON case per line, like evals/dev_cases.jsonl."
        )
    rows: list[tuple[int, dict]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{shown(path)} line {number} is not valid JSON: {exc.msg}.") from exc
        if not isinstance(row, dict):
            raise SystemExit(f"{shown(path)} line {number} is not a case: each line must be one JSON object.")
        rows.append((number, row))
    return rows


def read_rows(path: Path, required: tuple[str, ...] = ()) -> list[dict]:
    """Every case in the file. Stops with one line when the file is missing, a line is no case or lacks a required field."""
    numbered = _numbered_rows(path)
    _require_fields(path, numbered, required)
    return [row for _, row in numbered]


def _has(row: dict, dotted: str) -> bool:
    value: object = row
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return False
        value = value[part]
    return True


def _require_fields(path: Path, numbered: list[tuple[int, dict]], required: tuple[str, ...]) -> None:
    for number, row in numbered:
        missing = [name for name in required if not _has(row, name)]
        if missing:
            who = f"case {row['case_id']}" if "case_id" in row else "a case"
            raise SystemExit(f"{shown(path)} line {number} ({who}) is missing {', '.join(missing)}.")


def load_cases(path: Path, only: set[str] | None = None, extra_fields: tuple[str, ...] = ()) -> list[dict]:
    """The cases to run: all of them, or the ones named in only. Only the cases that run must be complete."""
    numbered = _numbered_rows(path)
    if only:
        known = {row["case_id"] for _, row in numbered if "case_id" in row}
        unknown = sorted(only - known)
        if unknown:
            raise SystemExit(f"Unknown case ID(s): {', '.join(unknown)}. Known: {', '.join(sorted(known))}")
        numbered = [(number, row) for number, row in numbered if row.get("case_id") in only]
    _require_fields(path, numbered, REQUIRED_FIELDS + extra_fields)
    cases = [row for _, row in numbered]
    if not cases:
        raise SystemExit(f"No cases to run in {path}")
    return cases


def named(text: str) -> set[str] | None:
    """The case IDs in a comma-separated --only value, or None when it names none."""
    return {name.strip() for name in text.split(",") if name.strip()} or None
