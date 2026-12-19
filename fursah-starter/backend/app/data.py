"""The prepared announcements: read once, grouped into the opportunities visible at an instant."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
from typing import Any

from .grouping import Opportunity, resolve_groups
from .infrastructure.config import Settings
from .infrastructure.errors import ErrorCode, FursahError


@dataclass
class Announcement:
    source_id: str
    source_type: str
    source_name: str
    published_at: datetime
    content: str
    sha256: str
    fields: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    update_reference_date: date | None = None
    update_fields: set[str] = field(default_factory=set)


def decode(value):
    if set(value) == {"date"}:
        return date.fromisoformat(value["date"])
    if set(value) == {"datetime"}:
        return datetime.fromisoformat(value["datetime"])
    return value


def canonical_csv_bytes(path: Path) -> bytes:
    """The raw CSV with CRLF read as LF, so the same file hashes the same on every system."""
    return path.read_bytes().replace(b"\r\n", b"\n")


def raw_csv_fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def catalog_cities(directory: Path) -> list[str]:
    """The cities of the optional profile-options.json. A file that is there but unreadable is a data error."""
    path = directory / "profile-options.json"
    if not path.is_file():
        return []
    try:
        cities = json.loads(path.read_text(encoding="utf-8")).get("CITIES", [])
        if isinstance(cities, list) and all(isinstance(city, str) for city in cities):
            return cities
    except (OSError, ValueError, AttributeError):
        pass
    raise FursahError(ErrorCode.DATA, "profile-options.json is unreadable or CITIES is not a list of strings")


@dataclass(frozen=True)
class Snapshot:
    visible_count: int
    groups: Mapping[str, Opportunity]


class OpportunityRepository:
    """The prepared announcements, grouped into the opportunities visible at an instant."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "prepared/opportunities.json"
        self._records: tuple[Announcement, ...] | None = None
        self._snapshot: Snapshot | None = None

    def _load_records(self) -> tuple[Announcement, ...]:
        payload = json.loads(self.path.read_text(encoding="utf-8"), object_hook=decode)
        raw = self.directory / "raw/raw_opportunities.csv"
        if payload["version"] != 1 or raw_csv_fingerprint(canonical_csv_bytes(raw)) != payload["raw_sha256"]:
            raise ValueError("Rebuild the evidence snapshot")
        records = [Announcement(**record) for record in payload["records"]]
        if not records or len({r.source_id for r in records}) != len(records) or len(records) != payload["count"]:
            raise ValueError("Invalid source inventory")
        for record in records:
            if not isinstance(record.content, str) or not isinstance(record.evidence, dict):
                raise ValueError("Malformed source record")
            if hashlib.sha256(record.content.encode()).hexdigest() != record.sha256:
                raise ValueError("Source text changed")
            if any(quote not in record.content for quote in record.evidence.values()):
                raise ValueError("Unverified source excerpt")
        return tuple(sorted(records, key=lambda r: (r.published_at, r.source_id)))

    def _announcements(self) -> tuple[Announcement, ...]:
        if self._records is None:
            self._records = self._load_records()
        return self._records

    def snapshot(self, instant: datetime) -> Snapshot:
        """The opportunities grouped from the announcements published by `instant`."""
        try:
            records = self._announcements()
            visible_count = sum(record.published_at <= instant for record in records)
            if self._snapshot is None or self._snapshot.visible_count != visible_count:
                groups = resolve_groups(records, instant)
                self._snapshot = Snapshot(visible_count, {g.opportunity_id: g for g in groups})
            return self._snapshot
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise FursahError(ErrorCode.DATA) from exc

    def is_ready(self) -> bool:
        try:
            return bool(self._announcements())
        except (OSError, ValueError, TypeError, KeyError):
            return False


@dataclass
class Deps:
    """What one search runs on: the settings, the data, the instant it is answered at and the cities.

    `reading_cities` are the cities the model may name (the catalog's, or the base ones without a catalog);
    `cities` also holds the base ones, for the traces.
    """

    settings: Settings
    repository: OpportunityRepository
    evaluation_time: datetime
    cities: tuple[str, ...]
    reading_cities: tuple[str, ...]
