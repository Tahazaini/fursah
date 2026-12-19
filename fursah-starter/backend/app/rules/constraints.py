"""Block: does an opportunity fit what the user asked for and who they are?

Spec
----
check_constraints(opp, filters, profile) -> ConstraintResult

Input:  an Opportunity, the SearchFilters from understanding, and the
        UserProfile from the request (schemas.py).
Output: verdict "fits", "fails" or "unknown", with `reasons` (why it fails),
        `unknowns` (which fields the data does not state) and
        `missing_profile_fields` (what the user would need to tell us).

Rules of meaning (the check tests each one):
- City: fits when the city is one the user asked for, or the opportunity can be
  joined remotely (online, or remote participation allowed and attendance not
  required). No city stated and not remote -> unknown.
- Type and delivery mode: must be one asked for, when any were asked for.
  A type in `excluded_types` fails.
- Dates: the opportunity must fall inside available_from..available_to when
  either is given. A missing start or end date -> unknown, not fits.
- Budget: an unknown fee is not free. fee_sar missing -> unknown; fee_sar over
  max_budget_sar -> fails; 0 fits any budget.
- Duration: over max_duration_days fails; missing -> unknown.
- Skills: required_skills `[]` means none are needed -> fits. `None` means the
  announcement does not say -> unknown. A required skill the profile lacks
  fails; profile.skills None means the user has not said -> put "skills" in
  missing_profile_fields.
- Eligibility (who may apply) is not registration status. Registration is the
  availability block's job; do not check it here.
- A field in `opp.conflicts` that a filter depends on -> unknown.
- Overall: any fail -> "fails"; else any unknown -> "unknown"; else "fits".

Check: checks/test_constraints.py.
"""
from __future__ import annotations

from ..models import ConstraintResult, Opportunity, SearchFilters
from ..schemas import UserProfile


def check_constraints(opp: Opportunity, filters: SearchFilters, profile: UserProfile) -> ConstraintResult:
    raise NotImplementedError("check_constraints")
