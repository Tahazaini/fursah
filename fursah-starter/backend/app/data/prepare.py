"""Block: build your opportunity store from the raw file.

Spec
----
prepare(raw_csv, out_dir) -> None
Run it with:  python -m app.data.prepare      (from backend/)

Input:  data/raw/raw_opportunities.csv (1,000 announcements).
        infrastructure.data_package.DatasetLoader already reads and checks it.
Output: files in `out_dir` (default: data/prepared/) that your
        OpportunityRepository loads. The format is yours (JSON, JSONL, SQLite).

Rules:
- Every source_id in the raw file ends up in your store, in an opportunity or
  in a list of announcements you set aside with the reason (not an
  opportunity, unreadable). Nothing disappears silently.
- Keep each announcement's original text unchanged.
- Running it twice gives the same output.

Check: checks/test_prepare.py runs prepare into a temporary folder and loads
it with your OpportunityRepository.

Design
------
read CSV -> extract_announcement (each row) -> set aside rows with no title or
no type -> group_announcements -> write data/prepared/opportunities.json
(store.py). The file also records the raw file's SHA-256, so a store built
from another raw file can be noticed.
"""
from __future__ import annotations

import csv
import io
import sys
from pathlib import Path

from ..infrastructure.config import get_settings
from ..infrastructure.data_package import canonical_csv_bytes, raw_csv_fingerprint
from ..models import Announcement, RawAnnouncement
from .extraction import extract_announcement
from .grouping import group_announcements
from .store import write_store

REQUIRED_FACTS = {
    "title": "لا يذكر عنواناً للفرصة",
    "opportunity_type": "لا يذكر نوع الفرصة (دورة، ورشة، تدريب...)",
}


def read_raw(raw_csv: Path) -> list[RawAnnouncement]:
    """Rows of the raw file. Line endings are normalized first, so a Windows checkout builds the same store."""
    text = canonical_csv_bytes(raw_csv).decode("utf-8-sig")
    return [
        RawAnnouncement(row["source_id"], row["source_type"], row["source_name"], row["published_at"], row["content"])
        for row in csv.DictReader(io.StringIO(text, newline=""))
    ]


def prepare(raw_csv: Path, out_dir: Path) -> None:
    raw_csv, out_dir = Path(raw_csv), Path(out_dir)
    rows = read_raw(raw_csv)
    usable: list[Announcement] = []
    skipped: dict[str, str] = {}
    for row in rows:
        try:
            announcement = extract_announcement(row)
        except Exception as exc:  # one unreadable row must not stop the build
            skipped[row.source_id] = f"تعذرت قراءة الإعلان: {type(exc).__name__}"
            continue
        missing = [reason for name, reason in REQUIRED_FACTS.items() if name not in announcement.facts]
        if missing:
            skipped[row.source_id] = "؛ ".join(missing)
            continue
        usable.append(announcement)
    opportunities = group_announcements(usable)
    fingerprint = raw_csv_fingerprint(canonical_csv_bytes(raw_csv))
    write_store(out_dir, opportunities, skipped, fingerprint)


def main() -> None:
    data_dir = get_settings().data_dir
    out_dir = data_dir / "prepared"
    prepare(data_dir / "raw" / "raw_opportunities.csv", out_dir)
    from .store import read_store

    opportunities, skipped, _ = read_store(out_dir)
    sources = sum(len(o.source_ids) for o in opportunities)
    print(f"prepared {len(opportunities)} opportunities from {sources} announcements; "
          f"{len(skipped)} set aside -> {out_dir}", file=sys.stderr)


if __name__ == "__main__":
    main()
