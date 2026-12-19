"""A stand-in for the model, for running the eval without a key or a network.

It reads a request with a few Arabic rules and answers in the shape the real
model is asked for (the request-reading JSON schema). It is NOT the product:
it exists so the pipeline after the model (rules, ranking, choice,
validation, tracing, graders) can be measured offline and in CI. Scores from
it say nothing about how well the real model reads requests; run
`python -m evals.run_eval` with your key for that.

It plugs in below ModelClient (as the HTTP reply), so the client's own code
still runs: the LLM span, the schema check and the token counts.
"""
from __future__ import annotations

import calendar
import json
import re
from datetime import date

from app.data.arabic import MONTHS, normalize
from app.understanding.request_reading import catalog_cities

TYPE_WORDS = [
    ("internship", r"تدريب (?:عملي|ميداني|مهني)|فرص[هة] تدريب|تدريب"),
    ("workshop", r"ورش[هة]|ورش|جلس[هة] تدريبي[هة]"),
    ("course", r"دور[هة]|دورات|برنامج تعليمي"),
    ("volunteering", r"تطوع|تطوعي"),
    ("event", r"فعالي[هة]|فعاليات|امسي[هة]|لقاء مفتوح"),
    ("competition", r"مسابق[هة]|منافس[هة]|تحدي"),
]
LEAD = r"^(?:ابحث|أبحث|اريد|أريد|ابغى|أبغى|احتاج|أحتاج)\s+عن\s+"
STOP_AFTER = (r"\s+(?:في|ب)\s*(?:{cities})|\s+حضوري|\s+عن بعد|\s+اونلاين|\s+برسوم|\s+بسعر|\s+مجاني|\s+مجانا"
              r"|\s+قبل\s|\s+خلال\s|\s+بعد\s|\s+من تاريخ|\s+لا تتجاوز|\s+ليس|\s+بدون|\s+غير\s")


def read(query: str, today: date) -> dict:
    text = " ".join(query.split())
    plain = normalize(text)
    cities = list(catalog_cities())
    found_cities = [c for c in cities if normalize(c) in plain]
    if "مكه" in plain.split() and "مكة المكرمة" not in found_cities:
        found_cities.append("مكة المكرمة")

    excluded = []
    for kind, pattern in TYPE_WORDS:
        if re.search(r"(?:ليس|ليست|بدون|غير|لا اريد)\s+(?:" + pattern + ")", plain):
            excluded.append(kind)
    types = []
    head = re.sub(LEAD, "", plain)
    for kind, pattern in TYPE_WORDS:
        if kind not in excluded and re.match(r"^(?:" + pattern + r")\b", head):
            types.append(kind)
            break

    modes = []
    if "حضوري" in plain:
        modes.append("in_person")
    if "عن بعد" in plain or "اونلاين" in plain:
        modes.append("online")

    budget = None
    money = re.search(r"(?:لا تتجاوز|لا تزيد عن|اقل من|حتى|بحد اقصى)\s+([0-9]+)\s*ريال", plain)
    if money:
        budget = float(money.group(1))
    elif re.search(r"\bمجاني|\bمجانا", plain):
        budget = 0.0

    date_from, date_to = _dates(plain, today)

    topic = re.sub(LEAD, "", text)
    topic = re.sub(r"^(?:نشاط|فرص[هة](?: تدريب)?|" + "|".join(p for _, p in TYPE_WORDS) + r")\s+(?:في|عن)\s+", "",
                   topic)
    city_pattern = "|".join(re.escape(c) for c in sorted(cities + ["مكة"], key=len, reverse=True))
    topic = re.split(STOP_AFTER.format(cities=city_pattern), topic)[0].strip(" .،")

    return {
        "topic": topic,
        "opportunity_types": types or None,
        "excluded_types": excluded or None,
        "cities": found_cities or None,
        "delivery_modes": modes or None,
        "max_budget_sar": budget,
        "max_duration_days": None,
        "available_from": date_from,
        "available_to": date_to,
    }


def _month(word: str) -> int | None:
    for name, number in MONTHS.items():
        if normalize(name) == word:
            return number
    return None


def _dates(plain: str, today: date) -> tuple[str | None, str | None]:
    month_words = "|".join(sorted({normalize(m) for m in MONTHS}, key=len, reverse=True))
    during = re.search(rf"خلال (?:شهر )?({month_words}) ([0-9]{{4}})", plain)
    if during:
        month, year = _month(during.group(1)), int(during.group(2))
        last = calendar.monthrange(year, month)[1]
        return date(year, month, 1).isoformat(), date(year, month, last).isoformat()
    before = re.search(rf"قبل (منتصف |نهايه )?({month_words}) ([0-9]{{4}})", plain)
    if before:
        month, year = _month(before.group(2)), int(before.group(3))
        day = 15 if before.group(1) and "منتصف" in before.group(1) else (
            calendar.monthrange(year, month)[1] if before.group(1) else 1)
        return today.isoformat(), date(year, month, day).isoformat()
    return None, None


def chat_reply(messages: list[dict], today: date) -> dict:
    """An OpenAI-style chat completion whose content is read()'s answer."""
    query = next(m["content"] for m in messages if m["role"] == "user")
    answer = read(query, today)
    content = json.dumps(answer, ensure_ascii=False)
    return {
        "choices": [{"message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": sum(len(m["content"]) for m in messages) // 4,
                  "completion_tokens": len(content) // 4,
                  "total_tokens": (sum(len(m["content"]) for m in messages) + len(content)) // 4},
    }
