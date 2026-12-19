from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .text import FACT_LABELS, normalize_text


def identity(a):
    organizer = normalize_text(a.fields.get("organizer") or a.source_name)
    url = a.fields.get("application_url")
    if url:
        p = urlsplit(url)
        return (
            "url:"
            + urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), p.query, ""))
            + "|"
            + organizer
            + "|"
            + normalize_text(a.fields.get("title"))
        )
    if not a.fields.get("title") or not a.fields.get("start_date"):
        return "source:" + a.source_id
    return (
        "title:"
        + normalize_text(a.fields.get("title"))
        + "|"
        + organizer
        + "|"
        + str(a.fields.get("start_date"))
        + "|"
        + normalize_text(a.fields.get("city"))
    )


@dataclass
class Opportunity:
    opportunity_id: str
    evidence_version: str
    fields: dict
    source_ids: list[str]
    announcements: list
    effective_sources: dict = field(default_factory=dict)
    conflicts: set = field(default_factory=set)
    warnings: list = field(default_factory=list)
    conflict_values: dict = field(default_factory=dict)
    resolution_notes: list = field(default_factory=list)


_NOT_FACTS = {"explicit_correction", "cancellation_rescinded"}
_UNSTORED_FIELDS = (
    "activity_code application_steps_ar capacity required_documents_ar required_education "
    "required_skill_levels update_reference_source_id"
).split()
_CONFLICT_WARNING = "تعارض غير محسوم في "
_UNMATCHED_UPDATE_WARNING = "التحديث لا يحدد إعلاناً سابقاً يمكن مطابقته؛ لا تُحسم التعارضات تلقائياً."


def _corrected_sources(a, visible) -> list:
    """The earlier announcements a correction points at, by date, title and organizer."""
    return [
        old
        for old in visible
        if old.published_at < a.published_at
        and old.published_at.date() == a.update_reference_date
        and normalize_text(old.fields.get("title")) == normalize_text(a.fields.get("title"))
        and normalize_text(old.fields.get("organizer") or old.source_name)
        == normalize_text(a.fields.get("organizer") or a.source_name)
    ]


def _group_sources(visible) -> tuple[dict, dict]:
    """Put each announcement under an opportunity key. A correction that points at exactly one group joins that group."""
    keys, authority, grouped = {}, {}, {}
    for a in visible:
        key = identity(a)
        if a.fields.get("explicit_correction"):
            references = _corrected_sources(a, visible)
            targets = {keys[old.source_id] for old in references if old.source_id in keys}
            if len(targets) == 1:
                key = targets.pop()
                authority[a.source_id] = [old.source_id for old in references]
        keys[a.source_id] = key
        grouped.setdefault(key, []).append(a)
    return grouped, authority


class _Observations:
    """What a group's announcements have said so far: field -> [(value, source IDs)], and which fields disagree."""

    def __init__(self) -> None:
        self.values: dict[str, list[tuple[Any, list[str]]]] = {}
        self.conflicts: set[str] = set()
        self.warnings: list[str] = []
        self.notes: list[str] = []

    def forget(self, name: str) -> None:
        self.values.pop(name, None)
        self.conflicts.discard(name)

    def replace(self, name: str, value: Any, source_id: str) -> None:
        self.values[name] = [(value, [source_id])]
        self.conflicts.discard(name)

    def add(self, name: str, value: Any, source_id: str) -> None:
        seen = self.values.setdefault(name, [])
        same = next((item for item in seen if item[0] == value), None)
        if same:
            same[1].append(source_id)
        else:
            seen.append((value, [source_id]))
        if len(seen) > 1:
            self.conflicts.add(name)

    def has_cancellation(self) -> bool:
        return any(value == "cancelled" for value, _ in self.values.get("registration_status", []))


def _note_correction(found: _Observations, a, referenced: list[str]) -> None:
    found.notes.append(
        "اعتمد التصحيح الصريح في " + a.source_id + " مع الاحتفاظ بالمصدر السابق " + ", ".join(referenced) + "."
    )
    if "start_date" in a.update_fields and a.fields.get("end_date") is None:
        found.forget("end_date")
        found.forget("duration_days")


def _cancellation_stands(found: _Observations, a, name: str, value: Any) -> bool:
    """A cancellation holds until an announcement takes it back."""
    return (
        name == "registration_status"
        and found.has_cancellation()
        and value != "cancelled"
        and not a.fields.get("cancellation_rescinded")
    )


