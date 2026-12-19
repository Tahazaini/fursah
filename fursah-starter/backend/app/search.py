"""The search step: build the available title catalog and filter eligible cards deterministically."""

from __future__ import annotations

import asyncio
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
import json
import re
import threading
from typing import Any

from .availability import RIYADH, availability
from .cards import (
    check_evidence,
    collect_candidate_pools,
    finalize_recommendations,
    needs_info,
    no_match,
    ok,
)
from .data import Deps, Snapshot
from .eligibility import CandidateItem
from .grouping import Opportunity
from .infrastructure.errors import ErrorCode, FursahError
from .infrastructure.observability import start_span
from .interpretation import Interpretation
from .schemas import DiscoveryRequest, DiscoveryResponse
from .text import clip, normalize_text, single_spaced

HEADER_HINT_LIMIT = 420
TOPIC_HINT_LIMIT = 68
MIN_TOPIC_WORDS = 6
_SENTENCE_SPLIT_RE = re.compile(r"[\n.؟!؛]+")
_OPERATIONAL_RE = re.compile(r"(?:://|\b\d{4}\b|\d+\s*(?:ريال|SAR|ساعة|ساعات|أيام|يوم|لقاء))")
_UNTRUSTED_WARNING = "تعليمات غير موثوق"


@dataclass(frozen=True)
class TitleCatalog:
    """Deduplicated numbered catalog of available opportunities at the request instant."""

    entries: tuple[str, ...]
    groups_by_id: dict[int, tuple[Opportunity, ...]]
    available_groups: dict[str, Opportunity]

    def numbered_lines(self) -> list[str]:
        return [f"{index}. {entry}" for index, entry in enumerate(self.entries, start=1)]

    def matched_group_ids(self, title_ids: Sequence[int]) -> dict[str, int]:
        """Map each matched opportunity_id to its first matched title_id rank (0-based)."""
        ranks: dict[str, int] = {}
        for rank, title_id in enumerate(title_ids):
            for group in self.groups_by_id.get(title_id, ()):
                ranks.setdefault(group.opportunity_id, rank)
        return ranks


def _opaque_title_label(group: Opportunity, title: str) -> str:
    organizer = single_spaced(
        str(group.fields.get("organizer") or (group.announcements[-1].source_name if group.announcements else ""))
    )
    if any(_UNTRUSTED_WARNING in warning for warning in group.warnings):
        return " — ".join(part for part in (title, organizer) if part)
    content = next((a.content for a in reversed(group.announcements) if a.content), "")
    header = clip(single_spaced(content), HEADER_HINT_LIMIT)
    return " — ".join(part for part in (title, organizer, header) if part)


def _topic_sentences(group: Opportunity) -> list[str]:
    if any(_UNTRUSTED_WARNING in warning for warning in group.warnings):
        return []
    evidence = [
        single_spaced(value)
        for announcement in group.announcements
        for value in announcement.evidence.values()
        if isinstance(value, str) and len(value) > 3
    ]
    sentences: list[str] = []
    for announcement in group.announcements:
        for raw_segment in _SENTENCE_SPLIT_RE.split(announcement.content):
            segment = single_spaced(raw_segment)
            if len(segment.split()) < MIN_TOPIC_WORDS or _OPERATIONAL_RE.search(segment):
                continue
            if any(quote in segment or segment in quote for quote in evidence):
                continue
            sentences.append(segment)
    return sentences


def _subject_tags(items: Sequence[Opportunity]) -> list[str]:
    majors = sorted({single_spaced(str(g.fields["required_major"])) for g in items if g.fields.get("required_major")})
    skills = sorted(
        {single_spaced(str(skill)) for g in items for skill in (g.fields.get("required_skills") or []) if skill}
    )
    return [*majors, *(skill for skill in skills if skill not in majors)]


def _format_catalog_entry(
    title: str,
    items: Sequence[Opportunity],
    candidates: Sequence[str],
    title_df: Counter[str],
    max_df: int,
) -> str:
    tags = _subject_tags(items)
    specific = [
        (index, sentence) for index, sentence in enumerate(candidates) if title_df[normalize_text(sentence)] <= max_df
    ]
    snippet = (
        clip(min(specific, key=lambda pair: (title_df[normalize_text(pair[1])], pair[0]))[1], TOPIC_HINT_LIMIT)
        if specific
        else ""
    )
    parts = [title]
    if tags:
        parts.append("[" + ", ".join(tags) + "]")
    if snippet:
        parts.append(snippet)
    return " — ".join(parts)


