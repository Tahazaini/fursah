"""The tools the model may call during the reading turn: one decorated function each, registered in TOOLS."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .cards import Shortlist
from .grouping import Opportunity
from .infrastructure.errors import ErrorCode, FursahError

_DETAIL_FIELDS = (
    "fee_sar",
    "delivery_mode",
    "physical_attendance_required",
    "registration_status",
    "mandatory_requirements",
)


@dataclass(frozen=True)
class Tool:
    description: str
    run: Callable[[str, Shortlist], dict[str, Any]]


TOOLS: dict[str, Tool] = {}


def tool(description: str):
    """Register a function as a tool under its own name. The model is offered it, with this description."""

    def register(run: Callable[[str, Shortlist], dict[str, Any]]):
        TOOLS[run.__name__] = Tool(description, run)
        return run

    return register


def _opportunity_details(group: Opportunity) -> dict[str, Any]:
    return {
        "opportunity_id": group.opportunity_id,
        "source_ids": group.source_ids,
        "facts": {name: group.fields.get(name) for name in _DETAIL_FIELDS},
        "evidence": [{"source_id": a.source_id, "quotes": a.evidence} for a in group.announcements],
        "warnings": group.warnings,
    }


@tool("Read the facts and the evidence quotes of one catalog entry. The argument is its catalog number.")
def get_opportunity_details(catalog_number: str, shortlist: Shortlist) -> dict[str, Any]:
    stripped = catalog_number.strip()
    if not stripped.isascii() or not stripped.isdigit():
        raise FursahError(ErrorCode.TOOL)
    catalog_id = int(stripped)
    groups = shortlist.entries.get(catalog_id)
    if not groups:
        raise FursahError(ErrorCode.TOOL)
    return {
        "catalog_id": catalog_id,
        "opportunities": [_opportunity_details(group) for group in groups],
    }
