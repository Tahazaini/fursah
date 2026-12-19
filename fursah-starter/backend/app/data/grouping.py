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
"""
from __future__ import annotations

from ..models import Announcement, Opportunity


def group_announcements(items: list[Announcement]) -> list[Opportunity]:
    raise NotImplementedError("group_announcements")
