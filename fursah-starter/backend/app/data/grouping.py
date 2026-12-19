"""Block: decide which announcements describe the same opportunity.

Spec
----
group_announcements(items) -> list[Opportunity]

Input:  every Announcement from extraction.
Output: one Opportunity per real opportunity. Each announcement belongs to
        exactly one Opportunity.

Rules:
- Announcements are the same opportunity when they describe the same thing by
  the same organizer (a repost, an update, a correction, a translation).
  Same topic is not enough: two Python workshops in different cities or months
  are two opportunities.
- `opportunity_id` is stable: the same input gives the same IDs every run.
- Settle each field in `facts`. When a later announcement updates an earlier
  one (a new deadline, "registration closed"), the later one wins. When they
  disagree and you cannot tell which is newer or which is right, put the field
  in `conflicts` and both values in `conflict_values`. Never average or pick
  one at random.
- Keep every announcement and its quotes: details and recommendations cite them.

Check: checks/test_grouping.py uses data/samples/grouping_pairs.jsonl: pairs
that must end up together and pairs that must stay apart.

Design
------
1. Key: (organizer, title, type), compared loosely (no diacritics). The same
   title from two organizers is two opportunities; so is one organizer's
   course and event with the same name.
2. Inside a key, announcements that state two different cities are split.
3. Settling a field, oldest announcement first:
   - everyone who states it agrees  -> that value, quoted from the latest;
   - they disagree and the later one is an explicit update («تحديث من …»,
     «تغيّر الموعد», «مُدد آخر يوم للتقديم») -> the later one wins;
   - registration_status is a fact about time, so the latest statement wins;
   - wording (description, link, requirement sentences) keeps the latest post;
   - otherwise (or the post says «تظهر هنا معلومة مختلفة») -> a conflict:
     no settled value, both values kept.
4. opportunity_id = "OPP-" + the number of its smallest source_id: stable and
   readable, and unique because every announcement is in exactly one group.
"""
from __future__ import annotations

import re
from collections import defaultdict

from ..models import Announcement, Fact, Opportunity
from .arabic import ar, normalize

UPDATE_MARKERS = [ar(p) for p in ("تحديث من", "تغيّر الموعد", "مُدد آخر يوم للتقديم", "تم تعديل", "تقرر العدول عن الإلغاء")]
CONFLICT_MARKER = ar("تظهر هنا معلومة مختلفة عن") + r"\s+(?P<what>[^.؛\n]+)"
CONFLICT_SUBJECTS = {
    "الرسوم": "fee_sar",
    "موعد التقديم": "deadline_date",
    "الموعد": "start_date",
    "المدينة": "city",
    "حالة التسجيل": "registration_status",
}
LATEST_WINS = {"registration_status", "registration_opens_date"}
# Wording that differs between posts without changing a decision: the latest wording is kept.
WORDING = {"description", "application_url", "mandatory_requirements", "preferred_requirements"}
DERIVED = {"duration_days", "deadline_instant"}


def group_announcements(items: list[Announcement]) -> list[Opportunity]:
    by_key: dict[tuple, list[Announcement]] = defaultdict(list)
    for item in items:
        by_key[_key(item)].append(item)

    groups: list[list[Announcement]] = []
    for members in by_key.values():
        groups.extend(_split_by_city(members))

    opportunities = [_build(sorted(group, key=_order)) for group in groups]
    return sorted(opportunities, key=lambda o: o.opportunity_id)


def _key(item: Announcement) -> tuple:
    organizer = normalize(item.value("organizer"))
    title = normalize(item.value("title"))
    kind = item.value("opportunity_type")
    if not organizer or not title:
        return ("alone", item.source_id)
    return (organizer, title, kind)


def _split_by_city(members: list[Announcement]) -> list[list[Announcement]]:
    cities = sorted({normalize(m.value("city")) for m in members if m.value("city")})
    if len(cities) < 2:
        return [members]
    split = {city: [] for city in cities}
    for member in sorted(members, key=_order):
        city = normalize(member.value("city")) if member.value("city") else cities[0]
        split[city].append(member)
    return list(split.values())


def _order(item: Announcement) -> tuple:
    return (item.published_at, item.source_id)


def _is_update(item: Announcement) -> bool:
    return any(re.search(marker, item.content) for marker in UPDATE_MARKERS)


def _flagged_conflicts(item: Announcement) -> set[str]:
    flagged = set()
    for match in re.finditer(CONFLICT_MARKER, item.content):
        subject = normalize(match["what"])
        for words, field_name in CONFLICT_SUBJECTS.items():
            if subject.startswith(normalize(words)):
                flagged.add(field_name)
                break
    return flagged


def _build(members: list[Announcement]) -> Opportunity:
    source_ids = [m.source_id for m in members]
    number = min(re.sub(r"\D", "", sid) or sid for sid in source_ids)
    opportunity = Opportunity(
        opportunity_id=f"OPP-{number}",
        source_ids=source_ids,
        announcements=members,
    )
    flagged = set().union(*(_flagged_conflicts(m) for m in members))
    names = sorted({name for m in members for name in m.facts} - DERIVED)
    for name in names:
        _settle(opportunity, name, members, name in flagged)
    _settle_derived(opportunity, members)
    for member in members:
        for warning in member.warnings:
            if warning not in opportunity.warnings:
                opportunity.warnings.append(warning)
    return opportunity


def _settle(opportunity: Opportunity, name: str, members: list[Announcement], flagged: bool) -> None:
    stated = [(m, m.facts[name]) for m in members if name in m.facts]
    distinct = _distinct([fact.value for _, fact in stated])
    if len(distinct) == 1:
        opportunity.facts[name] = stated[-1][1]
        return

    latest_member, latest_fact = stated[-1]
    earlier_values = _distinct([fact.value for _, fact in stated[:-1]])
    later_is_update = _is_update(latest_member) and latest_fact.value not in earlier_values
    if name in WORDING or (not flagged and (name in LATEST_WINS or later_is_update)):
        opportunity.facts[name] = latest_fact
        return

    opportunity.conflicts.add(name)
    opportunity.conflict_values[name] = distinct


def _settle_derived(opportunity: Opportunity, members: list[Announcement]) -> None:
    deadline = opportunity.value("deadline_date")
    for member in reversed(members):
        instant = member.facts.get("deadline_instant")
        if instant and deadline and instant.value.date() == deadline:
            opportunity.facts["deadline_instant"] = instant
            break

    start, end = opportunity.value("start_date"), opportunity.value("end_date")
    if start and end and end >= start:
        opportunity.facts["duration_days"] = Fact((end - start).days + 1, opportunity.facts["end_date"].quote)
    elif "start_date" not in opportunity.conflicts and "end_date" not in opportunity.conflicts:
        stated = [m.facts["duration_days"] for m in members if "duration_days" in m.facts]
        if stated and len(_distinct([f.value for f in stated])) == 1:
            opportunity.facts["duration_days"] = stated[-1]


def _distinct(values: list) -> list:
    out = []
    for value in values:
        if value not in out:
            out.append(value)
    return out
