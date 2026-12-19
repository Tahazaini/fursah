"""Whether an opportunity can still be applied to at a given instant, and the first fact that decides it."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any


RIYADH = timezone(timedelta(hours=3))
UNAVAILABLE_STATUSES = {"closed", "full", "cancelled"}
NOT_OPEN_STATUSES = {"not_open", "not_open_yet"}

Verdict = tuple[str, str | None, str | None]


def availability(group: Any, instant: datetime) -> Verdict:
    """The application status, the reason code that decided it and the field behind that reason."""
    today = instant.astimezone(RIYADH).date()
    for check in (_stated_unavailable, _activity_over, _not_open_yet, _paused, _announced_not_open, _deadline_passed):
        verdict = check(group, instant, today)
        if verdict:
            return verdict
    status = group.fields.get("registration_status")
    if status in NOT_OPEN_STATUSES | {"paused"}:
        status = "unknown"
    return status or "unknown", None, None


def _stated_unavailable(group: Any, instant: datetime, today: date) -> Verdict | None:
    status = group.fields.get("registration_status")
    if status in UNAVAILABLE_STATUSES:
        return status, "registration_unavailable", "registration_status"
    if UNAVAILABLE_STATUSES.intersection(group.conflict_values.get("registration_status", [])):
        return "unknown", "registration_unavailable", "registration_status"
    return None


def _activity_over(group: Any, instant: datetime, today: date) -> Verdict | None:
    start, end = group.fields.get("start_date"), group.fields.get("end_date")
    if end and end < today:
        return "closed", "ended", "end_date"
    if not end and start and start < today:
        return "closed", "started", "start_date"
    return None


def _not_open_yet(group: Any, instant: datetime, today: date) -> Verdict | None:
    opens = group.fields.get("registration_opens_date")
    if opens and opens > today:
        return "not_open", "not_open", "registration_opens_date"
    return None


def _publication_day_of_status(group: Any) -> date | None:
    source_ids = set(group.effective_sources.get("registration_status") or [])
    stating = [announcement for announcement in group.announcements if announcement.source_id in source_ids]
    latest = stating[-1] if stating else (group.announcements[-1] if group.announcements else None)
    return latest.published_at.astimezone(RIYADH).date() if latest is not None else None


def _paused(group: Any, instant: datetime, today: date) -> Verdict | None:
    status = group.fields.get("registration_status")
    if status != "paused":
        return None
    opens = group.fields.get("registration_opens_date")
    paused_day = _publication_day_of_status(group)
    if not opens or (paused_day is not None and opens <= paused_day):
        return status, "not_open", "registration_status"
    return None


def _announced_not_open(group: Any, instant: datetime, today: date) -> Verdict | None:
    fields = group.fields
    status, opens = fields.get("registration_status"), fields.get("registration_opens_date")
    disputed_openings = group.conflict_values.get("registration_opens_date", [])
    opened_by_every_account = bool(disputed_openings) and all(day <= today for day in disputed_openings)
    if status in NOT_OPEN_STATUSES and not opens and not opened_by_every_account:
        return status, "not_open", "registration_status"
    return None


def _deadline_passed(group: Any, instant: datetime, today: date) -> Verdict | None:
    fields = group.fields
    instants = group.conflict_values.get("deadline_instant", [])
    instant_cutoff = fields.get("deadline_instant")
    if bool(instants and all(instant >= limit for limit in instants)) or (instant_cutoff and instant >= instant_cutoff):
        return "closed", "deadline_passed", "deadline_instant"
    days = group.conflict_values.get("deadline_date", [])
    cutoff_day = fields.get("deadline_date")
    passed = bool(days and all(today > day for day in days)) or (
        not instant_cutoff and cutoff_day and today > cutoff_day
    )
    if passed:
        return "closed", "deadline_passed", "deadline_date"
    return None
