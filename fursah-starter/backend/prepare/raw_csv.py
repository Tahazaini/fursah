"""Reading the raw announcements file."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from app.data import canonical_csv_bytes, raw_csv_fingerprint
from app.infrastructure.errors import ErrorCode, FursahError

RAW_COLUMNS = ["source_id", "source_type", "source_name", "published_at", "content"]


def load_raw_with_fingerprint(data_dir: Path) -> tuple[str, list[dict[str, str]]]:
    """Read raw announcements once, returning canonical SHA-256 and parsed rows."""
    path = data_dir / "raw" / "raw_opportunities.csv"
    try:
        data = canonical_csv_bytes(path)
        stream = io.StringIO(data.decode("utf-8-sig"), newline="")
        reader = csv.DictReader(stream, strict=True)
        if reader.fieldnames != RAW_COLUMNS:
            raise FursahError(ErrorCode.DATA, "Raw CSV columns do not match data/README.md.")
        records = list(reader)
    except (OSError, UnicodeError, csv.Error) as exc:
        raise FursahError(ErrorCode.DATA, "Raw announcements could not be read; check data/README.md.") from exc
    if not records or any(
        set(row) != set(RAW_COLUMNS) or any(not isinstance(value, str) or not value.strip() for value in row.values())
        for row in records
    ):
        raise FursahError(ErrorCode.DATA, "Raw CSV contains empty or malformed records.")
    if len({row["source_id"] for row in records}) != len(records):
        raise FursahError(ErrorCode.DATA, "Raw CSV contains duplicate source IDs.")
    return raw_csv_fingerprint(data), records
