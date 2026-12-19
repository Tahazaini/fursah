"""The on-disk format of the prepared store: one JSON file, data/prepared/opportunities.json.

JSON has no date type, so dates and datetimes are written as tagged objects
({"$date": "2026-10-18"}) and read back to the same Python types. Keys are
sorted and the opportunities are in ID order, so the same input always writes
the same bytes.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..models import Announcement, Fact, Opportunity

STORE_FILE = "opportunities.json"
FORMAT_VERSION = 1


def encode_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return {"$datetime": value.isoformat()}
    if isinstance(value, date):
        return {"$date": value.isoformat()}
    if isinstance(value, (list, tuple)):
        return [encode_value(v) for v in value]
    return value


def decode_value(value: Any) -> Any:
    if isinstance(value, dict) and "$datetime" in value:
        return datetime.fromisoformat(value["$datetime"])
    if isinstance(value, dict) and "$date" in value:
        return date.fromisoformat(value["$date"])
    if isinstance(value, list):
        return [decode_value(v) for v in value]
    return value


def _facts_out(facts: dict[str, Fact]) -> dict:
    return {name: {"value": encode_value(f.value), "quote": f.quote} for name, f in sorted(facts.items())}


def _facts_in(raw: dict) -> dict[str, Fact]:
    return {name: Fact(decode_value(f["value"]), f["quote"]) for name, f in raw.items()}


def announcement_out(a: Announcement) -> dict:
    return {
        "source_id": a.source_id,
        "published_at": a.published_at.isoformat(),
        "content": a.content,
        "facts": _facts_out(a.facts),
        "warnings": list(a.warnings),
    }


def announcement_in(raw: dict) -> Announcement:
    return Announcement(
        source_id=raw["source_id"],
        published_at=datetime.fromisoformat(raw["published_at"]),
        content=raw["content"],
        facts=_facts_in(raw["facts"]),
        warnings=list(raw.get("warnings", [])),
    )


def opportunity_out(o: Opportunity) -> dict:
    return {
        "opportunity_id": o.opportunity_id,
        "source_ids": list(o.source_ids),
        "announcements": [announcement_out(a) for a in o.announcements],
        "facts": _facts_out(o.facts),
        "conflicts": sorted(o.conflicts),
        "conflict_values": {k: encode_value(v) for k, v in sorted(o.conflict_values.items())},
        "warnings": list(o.warnings),
    }


def opportunity_in(raw: dict) -> Opportunity:
    return Opportunity(
        opportunity_id=raw["opportunity_id"],
        source_ids=list(raw["source_ids"]),
        announcements=[announcement_in(a) for a in raw["announcements"]],
        facts=_facts_in(raw["facts"]),
        conflicts=set(raw.get("conflicts", [])),
        conflict_values={k: decode_value(v) for k, v in raw.get("conflict_values", {}).items()},
        warnings=list(raw.get("warnings", [])),
    )


def write_store(out_dir: Path, opportunities: list[Opportunity], skipped: dict[str, str], fingerprint: str) -> Path:
    """Write the store atomically: a half-written file never replaces a good one."""
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "format_version": FORMAT_VERSION,
        "raw_fingerprint": fingerprint,
        "opportunities": [opportunity_out(o) for o in sorted(opportunities, key=lambda o: o.opportunity_id)],
        "skipped": dict(sorted(skipped.items())),
    }
    target = out_dir / STORE_FILE
    handle, temporary = tempfile.mkstemp(dir=out_dir, prefix=".opportunities-", suffix=".json")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=1)
            stream.write("\n")
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    return target


def read_store(prepared_dir: Path) -> tuple[list[Opportunity], dict[str, str], str]:
    with open(prepared_dir / STORE_FILE, encoding="utf-8") as stream:
        payload = json.load(stream)
    if payload.get("format_version") != FORMAT_VERSION:
        raise ValueError(f"unsupported store format {payload.get('format_version')!r}")
    opportunities = [opportunity_in(o) for o in payload["opportunities"]]
    return opportunities, dict(payload.get("skipped", {})), str(payload.get("raw_fingerprint", ""))
