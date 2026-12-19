"""Arabic wording for what an opportunity is: its link, title, organizer, type, place, attendance, fee and size."""

from __future__ import annotations

import re

from .announcement_reading import Reading, first_safe_link

_NUMBER_WORDS = {
    "واحد": 1,
    "واحدة": 1,
    "اثنان": 2,
    "اثنتان": 2,
    "ثلاث": 3,
    "ثلاثة": 3,
    "اربع": 4,
    "اربعة": 4,
    "خمس": 5,
    "خمسة": 5,
    "ست": 6,
    "ستة": 6,
    "سبع": 7,
    "سبعة": 7,
    "ثمان": 8,
    "ثمانية": 8,
    "تسع": 9,
    "تسعة": 9,
    "عشر": 10,
    "عشرة": 10,
}


_CITIES = "المدينة المنورة|مكة المكرمة|مكة|الاحساء|الرياض|جدة|الخبر|الدمام|بريدة|سكاكا|تبوك|الطائف|ينبع|جازان|نجران|حائل|ابها|الباحة|عرعر|القطيف|الجبيل|حفر الباطن|القريات|الخرج"


_AR_LINK = r"(?:للمعلومات|للتقديم|للتسجيل|رابط (?:التسجيل|التقديم|المعلومات)|الرابط التعليمي|التقديم عبر)\s*[:،؛]?\s*(https?://[^\s<>«»]+)"


def link(x: Reading) -> None:
    """The application link after an Arabic label."""
    first_safe_link(x, _AR_LINK)


def title_and_organizer(x: Reading) -> None:
    """The title in «quotes» or after a label, and who organizes it."""
    s, put = x.s, x.put
    quotes = list(re.finditer(r"«([^»]+)»", s.text))
    if quotes:
        first_is_organizer = re.search(r"يتضمن برنامج\s*$", s.text[: quotes[0].start()])
        title_match = quotes[1] if len(quotes) > 1 and first_is_organizer else quotes[0]
        put("title", s.quote(title_match, 1), title_match, 1)
    else:
        m = s.search(r"(?:الموضوع|عنوان|اعلان)\s*:\s*([^\n.]+)")
        if m:
            put("title", s.quote(m, 1).strip(), m, 1)

    kind = r"(?:ورشة|دورة|برنامج|تدريب|فرصة|نشاط|مسابقة|تحدي|منافسة|فعالية|امسية|لقاء|جلسة|مهمة)"
    organizer_patterns = [
        r"(?:تحديث|تصحيح|تذكير) من (.+?) (?:بتاريخ|لفرصة|بشان)",
        r"يتضمن برنامج «([^»]+)»",
        r"من تنظيم (.+?)(?=[.،؛]|$)",
        r"(?:ينظمه|تنظمه|يقدمها|ينظم|تنظم|يقدم) ([^.،؛]+?)(?= " + kind + r"|[.،؛]|$)",
        r"(?:لدي|لدى) ([^.،؛]+?) " + kind,
        kind + r"[^.]*? لدي ([^.،؛]+?)(?=[.،؛]|$)",
        r"وصلنا اعلان (.+?) عن ",
        r"يسر (.+?) الاعلان",
        r"يدعو (.+?) المهتمين",
        r"مع ([^.،؛«»]+?) في " + kind,
        r"«[^»]+»\s+من ([^.،؛]+)",
    ]
    for pattern in organizer_patterns:
        m = s.search(pattern)
        if m:
            put("organizer", s.quote(m, 1).strip(), m, 1)
            break


def opportunity_type(x: Reading) -> None:
    """The opportunity type from Arabic wording."""
    s, put = x.s, x.put
    type_patterns = [
        (
            "internship",
            r"تدريب (?:مهني داخل المؤسسة|عملي داخل مقر العمل|ميداني)|مهام[اا]? مهنية فعلية",
        ),
        ("workshop", r"ورشة(?: عمل| تطبيقية)?|جلسة تدريبية عملية"),
        ("course", r"دورة(?: تدريبية| من عدة لقاءات)?|برنامج تعليمي متسلسل"),
        ("competition", r"مسابقة(?: فرق)?|تحدي تنافسي|منافسة لتطوير فكرة"),
        ("volunteering", r"فرصة (?:للتطوع|تطوع|تطوعية)|نشاط تطوعي|مهمة تطوعية مجتمعية"),
        ("event", r"فعالية حوارية|امسية معرفية|لقاء مفتوح"),
    ]
    for value, pattern in type_patterns:
        m = s.search(pattern)
        if m:
            put("opportunity_type", value, m)
            break


