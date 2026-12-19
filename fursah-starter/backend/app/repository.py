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

import logging
import threading
from datetime import date, datetime
from pathlib import Path

from .data.extraction import SUSPICIOUS_INSTRUCTIONS
from .data.store import read_store
from .models import UNPARSED_DATE, Opportunity
from .rules.availability import availability
from .schemas import EligibilityRequirements, OpportunityDetailsResponse

logger = logging.getLogger(__name__)

FIELD_WORDS = {
    "fee_sar": "رسوم المشاركة",
    "deadline_date": "آخر يوم للتقديم",
    "deadline_instant": "موعد إغلاق التقديم",
    "start_date": "تاريخ البداية",
    "end_date": "تاريخ النهاية",
    "city": "المدينة",
    "delivery_mode": "طريقة الحضور",
    "registration_status": "حالة التسجيل",
    "registration_opens_date": "موعد فتح التسجيل",
    "opportunity_type": "نوع الفرصة",
    "required_skills": "المهارات المطلوبة",
    "mandatory_requirements": "شروط المشاركة",
}
STATUS_WORDS = {
    "open": "مفتوح", "closed": "مغلق", "cancelled": "ملغى", "full": "مكتمل",
    "not_open_yet": "لم يُفتح بعد", "paused": "متوقف مؤقتاً", "unknown": "غير معروف",
}
MODE_WORDS = {"in_person": "حضوري", "online": "عن بُعد", "hybrid": "مدمج"}


def describe_value(field: str, value) -> str:
    """A conflicting value written the way a user reads it."""
    if field == "fee_sar":
        return "مجانية" if value == 0 else f"{value:g} ريال"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if field == "registration_status":
        return STATUS_WORDS.get(value, str(value))
    if field == "delivery_mode":
        return MODE_WORDS.get(value, str(value))
    if isinstance(value, list):
        return "، ".join(map(str, value))
    return str(value)


def data_warnings(opportunity: Opportunity) -> list[str]:
    """What the user should double-check about this opportunity, in plain Arabic."""
    warnings = []
    for field in sorted(opportunity.conflicts):
        values = " أو ".join(describe_value(field, v) for v in opportunity.conflict_values.get(field, []))
        words = FIELD_WORDS.get(field, "إحدى المعلومات")
        warnings.append(f"تختلف الإعلانات في {words}: {values}. تحقق من الجهة المنظمة قبل التقديم.")
    if UNPARSED_DATE in opportunity.warnings:
        warnings.append("يذكر أحد الإعلانات تاريخاً لم نتمكن من قراءته؛ راجع الإعلان الأصلي.")
    if SUSPICIOUS_INSTRUCTIONS in opportunity.warnings:
        warnings.append("يحتوي أحد الإعلانات على نص غير معتاد تم تجاهله؛ اعتمد على المصدر الرسمي.")
    return warnings


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


class OpportunityRepository:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.prepared_dir = self.data_dir / "prepared"
        self._lock = threading.Lock()
        self._loaded = False
        self._error: str | None = None
        self._by_id: dict[str, Opportunity] = {}
        self._ordered: list[Opportunity] = []
        self._skipped: dict[str, str] = {}
        self.fingerprint = ""

    # --- loading ----------------------------------------------------------
    def _load(self) -> bool:
        if self._loaded:
            return True
        with self._lock:
            if self._loaded:
                return True
            try:
                opportunities, skipped, fingerprint = read_store(self.prepared_dir)
            except FileNotFoundError:
                self._error = f"no store in {self.prepared_dir}; run: python -m app.data.prepare"
                return False
            except Exception as exc:  # a broken store must not crash /ready
                self._error = f"the store could not be read: {exc}"
                logger.exception("could not load the prepared store")
                return False
            self._ordered = opportunities
            self._by_id = {o.opportunity_id: o for o in opportunities}
            self._skipped = skipped
            self.fingerprint = fingerprint
            self._loaded = True
            self._error = None
            return True

    def _require(self) -> None:
        if not self._load():
            raise FileNotFoundError(self._error or "the prepared store is not available")

    # --- public -----------------------------------------------------------
    def is_ready(self) -> bool:
        try:
            return self._load() and bool(self._ordered)
        except Exception:  # never raise from the readiness check
            return False

    def all(self) -> list[Opportunity]:
        self._require()
        return list(self._ordered)

    def skipped(self) -> dict[str, str]:
        self._require()
        return dict(self._skipped)

    def get(self, opportunity_id: str) -> Opportunity | None:
        self._require()
        return self._by_id.get(opportunity_id)

    def get_details(self, opportunity_id: str, now: datetime) -> OpportunityDetailsResponse | None:
        opportunity = self.get(opportunity_id)
        if opportunity is None:
            return None
        o = opportunity
        mandatory = o.value("mandatory_requirements")
        preferred = o.value("preferred_requirements")
        sessions, hours = o.value("session_count"), o.value("hours_per_session")
        return OpportunityDetailsResponse(
            evidence_version=self.fingerprint[:12] or None,
            opportunity_id=o.opportunity_id,
            canonical_id=o.opportunity_id,
            title=o.value("title") or o.opportunity_id,
            opportunity_type=o.value("opportunity_type"),
            description=o.value("description"),
            location=o.value("city"),
            delivery_mode=o.value("delivery_mode"),
            start_date=_iso(o.value("start_date")),
            end_date=_iso(o.value("end_date")),
            remote_participation_allowed=o.value("remote_participation_allowed"),
            physical_attendance_required=o.value("physical_attendance_required"),
            duration=o.value("duration_days"),
            session_count=sessions,
            hours_per_session=hours,
            total_hours=sessions * hours if sessions and hours else None,
            application_url=o.value("application_url"),
            deadline=_iso(o.value("deadline_instant") or o.value("deadline_date")),
            application_status=availability(o, now).state,
            topics=[t for t in [o.value("title")] if t],
            eligibility_requirements=(
                EligibilityRequirements(mandatory=mandatory, preferred=preferred)
                if mandatory is not None or preferred is not None else None
            ),
            required_skills=o.value("required_skills"),
            cost=o.value("fee_sar"),
            source_ids=list(o.source_ids),
            last_verified_at=None,
            data_warnings=data_warnings(o),
        )
