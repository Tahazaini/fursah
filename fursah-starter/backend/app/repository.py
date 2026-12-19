"""Block: load your prepared store and answer lookups.

Spec
----
OpportunityRepository(data_dir)        data_dir is the project's data/ folder;
                                       your store is in data_dir / "prepared".
  is_ready() -> bool                   True when the store loads. The server's
                                       /ready check calls it; never raise here.
  all() -> list[Opportunity]           every opportunity.
  skipped() -> dict[str, str]          source_id -> why it is not in any
                                       opportunity (may be empty).
  get(opportunity_id) -> Opportunity | None
  get_details(opportunity_id, now) -> OpportunityDetailsResponse | None
                                       what the details page shows; None for an
                                       unknown ID (the server answers 404).

Rules:
- Load once and keep it in memory; the server creates one repository.
- get_details fills OpportunityDetailsResponse (schemas.py) from the settled
  facts: unknown fields stay None, `source_ids` lists every announcement,
  `application_status` comes from rules.availability, `data_warnings` lists
  conflicts in words a user understands.

Check: checks/test_repository.py.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .models import Opportunity
from .schemas import OpportunityDetailsResponse


class OpportunityRepository:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)

    def is_ready(self) -> bool:
        return False

    def all(self) -> list[Opportunity]:
        raise NotImplementedError("OpportunityRepository.all")

    def skipped(self) -> dict[str, str]:
        raise NotImplementedError("OpportunityRepository.skipped")

    def get(self, opportunity_id: str) -> Opportunity | None:
        raise NotImplementedError("OpportunityRepository.get")

    def get_details(self, opportunity_id: str, now: datetime) -> OpportunityDetailsResponse | None:
        raise NotImplementedError("OpportunityRepository.get_details")
