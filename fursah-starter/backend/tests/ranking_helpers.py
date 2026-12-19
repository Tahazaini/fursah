from datetime import date

from app.eligibility import evaluate
from app.data import Announcement
from conftest import DEFAULT_NOW as NOW, interpret_reading, make_opportunity, make_request


def workshop_opp(
    oid: str,
    title: str,
    content: str,
    *,
    delivery_mode: str = "online",
    city: str | None = None,
    beginner_friendly: bool = False,
):
    ann = Announcement(
        source_id=f"S-{oid}",
        source_type="web",
        source_name="src",
        published_at=NOW,
        content=content,
        sha256="0" * 64,
        fields={"title": title, "registration_status": "open", "beginner_friendly": beginner_friendly},
        evidence={},
    )
    return make_opportunity(
        oid,
        source_ids=[ann.source_id],
        announcements=[ann],
        title=title,
        delivery_mode=delivery_mode,
        remote_participation_allowed=delivery_mode == "online",
        city=city,
        start_date=date(2026, 10, 25),
        end_date=date(2026, 10, 26),
        beginner_friendly=beginner_friendly,
    )


def sample_group(**fields):
    return make_opportunity("sample", source_ids=["source-a"], **{"title": "تحليل البيانات", "fee_sar": 75, **fields})


def assess(item, q=None, instant=NOW, **reading_overrides):
    q = q or make_request()
    if "topic" not in reading_overrides and q.query:
        reading_overrides["topic"] = q.query
    return evaluate(item, q, interpret_reading(q, **reading_overrides), instant)
