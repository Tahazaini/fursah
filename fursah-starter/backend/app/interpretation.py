"""What a search request means: the filters in effect, merged from what the request says and the saved constraints."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from datetime import date
from typing import Any

from .bm25 import tokenize
from .text import city_key, saved_interests

FILTER_LABELS = {
    "location_preference": "المدن المفضلة",
    "opportunity_types": "نوع الفرصة",
    "delivery_modes": "طريقة المشاركة",
    "available_from": "متاح من",
    "available_to": "متاح حتى",
    "max_duration_days": "أقصى مدة بالأيام",
    "max_budget_sar": "أقصى رسوم بالريال",
    "beginner": "مناسب للمبتدئين",
}
MERGED_FIELDS = ("location_preference", "opportunity_types", "delivery_modes", "max_budget_sar", "max_duration_days")


@dataclass(frozen=True)
class Conflict:
    field: str
    explanation: str


@dataclass(frozen=True)
class EffectiveFilters:
    """The filters of a search: the shape of the saved constraints, plus the beginner wish."""

    location_preference: list[str] = field(default_factory=list)
    opportunity_types: list[str] = field(default_factory=list)
    delivery_modes: list[str] = field(default_factory=list)
    available_from: date | None = None
    available_to: date | None = None
    max_duration_days: int | None = None
    max_budget_sar: float | None = None
    beginner: bool = False

    def in_effect(self) -> dict[str, Any]:
        """Only the filters that narrow the search: a value that is None, empty or False filters nothing."""
        values = {item.name: getattr(self, item.name) for item in fields(self)}
        return {
            name: value for name, value in values.items() if value is not None and value != [] and value is not False
        }

    def for_trace(self, cities: Sequence[str]) -> dict[str, Any]:
        """The filters in effect as a trace may show them: a city outside the catalog is shown as "other"."""
        shown = self.in_effect()
        if "location_preference" in shown:
            shown["location_preference"] = [
                city if city in cities else "other" for city in shown["location_preference"]
            ]
        return shown


@dataclass(frozen=True)
class Asked:
    """What the request itself says, after every quote the model gave was found in the request."""

    filters: EffectiveFilters = EffectiveFilters()
    subjects: tuple[str, ...] = ()
    interest_terms: tuple[str, ...] = ()
    clarify_reason: str = ""
    question: str = ""
    matched_title_ids: tuple[int, ...] = ()


@dataclass
class Interpretation:
    filters: EffectiveFilters
    terms: set[str]
    alternatives: list[set[str]]
    conflicts: list[Conflict] = field(default_factory=list)
    clarification: str = ""
    topic_query: str = ""
    matched_title_ids: tuple[int, ...] = ()

    @property
    def conflict(self) -> bool:
        return bool(self.clarification or self.conflicts)


def terms(text: str) -> set[str]:
    """Return the BM25 index terms of text, so queries and announcements tokenize the same way."""
    return set(tokenize(text))


def _blank(value: Any) -> bool:
    return value is None or value == []


def _narrow(saved: Any, asked: Any) -> Any:
    """What the saved value and the request's value both allow: the shared items of two lists, or the tighter of two ceilings."""
    if isinstance(saved, list):
        asked_keys = {city_key(item) for item in asked}
        return [item for item in saved if city_key(item) in asked_keys]
    return asked if asked <= saved else None


def _pick(saved: Any, asked: Any, resolution: str | None) -> tuple[Any, bool]:
    """The value in effect, and False when the request and the saved value leave nothing the user has not chosen between."""
    if _blank(asked):
        return saved, True
    if _blank(saved) or resolution == "query":
        return asked, True
    if resolution == "profile":
        return saved, True
    kept = _narrow(saved, asked)
    return (kept, True) if not _blank(kept) else (saved, False)


def _pick_window(saved: tuple, asked: tuple, resolution: str | None) -> tuple[tuple, bool]:
    """The same for the two dates together, which narrow to the later start and the earlier end and never cross."""
    if asked == (None, None) or (resolution == "profile" and saved != (None, None)):
        return saved, True
    if saved == (None, None) or resolution == "query":
        return asked, True
    start = max((day for day in (saved[0], asked[0]) if day is not None), default=None)
    end = min((day for day in (saved[1], asked[1]) if day is not None), default=None)
    return ((start, end), True) if start is None or end is None or start <= end else (saved, False)


def resolve_interpretation(request, asked: Asked) -> Interpretation:
    """Merge what the request says with the saved constraints and profile."""
    saved, wanted, resolution = request.constraints, asked.filters, request.constraint_resolution
    saved_values = {name: getattr(saved, name) for name in MERGED_FIELDS}
    profile_city = [request.profile.city] if request.profile.city else []
    values: dict[str, Any] = {}
    conflicts: list[Conflict] = []

    def disagree(name: str) -> None:
        conflicts.append(Conflict("constraints." + name, FILTER_LABELS[name] + " في نص البحث تختلف عن المحفوظة."))

    for name in MERGED_FIELDS:
        values[name], agrees = _pick(saved_values[name], getattr(wanted, name), resolution)
        if not agrees:
            disagree(name)
    values["location_preference"] = values["location_preference"] or profile_city
    window, agrees = _pick_window(
        (saved.available_from, saved.available_to), (wanted.available_from, wanted.available_to), resolution
    )
    values["available_from"], values["available_to"] = window
    if not agrees:
        for name in ("available_to", "available_from"):
            if getattr(saved, name) is not None:
                disagree(name)
    filters = EffectiveFilters(**values, beginner=wanted.beginner)
    answered = {
        "their_location": bool(saved.location_preference or profile_city),
        "their_own_dates": bool(saved.available_from or saved.available_to),
    }
    interests = [*saved_interests(request.profile.interests), *asked.interest_terms]
    subjects = asked.subjects or tuple(dict.fromkeys(interests))
    text = " ".join(subjects)
    return Interpretation(
        filters=filters,
        terms=terms(text),
        alternatives=[found for subject in subjects if (found := terms(subject))],
        conflicts=conflicts,
        clarification="" if answered.get(asked.clarify_reason) else asked.question,
        topic_query=text,
        matched_title_ids=asked.matched_title_ids,
    )
