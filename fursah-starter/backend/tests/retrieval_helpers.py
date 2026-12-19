from datetime import datetime, timedelta, timezone

from app.grouping import Opportunity
from app.data import Announcement


T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def ann(source_id: str, content: str, sha: str | None = None, days: int = 0, **fields):
    return Announcement(
        source_id=source_id,
        source_type="news",
        source_name="src",
        published_at=T0 + timedelta(days=days),
        content=content,
        sha256=sha or f"sha-{source_id}-{content}",
        fields=fields,
    )


def group(oid: str, *announcements: Announcement, **fields) -> Opportunity:
    return Opportunity(oid, "v", fields, [a.source_id for a in announcements], list(announcements))
