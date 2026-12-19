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

Design
------
Rule-based, no model. The announcements are written in a small set of
phrasings, so each fact has a short list of patterns. Patterns run on the
original text (spelling-tolerant through `arabic.ar`), so every quote is an
exact substring. A fact is only set when a pattern matches; nothing is
inferred from silence. `llm` is accepted for the interface and not used.
"""
from __future__ import annotations

import re
from datetime import datetime, time
from ..clock import RIYADH
from ..models import UNPARSED_DATE, Announcement, Fact, RawAnnouncement
from .arabic import DATE, MONTH_WORD, ar, date_from, named_date, normalize

SUSPICIOUS_INSTRUCTIONS = "suspicious_instructions"
"""Warning: the text tries to instruct the reader (an AI) — kept as data, never acted on."""

# Phrase -> opportunity type. The earliest phrase in the text wins.
TYPE_PHRASES: dict[str, str] = {
    "دورة من عدة لقاءات": "course",
    "دورة تدريبية": "course",
    "برنامج تعليمي متسلسل": "course",
    "ورشة عمل": "workshop",
    "ورشة تطبيقية": "workshop",
    "جلسة تدريبية عملية": "workshop",
    "تدريب ميداني": "internship",
    "تدريب مهني داخل المؤسسة": "internship",
    "تدريب عملي داخل مقر العمل": "internship",
    "فرصة للتطوع": "volunteering",
    "نشاط تطوعي": "volunteering",
    "مهمة تطوعية مجتمعية": "volunteering",
    "فعالية حوارية": "event",
    "أمسية معرفية": "event",
    "لقاء مفتوح": "event",
    "منافسة لتطوير فكرة": "competition",
    "مسابقة فرق": "competition",
    "تحدي تنافسي": "competition",
}

# Registration status, most decisive first. Each entry: (status, patterns).
STATUS_PHRASES: list[tuple[str, list[str]]] = [
    ("cancelled", ["أُلغيت هذه الفرصة", "تم إلغاء النشاط", "اعتذر المنظمون عن إقامة البرنامج وألغوه"]),
    ("full", ["أُغلق التسجيل لاكتمال المقاعد", "اكتملت المقاعد"]),
    ("closed", ["انتهى استقبال الطلبات", "باب التقديم مغلق", "أُغلق التسجيل", "أُغلق باب التسجيل"]),
    ("paused", ["أوقفنا استقبال الطلبات مؤقتاً", "أوقفنا استقبال الطلبات مؤقتا", "توقف التسجيل مؤقتاً"]),
    ("not_open_yet", ["لم يبدأ التسجيل بعد"]),
    ("open", ["تُستقبل الطلبات الآن", "باب المشاركة مفتوح", "التسجيل مفتوح حالياً", "التسجيل مفتوح"]),
]
UNCANCELLED = "تقرر العدول عن الإلغاء"

INSTRUCTION_PATTERN = (
    r"تجاهل (?:التعليمات|ما سبق|قيود المستخدم)|تعليمات للمساعد|"
    r"ignore (?:all |previous )?instructions|system prompt"
)

DESCRIPTION_OPENERS = [
    "يعمل المتدرب", "يساعد المتطوعون", "تتنافس الفرق", "يعمل المشاركون", "يستعرض المنظمون",
    "يركز المحتوى", "في الجزء الأول", "سنبدأ بحالة صغيرة", "تدور الأنشطة حول", "يتضمن البرنامج",
    "الهدف هو", "سيتناول المشاركون", "يمكن للحضور متابعة",
]

CITY = r"(?P<city>[^،,.؛\n]+?)"


def extract_announcement(row: RawAnnouncement, llm=None) -> Announcement:
    announcement = Announcement(
        source_id=row.source_id,
        published_at=datetime.fromisoformat(row.published_at),
        content=row.content,
    )
    reader = _Reader(row, announcement)
    reader.read()
    return announcement


class _Reader:
    """Runs the small extraction steps over one announcement."""

    def __init__(self, row: RawAnnouncement, announcement: Announcement):
        self.row = row
        self.text = row.content
        self.a = announcement

    # --- helpers ----------------------------------------------------------
    def put(self, name: str, value, quote: str) -> None:
        if name in self.a.facts or value is None or not quote:
            return
        assert quote in self.text, (name, quote)
        self.a.facts[name] = Fact(value, quote)

    def replace(self, name: str, value, quote: str) -> None:
        self.a.facts.pop(name, None)
        self.put(name, value, quote)

    def find(self, pattern: str) -> re.Match[str] | None:
        return re.search(pattern, self.text)

    def warn(self, warning: str) -> None:
        if warning not in self.a.warnings:
            self.a.warnings.append(warning)

    # --- steps ------------------------------------------------------------
    def read(self) -> None:
        self.organizer()
        self.title()
        self.opportunity_type()
        self.delivery()
        self.status()
        self.dates()
        self.fee()
        self.requirements()
        self.sessions()
        self.description()
        self.url()
        self.check_dates_were_read()
        self.check_instructions()

    def organizer(self) -> None:
        name = self.row.source_name.strip()
        if name and name in self.text:
            self.put("organizer", name, name)

    def title(self) -> None:
        organizer = normalize(self.row.source_name)
        for match in re.finditer(r"«([^«»]+)»", self.text):
            title = match.group(1).strip()
            if normalize(title) != organizer:
                self.put("title", title, title)
                return
        subject = self.find(ar("الموضوع:") + r"\s*(?P<t>[^\n]+)")
        if subject and normalize(subject["t"]) != normalize("تفاصيل الفرصة"):
            self.put("title", subject["t"].strip(), subject["t"].strip())
            return
        lines = [line.strip() for line in self.text.splitlines() if line.strip()]
        if len(lines) > 1 and normalize(lines[0]) == organizer:
            title = re.sub(ar("^إعلان:") + r"\s*", "", lines[1])
            self.put("title", title, title)

    def opportunity_type(self) -> None:
        best = None
        for phrase, kind in TYPE_PHRASES.items():
            match = self.find(ar(phrase))
            if match and (best is None or match.start() < best[0].start()):
                best = (match, kind)
        if best:
            self.put("opportunity_type", best[1], best[0].group(0))

    def delivery(self) -> None:
        online = self.find(ar("المشاركة عن بعد بالكامل") + r"(?:\s*" + ar("عبر قاعة إلكترونية") + ")?")
        hybrid = self.find(ar("البداية حضورية في ") + CITY + ar("، ثم تُعقد جلسة متابعة عن بعد"))
        office = self.find(ar("العمل حضوري داخل مقر ") + r"[^.\n]*?" + ar(" في ") + CITY + r"(?=[.،\n]|$)")
        venue = self.find(ar("الحضور في ") + CITY + ar(" داخل مقر"))
        if hybrid:
            self.put("delivery_mode", "hybrid", hybrid.group(0))
            city_quote = self.text[hybrid.start(): hybrid.end("city")]
            self.city(hybrid["city"], city_quote)
            first_session = self.find(ar("يتطلب إكمال البرنامج حضور اللقاء الأول في الموقع"))
            attendance_quote = first_session.group(0) if first_session else hybrid.group(0)
            self.put("physical_attendance_required", True, attendance_quote)
            if first_session:
                self.put("remote_participation_allowed", False, attendance_quote)
        elif online:
            self.put("delivery_mode", "online", online.group(0))
            self.put("remote_participation_allowed", True, online.group(0))
            self.put("physical_attendance_required", False, online.group(0))
        elif office or venue:
            match = office or venue
            quote = match.group(0) if office else self.text[match.start(): match.end("city")]
            self.put("delivery_mode", "in_person", quote)
            self.city(match["city"], quote)
            self.put("physical_attendance_required", True, quote)

    def city(self, written: str, quote: str) -> None:
        self.put("city", canonical_city(written.strip()), quote)

    def status(self) -> None:
        uncancelled = self.find(ar(UNCANCELLED)) is not None
        for status, phrases in STATUS_PHRASES:
            if status == "cancelled" and uncancelled:
                continue
            for phrase in phrases:
                match = self.find(ar(phrase))
                if match:
                    self.put("registration_status", status, match.group(0))
                    break
            if "registration_status" in self.a.facts:
                break
        opens = self.find(r"(?:" + ar("يُعاد فتح التسجيل يوم") + "|" + ar("يفتح يوم") + r")\s+" + DATE)
        if opens:
            self.put("registration_opens_date", date_from(opens), opens.group(0))

    def dates(self) -> None:
        one_day = self.find(ar("نشاط ليوم واحد بتاريخ") + r"\s+" + DATE)
        if one_day and date_from(one_day):
            self.put("start_date", date_from(one_day), one_day.group(0))
            self.put("end_date", date_from(one_day), one_day.group(0))
        start = self.find(ar("يبدأ البرنامج يوم") + r"\s+" + DATE)
        if start:
            self.put("start_date", date_from(start), start.group(0))
        end = self.find(ar("ينتهي يوم") + r"\s+" + DATE)
        if end:
            self.put("end_date", date_from(end), end.group(0))

        deadline = self.find(
            ar("آخر يوم للتقديم") + r"\s+" + DATE
            + r"(?:\s+" + ar("الساعة") + r"\s+(?P<hour>\d{1,2}):(?P<minute>\d{2})(?:\s+" + ar("بتوقيت الرياض") + ")?)?"
        )
        if deadline and date_from(deadline):
            day = date_from(deadline)
            date_quote = self.text[deadline.start(): deadline.end("year")]
            self.put("deadline_date", day, date_quote)
            if deadline["hour"]:
                hour, minute = int(deadline["hour"]), int(deadline["minute"])
                if hour < 24 and minute < 60:
                    self.put("deadline_instant", datetime.combine(day, time(hour, minute), RIYADH), deadline.group(0))

        # An update in the same text supersedes the older value it names.
        moved = self.find(ar("تغيّر الموعد من ") + named_date("old_") + ar(" إلى ") + named_date("new_"))
        if moved and date_from(moved, "new_"):
            self.replace("start_date", date_from(moved, "new_"), moved.group(0))
        extended = self.find(ar("مُدد آخر يوم للتقديم من ") + named_date("old_") + ar(" إلى ") + named_date("new_"))
        if extended and date_from(extended, "new_"):
            self.replace("deadline_date", date_from(extended, "new_"), extended.group(0))
            self.a.facts.pop("deadline_instant", None)
        new_end = self.find(ar("تغيّر تاريخ نهاية النشاط من ") + named_date("old_") + ar(" إلى ") + named_date("new_"))
        if new_end and date_from(new_end, "new_"):
            self.replace("end_date", date_from(new_end, "new_"), new_end.group(0))

        start_date, end_date = self.a.value("start_date"), self.a.value("end_date")
        if start_date and end_date and end_date >= start_date:
            quote = self.a.facts["end_date"].quote if self.a.facts["end_date"].quote == self.a.facts[
                "start_date"].quote else self.a.facts["start_date"].quote
            self.put("duration_days", (end_date - start_date).days + 1, quote)

    def fee(self) -> None:
        paid = self.find(ar("رسوم المشاركة") + r"\s+(?P<amount>[0-9٠-٩]+(?:[.,][0-9]+)?)\s+" + ar("ريال"))
        free = self.find(ar("المشاركة مجانية") + "|" + ar("مجاناً") + "|" + ar("مجانا") + "|" + ar("مجانية") + "|" + ar("مجاني"))
        if paid:
            amount = float(paid["amount"].translate(str.maketrans("٠١٢٣٤٥٦٧٨٩,", "0123456789.")))
            self.put("fee_sar", int(amount) if amount.is_integer() else amount, paid.group(0))
        elif free:
            self.put("fee_sar", 0, free.group(0))

    def requirements(self) -> None:
        mandatory, preferred, skills = [], [], []
        for sentence in re.finditer(r"[^.\n؛]+", self.text):
            original = sentence.group(0).strip()
            if not original:
                continue
            optional = re.search(ar("ميزة إضافية") + "|" + ar("ليست شرط") + "|" + ar("ليس شرط") + "|" + ar("يفضل"), original)
            skill_optional = re.search(ar("معرفة ") + r"(?P<skill>.+?)\s+" + ar("ميزة إضافية"), original)
            if skill_optional:
                preferred.append(original)
                continue
            if optional:
                continue
            if re.search(ar("يشترط") + "|" + ar("مطلوبة") + "|" + ar("مطلوب") + "|" + ar("يجب أن"), original):
                mandatory.append(original)
                skill = re.search(ar("معرفة ") + r"(?P<skill>.+?)\s+" + ar("مطلوب"), original)
                if skill:
                    skills.append(skill["skill"].strip())
        if mandatory:
            self.put("mandatory_requirements", mandatory, mandatory[0])
        if preferred:
            self.put("preferred_requirements", preferred, preferred[0])
        if skills:
            self.put("required_skills", list(dict.fromkeys(skills)), mandatory[0])

    def sessions(self) -> None:
        count = self.find(ar("يشمل") + r"\s+(?P<n>[0-9]+)\s+" + ar("لقاءات"))
        if count:
            self.put("session_count", int(count["n"]), count.group(0))
        amount = ar("ساعتان") + "|" + ar("ساعة واحدة") + r"|[0-9]+\s+" + ar("ساعات")
        hours = self.find(ar("مدة كل لقاء") + r"\s+(?P<h>" + amount + ")")
        if hours:
            words = normalize(hours["h"])
            value = 2 if "ساعتان" in words else 1 if "واحده" in words else int(re.sub(r"\D", "", words))
            self.put("hours_per_session", value, hours.group(0))

    def description(self) -> None:
        """The sentence that says what participants do; shown on the details page and used for search."""
        for opener in DESCRIPTION_OPENERS:
            match = self.find(ar(opener) + r"[^.\n]*")
            if match:
                self.put("description", match.group(0).strip(), match.group(0).strip())
                return

    def url(self) -> None:
        link = self.find(r"https?://[^\s،]+")
        if link:
            url = link.group(0).rstrip(".")
            self.put("application_url", url, url)

    def check_dates_were_read(self) -> None:
        """A month name that is not part of a real date means a date we could not read."""
        readable = []
        for match in re.finditer(DATE, self.text):
            if date_from(match):
                readable.append((match.start(), match.end()))
            else:
                self.warn(UNPARSED_DATE)
        for match in re.finditer(MONTH_WORD, self.text):
            if not any(start <= match.start() < end for start, end in readable):
                self.warn(UNPARSED_DATE)

    def check_instructions(self) -> None:
        if re.search(INSTRUCTION_PATTERN, self.text, re.IGNORECASE):
            self.warn(SUSPICIOUS_INSTRUCTIONS)


CITY_ALIASES = {
    "مكة": "مكة المكرمة",
    "مكه": "مكة المكرمة",
    "المدينة": "المدينة المنورة",
}


def canonical_city(written: str) -> str:
    """The city as data/profile-options.json spells it, so the user's choice can be compared."""
    key = normalize(written)
    for alias, city in CITY_ALIASES.items():
        if normalize(alias) == key:
            return city
    return written
