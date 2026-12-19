"""Block: read one raw announcement into facts.

Spec
----
extract_announcement(row, llm=None) -> Announcement

Input:  one RawAnnouncement (a row of data/raw/raw_opportunities.csv).
        `llm` is optional: pass a ModelClient if you want the model to help.
Output: an Announcement whose `facts` hold every fact the text states, each as
        Fact(value, quote). The keys and value types are listed in models.py
        (Announcement). Dates are `date`; a deadline with a time of day is an
        aware `datetime` in Riyadh time (deadline_instant).

Rules:
- `quote` is copied exactly from `row.content`, so it can be found in it.
- Unknown stays unknown: if the text does not state a fact, leave the key out.
  A fee that is not stated is not 0; a missing city is not the user's city.
- "Free" / «مجاني» is fee_sar = 0 with a quote; silence is no fee_sar at all.
- required_skills: [] only when the text says no skills are needed; leave the
  key out when it says nothing.
- If the text mentions a date you cannot read, add UNPARSED_DATE (models.py)
  to `warnings` instead of guessing.
- `published_at` is parsed from row.published_at (ISO 8601).

Example:
  content «ورشة بايثون حضورية في جدة، التسجيل مجاني ويغلق 20 أكتوبر 2026»
  -> facts: opportunity_type=workshop, city=جدة, delivery_mode=in_person,
            fee_sar=0, deadline_date=2026-10-20, each with its quote.

Check: checks/test_extraction.py compares your facts with
data/samples/labelled_announcements.jsonl.
"""
from __future__ import annotations

from ..models import Announcement, RawAnnouncement


def extract_announcement(row: RawAnnouncement, llm=None) -> Announcement:
    raise NotImplementedError("extract_announcement")
