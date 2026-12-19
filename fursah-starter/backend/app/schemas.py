"""Fixed public HTTP contracts consumed by the frontend. Internal models live separately."""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
MediumText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
LevelText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class DiscoveryStatus(str, Enum):
    OK = "ok"
    NO_MATCH = "no_match"
    NEEDS_INFO = "needs_info"
    ERROR = "error"


class EligibilityStatus(str, Enum):
    CONFIRMED = "confirmed"
    UNCERTAIN = "uncertain"


class Skill(BaseModel):
    name: ShortText
    level: LevelText | None = None


class UserProfile(BaseModel):
    user_id: str | None = Field(default=None, max_length=120)
    education_level: ShortText | None = None
    field_of_study: MediumText | None = None
    city: ShortText | None = None
    interests: list[ShortText] = Field(default_factory=list, max_length=120)
    skills: list[Skill] | None = Field(default=None, max_length=120)

    @field_validator("skills")
    @classmethod
    def unique_skills(cls, values):
        names = [s.name for s in values or []]
        if len(names) != len(set(names)):
            raise ValueError("لا تضف المهارة نفسها أكثر من مرة.")
        return values


class SearchConstraints(BaseModel):
    location_preference: list[ShortText] | None = Field(default=None, max_length=120)
    opportunity_types: list[Literal["workshop", "course", "internship", "competition", "volunteering", "event"]] = (
        Field(default_factory=list)
    )
    delivery_modes: list[Literal["in_person", "online", "hybrid"]] = Field(default_factory=list)
    available_from: date | None = None
    available_to: date | None = None
    max_duration_days: int | None = Field(default=None, strict=True, gt=0)
    max_budget_sar: float | None = Field(default=None, strict=True, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_dates(self) -> "SearchConstraints":
        if (
            self.available_from is not None
            and self.available_to is not None
            and self.available_from > self.available_to
        ):
            raise ValueError("available_from must be before or equal to available_to")
        return self


class DiscoveryRequest(BaseModel):
    request_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    constraint_resolution: Literal["profile", "query"] | None = None
    query: str = Field(min_length=1, max_length=2000)
    profile: UserProfile
    constraints: SearchConstraints

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query must contain non-whitespace characters")
        return value


class Recommendation(BaseModel):
    evidence_version: NonBlank | None = None
    opportunity_id: NonBlank
    title: NonBlank
    opportunity_type: str | None = None
    location: str | None = None
    delivery_mode: str | None = None
    deadline: str | None = None
    application_status: str | None = None
    eligibility_status: EligibilityStatus
    reason: str
    caveats: list[str] = Field(default_factory=list)
    source_ids: list[NonBlank] = Field(min_length=1)
    relevance_score: float | None = Field(default=None, ge=0, le=100)
    next_action: str | None = None


def _ok_problem(response: DiscoveryResponse) -> str | None:
    if not 1 <= len(response.recommendations) <= 3:
        return "ok responses require 1 to 3 recommendations"
    if response.missing_fields:
        return "ok responses cannot include missing_fields"
    if response.error_code is not None:
        return "ok responses cannot include error_code"
    return None


def _no_match_problem(response: DiscoveryResponse) -> str | None:
    if response.recommendations or response.missing_fields or response.error_code is not None:
        return "no_match must have empty recommendations/missing_fields and no error_code"
    return None


def _needs_info_problem(response: DiscoveryResponse) -> str | None:
    if response.recommendations:
        return "needs_info cannot include recommendations"
    if not response.missing_fields:
        return "needs_info requires at least one missing field"
    if response.error_code is not None:
        return "needs_info cannot include error_code"
    return None


def _error_problem(response: DiscoveryResponse) -> str | None:
    if response.recommendations or response.missing_fields:
        return "error must have empty recommendations and missing_fields"
    if not response.error_code:
        return "error requires error_code"
    return None


class DiscoveryResponse(BaseModel):
    request_id: NonBlank
    status: DiscoveryStatus
    message: str
    recommendations: list[Recommendation] = Field(default_factory=list)
    missing_fields: list[NonBlank] = Field(default_factory=list)
    error_code: NonBlank | None = None
    interpreted_filters: list[str] = Field(default_factory=list)
    missing_explanations: list[str] = Field(default_factory=list)
    constraint_conflict: bool = False

    @model_validator(mode="after")
    def enforce_outcome_contract(self) -> "DiscoveryResponse":
        problem = _OUTCOME_PROBLEMS[self.status](self)
        if problem:
            raise ValueError(problem)
        return self


class ApiErrorDetail(BaseModel):
    field: str | None = None
    message: str


class ApiErrorResponse(BaseModel):
    request_id: NonBlank
    error_code: NonBlank
    message: str
    details: list[ApiErrorDetail] = Field(default_factory=list)


class HealthResponse(BaseModel):
    status: str
    service: str


class ReadinessResponse(BaseModel):
    status: str
    checks: dict[str, bool]
    details: dict[str, str] = Field(default_factory=dict)


class EligibilityRequirements(BaseModel):
    """Source-supported Arabic statements; null is unknown, [] explicitly none."""

    mandatory: list[NonBlank] | None = None
    preferred: list[NonBlank] | None = None


class OpportunityDetailsResponse(BaseModel):
    evidence_version: NonBlank | None = None
    opportunity_id: NonBlank
    canonical_id: str | None = None
    title: NonBlank
    opportunity_type: str | None = None
    description: str | None = None
    location: str | None = None
    delivery_mode: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    remote_participation_allowed: bool | None = None
    physical_attendance_required: bool | None = None
    duration: int | None = Field(default=None, gt=0)
    session_count: int | None = Field(default=None, gt=0)
    hours_per_session: float | None = Field(default=None, gt=0, le=24)
    total_hours: float | None = Field(default=None, gt=0)
    application_url: str | None = None
    required_documents_ar: list[str] | None = None
    application_steps_ar: list[str] | None = None
    capacity: int | None = Field(default=None, gt=0)
    deadline: str | None = None
    application_status: str | None = None
    topics: list[str] = Field(default_factory=list)
    eligibility_requirements: EligibilityRequirements | None = None
    required_skills: list[str] | None = None
    cost: float | None = None
    source_ids: list[NonBlank] = Field(min_length=1)
    last_verified_at: str | None = None
    data_warnings: list[str] = Field(default_factory=list)


_OUTCOME_PROBLEMS = {
    DiscoveryStatus.OK: _ok_problem,
    DiscoveryStatus.NO_MATCH: _no_match_problem,
    DiscoveryStatus.NEEDS_INFO: _needs_info_problem,
    DiscoveryStatus.ERROR: _error_problem,
}