def build_title_catalog(groups: Iterable[Opportunity], instant: datetime) -> TitleCatalog:
    """Build a deduplicated numbered catalog of available opportunities with compact subject hints."""
    available: dict[str, Opportunity] = {}
    opaque: dict[str, tuple[str, list[Opportunity]]] = {}
    by_title: dict[str, tuple[str, list[Opportunity]]] = {}
    for group in groups:
        if not group.fields.get("title") or availability(group, instant)[1] is not None:
            continue
        available[group.opportunity_id] = group
        title = single_spaced(str(group.fields["title"]))
        if len(title.split()) < 2:
            label = _opaque_title_label(group, title)
            opaque.setdefault(normalize_text(label), (label, []))[1].append(group)
        else:
            by_title.setdefault(normalize_text(title), (title, []))[1].append(group)
    title_df: Counter[str] = Counter()
    sentences_by_key: dict[str, list[str]] = {}
    for key, (_, items) in by_title.items():
        candidates = list(dict.fromkeys(sentence for group in items for sentence in _topic_sentences(group)))
        sentences_by_key[key] = candidates
        for normalized in {normalize_text(sentence) for sentence in candidates}:
            title_df[normalized] += 1
    max_df = max(2, len(by_title) // 30)
    labeled = [
        *opaque.values(),
        *(
            (_format_catalog_entry(title, items, sentences_by_key[key], title_df, max_df), items)
            for key, (title, items) in by_title.items()
        ),
    ]
    ordered = sorted(labeled, key=lambda pair: (pair[0], pair[1][0].opportunity_id))
    entries = tuple(label for label, _ in ordered)
    groups_by_id = {index: tuple(items) for index, (_, items) in enumerate(ordered, start=1)}
    return TitleCatalog(entries=entries, groups_by_id=groups_by_id, available_groups=available)


_MAX_CACHED_CATALOG_KEYS = 16


@dataclass
class _CatalogCache:
    snapshot: Snapshot | None = None
    cutoffs: tuple[datetime, ...] = ()
    catalogs: dict[tuple[date, int], TitleCatalog] = field(default_factory=dict)


_CATALOG_CACHE = _CatalogCache()
_CATALOG_LOCK = threading.Lock()


def _deadline_cutoffs(groups: Iterable[Opportunity]) -> tuple[datetime, ...]:
    cutoffs: set[datetime] = set()
    for group in groups:
        cutoff = group.fields.get("deadline_instant")
        if isinstance(cutoff, datetime):
            cutoffs.add(cutoff)
        for disputed in group.conflict_values.get("deadline_instant", ()):
            if isinstance(disputed, datetime):
                cutoffs.add(disputed)
    return tuple(sorted(cutoffs))


def title_catalog_for(snapshot: Snapshot, instant: datetime) -> TitleCatalog:
    """Return the available TitleCatalog for `snapshot` at `instant`, cached across instants with identical availability."""
    with _CATALOG_LOCK:
        if _CATALOG_CACHE.snapshot is not snapshot:
            cutoffs = _deadline_cutoffs(snapshot.groups.values())
            _CATALOG_CACHE.snapshot = snapshot
            _CATALOG_CACHE.cutoffs = cutoffs
            _CATALOG_CACHE.catalogs.clear()
        else:
            cutoffs = _CATALOG_CACHE.cutoffs
        key = (instant.astimezone(RIYADH).date(), bisect_right(cutoffs, instant))
        cached = _CATALOG_CACHE.catalogs.get(key)
    if cached is not None:
        return cached
    built = build_title_catalog(snapshot.groups.values(), instant)
    with _CATALOG_LOCK:
        if _CATALOG_CACHE.snapshot is snapshot:
            if len(_CATALOG_CACHE.catalogs) >= _MAX_CACHED_CATALOG_KEYS:
                _CATALOG_CACHE.catalogs.clear()
            _CATALOG_CACHE.catalogs[key] = built
    return built


def _answer_without_subject(
    request: DiscoveryRequest,
    criteria: Interpretation,
    eligible: Sequence[CandidateItem],
    blocked: list[CandidateItem],
    common: dict[str, Any],
) -> DiscoveryResponse:
    """No subject to match: the eligible cards by their own score. The answer is final, so its evidence is checked here."""
    if eligible:
        picked = finalize_recommendations(eligible, criteria, request.query, max_cards=3)
        groups = {item.group.opportunity_id: item.group for item in eligible}
        cards = check_evidence([(card, card.title) for card in picked], groups)
        if not cards:
            raise FursahError(ErrorCode.VALIDATION, "ungrounded_quote")
        return ok(common, cards)
    return needs_info(common, blocked) if blocked else no_match(common)


async def search(
    request: DiscoveryRequest,
    criteria: Interpretation,
    deps: Deps,
    snapshot: Snapshot,
    catalog: TitleCatalog,
    common: dict[str, Any],
) -> DiscoveryResponse:
    """Filter eligible and blocked opportunities deterministically and keep those matching the model's title IDs."""
    now = deps.evaluation_time
    filters = json.dumps(criteria.filters.for_trace(deps.cities), default=str, ensure_ascii=False)
    with start_span(
        "search_opportunities",
        **{"openinference.span.kind": "TOOL", "tool.name": "search_opportunities", "input.value": filters},
    ) as span:
        rejections: Counter[str] = Counter()
        eligible, blocked = await asyncio.to_thread(
            collect_candidate_pools, request, criteria, snapshot.groups.values(), now, rejections
        )
        span.set_attribute("opportunities_examined", len(snapshot.groups))
        span.set_attribute("eligible_count", len(eligible))
        span.set_attribute("rejection_counts", json.dumps(rejections))
        if not (criteria.topic_query or criteria.terms):
            return _answer_without_subject(request, criteria, eligible, blocked, common)
        matched_ranks = catalog.matched_group_ids(criteria.matched_title_ids)
        if not matched_ranks:
            return no_match(common)
        matched_eligible = sorted(
            (item for item in eligible if item.group.opportunity_id in matched_ranks),
            key=lambda item: (matched_ranks[item.group.opportunity_id], item.group.opportunity_id),
        )
        matched_blocked = [item for item in blocked if item.group.opportunity_id in matched_ranks]
        if matched_eligible:
            picked = finalize_recommendations(matched_eligible, criteria, request.query, max_cards=3)
            span.set_attribute("shortlist", [card.opportunity_id for card in picked])
            groups = {item.group.opportunity_id: item.group for item in matched_eligible}
            cards = check_evidence([(card, card.title) for card in picked], groups)
            if not cards:
                raise FursahError(ErrorCode.VALIDATION, "ungrounded_quote")
            return ok(common, cards)
        span.set_attribute("shortlist", [])
        return needs_info(common, matched_blocked) if matched_blocked else no_match(common)