def _merge_field(found: _Observations, a, name: str, value: Any, corrects: bool) -> None:
    if value is None:
        if corrects and name in a.evidence:
            found.forget(name)
    elif corrects:
        if _cancellation_stands(found, a, name, value):
            return
        found.replace(name, value, a.source_id)
        if name == "deadline_date" and not a.fields.get("deadline_instant"):
            found.forget("deadline_instant")
    else:
        found.add(name, value, a.source_id)


def _merge_sources(sources, authority) -> tuple[dict, set, list, list]:
    """Fold a group's announcements, oldest first, into observations: field -> [(value, source IDs)].

    A matched correction replaces what it corrects. Anything else is added beside the earlier values,
    and two different values for one field are a conflict.
    """
    found = _Observations()
    for a in sources:
        found.warnings.extend(a.warnings)
        referenced = authority.get(a.source_id, [])
        correction = bool(a.fields.get("explicit_correction") and referenced)
        if a.fields.get("explicit_correction") and not referenced:
            found.warnings.append(_UNMATCHED_UPDATE_WARNING)
        if correction:
            _note_correction(found, a, referenced)
        for name, value in a.fields.items():
            if name not in _NOT_FACTS:
                _merge_field(found, a, name, value, correction and name in a.update_fields)
    return found.values, found.conflicts, found.warnings, found.notes


def _settle(observations, conflicts) -> tuple[dict, dict]:
    """Choose each field's value and the sources behind it. A field whose sources disagree stays None."""
    fields, effective = {}, {}
    for name, seen in observations.items():
        if name == "registration_status" and any(value == "cancelled" for value, _ in seen):
            fields[name] = "cancelled"
            effective[name] = [sid for value, ids in seen if value == "cancelled" for sid in ids]
        elif name == "beginner_friendly":
            fields[name] = any(value is True for value, _ in seen)
            effective[name] = [sid for value, ids in seen if value is fields[name] for sid in ids]
            conflicts.discard(name)
        elif len(seen) == 1:
            fields[name], effective[name] = seen[0]
        else:
            fields[name] = None
            effective[name] = [sid for _, ids in seen for sid in ids]
    return fields, effective


def _derive_duration(fields, effective, conflicts, warnings) -> list:
    """Recompute the duration from settled start and end dates. Returns the warnings to keep."""
    if not (fields.get("start_date") and fields.get("end_date")):
        return warnings
    duration = (fields["end_date"] - fields["start_date"]).days + 1
    if duration <= 0:
        fields["duration_days"] = None
        conflicts.add("date_interval")
        return warnings + ["نهاية النشاط تسبق بدايته."]
    fields["duration_days"] = duration
    conflicts.discard("duration_days")
    effective["duration_days"] = list(dict.fromkeys(effective.get("start_date", []) + effective.get("end_date", [])))
    return [w for w in warnings if w != _CONFLICT_WARNING + FACT_LABELS["duration_days"]]


def _fingerprint(sources) -> str:
    """Changes whenever any fact, excerpt or warning of the group's announcements changes.

    The fields that are no longer stored count as empty, so the versions are the ones the full record gave.
    """
    facts = [
        (
            a.source_id,
            a.source_type,
            a.source_name,
            a.published_at.isoformat(),
            a.sha256,
            {**dict.fromkeys(_UNSTORED_FIELDS), **a.fields},
            a.evidence,
            sorted(a.update_fields),
            a.update_reference_date,
            a.warnings,
        )
        for a in sources
    ]
    return hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _build_opportunity(key, sources, authority) -> Opportunity:
    observations, conflicts, warnings, notes = _merge_sources(sources, authority)
    fields, effective = _settle(observations, conflicts)
    warnings.extend(_CONFLICT_WARNING + FACT_LABELS[name] for name in sorted(conflicts))
    warnings = _derive_duration(fields, effective, conflicts, warnings)
    return Opportunity(
        opportunity_id="opp-" + hashlib.sha256(key.encode()).hexdigest()[:20],
        evidence_version=_fingerprint(sources)[:24],
        fields=fields,
        source_ids=[a.source_id for a in sources],
        announcements=sources,
        effective_sources=effective,
        conflicts=conflicts,
        warnings=list(dict.fromkeys(warnings)),
        conflict_values={name: [value for value, _ in seen] for name, seen in observations.items() if len(seen) > 1},
        resolution_notes=notes,
    )


def resolve_groups(announcements, instant: datetime):
    """Group the announcements visible at `instant` into opportunities, keeping every source and every conflict."""
    visible = sorted(
        (a for a in announcements if a.published_at <= instant), key=lambda a: (a.published_at, a.source_id)
    )
    grouped, authority = _group_sources(visible)
    return [_build_opportunity(key, sources, authority) for key, sources in sorted(grouped.items())]