def city(x: Reading) -> None:
    """A city named as the place of attendance."""
    s, put = x.s, x.put
    m = s.search(r"(?:البداية حضورية|الحضور|حضوري|حضورية|(?:العمل حضوري داخل مقر [^.]+?)) في (" + _CITIES + ")")
    if m:
        put("city", s.quote(m, 1), m)
        put("physical_attendance_required", True, m)
        put("delivery_mode", "in_person", m)


def remote(x: Reading) -> None:
    """Whether taking part remotely is offered, and whether the place is required."""
    a, s, put = x.a, x.s, x.put
    m = s.search(r"عن بعد|عبر الانترنت|اونلاين")
    if m:
        put("delivery_mode", "hybrid" if a.fields["delivery_mode"] == "in_person" else "online", m)
        put("remote_participation_allowed", True, m)
    m = s.search(
        r"(?:لا (?:يتطلب|يلزم|يشترط) حضور[اا]? (?:حضوري[اا]?|فعلي[اا]?|في الموقع)|لا يتطلب الحضور في الموقع|لا (?:يلزم|يشترط|يتطلب) حضور(?=[.،؛]|$))"
    )
    if m:
        put("physical_attendance_required", False, m)
    m = s.search(r"(?:يتطلب|يشترط|يلزم)[^.]*?حضور[^.]*?الموقع")
    if m and not s.text[max(0, m.start() - 4) : m.start()].strip().endswith("لا"):
        put("physical_attendance_required", True, m)


def physical_attendance(x: Reading) -> None:
    """A required visit in person overrides a remote option."""
    a = x.a
    if a.fields["physical_attendance_required"] is True and a.fields["remote_participation_allowed"] is True:
        a.fields["remote_participation_allowed"] = False
        a.evidence["remote_participation_allowed"] = a.evidence["physical_attendance_required"]
        if a.fields["delivery_mode"] == "online":
            a.warnings.append("المصدر يصف المشاركة عن بعد ويشترط حضورا فعليا؛ المشاركة الكاملة عن بعد غير مؤكدة")


def fee(x: Reading) -> None:
    """The fee in riyals, or free. Two different amounts are a conflict."""
    a, s, put = x.a, x.s, x.put
    zero_fee_pattern = r"(?:المشاركة مجانية|(?:البرنامج|النشاط|الورشة|الدورة) مجاني(?:ة)?|بدون رسوم|لا توجد رسوم)"
    m = s.search(zero_fee_pattern)
    if m:
        put("fee_sar", 0.0, m)
    m = s.search(r"(?:رسوم المشاركة|الرسوم|رسوم التسجيل)\s*:?\s*(\d+(?:[.,]\d+)?)\s*ريال")
    if m:
        put("fee_sar", float(m[1].replace(",", ".")), m)
    fee_matches = list(re.finditer(r"(?:رسوم المشاركة|الرسوم|رسوم التسجيل)\s*:?\s*(\d+(?:[.,]\d+)?)\s*ريال", s.text))
    fees = {float(m[1].replace(",", ".")) for m in fee_matches}
    if s.search(zero_fee_pattern):
        fees.add(0.0)
    if len(fees) > 1:
        a.fields["fee_sar"] = None
        a.warnings.append("رسوم متعارضة في المصدر؛ لم يختر المستخرج قيمة دون تصحيح")


def sessions(x: Reading) -> None:
    """The number of sessions and the hours of each."""
    s, put = x.s, x.put
    m = s.search(
        r"(?:يشمل\s*|يتضمن\s*)?(\d+|"
        + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
        + r")\s*(?:لقاءات|جلسات|لقاء|جلسة)"
    )
    if m:
        put("session_count", (int(m[1]) if m[1].isdigit() else _NUMBER_WORDS[m[1]]) or None, m)
    m = s.search(r"مدة كل (?:لقاء|جلسة)\s*(ساعتان|ساعة واحدة|ساعة|\d+(?:\.\d+)?\s*ساعات?)")
    if m:
        amount = (
            2.0
            if m[1] == "ساعتان"
            else (1.0 if m[1] in {"ساعة", "ساعة واحدة"} else float(re.findall(r"\d+(?:\.\d+)?", m[1])[0]))
        )
        if 0 < amount <= 24:
            put("hours_per_session", amount, m)
