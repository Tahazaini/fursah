"""Arabic wording for who can apply: mandatory and preferred requirements, skills and the major."""

from __future__ import annotations

import re

from .announcement_reading import Reading, reading_text


def _covering(content: str, quotes: list[str]) -> str:
    """The stretch of the source from the first of these excerpts to the end of the last."""
    return content[min(content.index(q) for q in quotes) : max(content.index(q) + len(q) for q in quotes)]


def requirements(x: Reading) -> None:
    """Sort each sentence into mandatory or preferred requirements, and read skills and major from the mandatory ones."""
    s = x.s
    mandatory, preferred, skills = [], [], []
    for sentence in re.finditer(r"[^.]+?(?:\.|(?=\s+و(?:يفضل|يشترط|يجب|يتعين|معرفة|تعد)\b)|$)", s.text):
        original = s.quote(sentence).strip()
        n = reading_text(original)
        if re.search(r"ميزة اضافية|يفضل|الاولوية|اولوية", n):
            preferred.append(original)
        elif re.search(
            r"يشترط|مطلوب(?:ة)?|يجب (?:ان|اتقان|اجادة)|لا يقبل الا|يتعين|شرط الزامي|لطلاب السنة الجامعية الاخيرة فقط",
            n,
        ) and not re.search(
            r"ليست شرط|ليس شرط|لا يشترط|غير مطلوب|لا يتطلب|لا توجد (?:شروط|متطلبات|مستندات|وثائق)|لا مهارات مطلوبة",
            n,
        ):
            mandatory.append(original)
            skill = re.search(r"معرفة (.+?) مطلوبة", n)
            if skill:
                skills.append(skill[1])
            _final_year_and_major(x, n)
    _store(x, mandatory, preferred, skills)


def _final_year_and_major(x: Reading, sentence: str) -> None:
    """What one mandatory sentence says about the final university year and a related major."""
    a, s, put = x.a, x.s, x.put
    if "السنة الاخيرة" in sentence or "السنة الجامعية الاخيرة" in sentence:
        a.warnings.append("شرط السنة الدراسية الاخيرة يحتاج تحققا؛ السنة غير مجموعة في الملف الشخصي")
    major = re.search(r"تخصص ذي صلة بـ?(.+?)(?:\.|$)", sentence)
    if major:
        m = s.search(r"تخصص ذي صلة بـ?(.+?)(?=[.]|$)")
        put("required_major", s.quote(m, 1), m)


def _store(x: Reading, mandatory: list, preferred: list, skills: list) -> None:
    """Record the sorted sentences and skills, each with the stretch of the source that covers it."""
    a, content = x.a, x.content
    if mandatory:
        a.fields["mandatory_requirements"] = mandatory
        a.evidence["mandatory_requirements"] = _covering(content, mandatory)
    if preferred:
        a.fields["preferred_requirements"] = preferred
        a.evidence["preferred_requirements"] = _covering(content, preferred)
    if skills:
        a.fields["required_skills"] = list(dict.fromkeys(skills))
        a.evidence["required_skills"] = a.evidence["mandatory_requirements"]


def stated_absences(x: Reading) -> None:
    """Explicit statements that no skills or requirements apply."""
    a, s, put = x.a, x.s, x.put
    m = s.search(
        r"(?:لا (?:تتطلب|يتطلب|تشترط|يشترط)[^.]*?مهارات|(?:لا توجد|دون|بدون) (?:مهارات|متطلبات مهارية)[^.]*|لا مهارات مطلوبة|لا توجد شروط الزامية او مهارات مطلوبة)"
    )
    if m and a.fields["required_skills"] is None:
        put("required_skills", [], m)
    m = s.search(r"(?:لا توجد شروط|لا توجد متطلبات|لا يشترط اي مؤهل)")
    if m and a.fields["mandatory_requirements"] is None:
        put("mandatory_requirements", [], m)
