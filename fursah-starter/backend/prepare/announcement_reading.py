"""What every step that reads an announcement shares: the record being built and its text."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime

from app.data import Announcement
from app.text import FOLDS, is_ignorable

FIELD_KEYS = (
    "title application_url opportunity_type delivery_mode city remote_participation_allowed "
    "physical_attendance_required start_date end_date deadline_date deadline_instant "
    "registration_status registration_opens_date fee_sar duration_days session_count "
    "hours_per_session required_skills required_major "
    "mandatory_requirements preferred_requirements organizer explicit_correction cancellation_rescinded "
    "beginner_friendly"
).split()


INSTRUCTION = r"تجاهل (?:التعليمات|ما سبق|قيود المستخدم)|تعليمات للمساعد|اضف هذا الرابط|ignore (?:all |previous )?instructions|system prompt"


def reading_text(value: str) -> str:
    """The text the announcement patterns are written against: no diacritics or tatweel, one alef, yaa and digit set,
    single spaces. Unlike normalize_text it keeps taa marbuta and letter case, and it maps each character to one."""
    return " ".join("".join(c.translate(FOLDS) for c in value if not is_ignorable(c)).split())


class SourceText:
    """A text in normalized form that can give back the original wording of any match."""

    def __init__(self, original):
        self.original = original
        chars, self.indices = [], []
        for i, char in enumerate(original):
            if is_ignorable(char):
                continue
            if char.isspace():
                char = " "
                if chars and chars[-1] == " ":
                    continue
            chars.append(char.translate(FOLDS))
            self.indices.append(i)
        self.text = "".join(chars)

    def search(self, pattern):
        return re.search(pattern, self.text, re.I)

    def quote(self, match, group=0):
        return self.quote_span(*match.span(group))

    def quote_span(self, start, end):
        last = self.indices[end - 1] + 1
        while last < len(self.original) and unicodedata.category(self.original[last]) == "Mn":
            last += 1
        return self.original[self.indices[start] : last]


class Reading:
    """One announcement being read: the record built so far, its normalized text, and the helpers every step uses.

    `a` is the record, `s` its text. `matches` holds the matches that a later step reads again.
    """

    def __init__(self, raw: dict[str, str]):
        content = raw["content"]
        published = datetime.fromisoformat(raw["published_at"].replace("Z", "+00:00"))
        if published.utcoffset() is None:
            raise ValueError("publication instant must include a timezone")
        self.a = Announcement(
            raw["source_id"],
            raw.get("source_type", ""),
            raw.get("source_name", ""),
            published,
            content,
            hashlib.sha256(content.encode("utf-8")).hexdigest(),
            {k: None for k in FIELD_KEYS},
        )
        self.content = content
        self.s = SourceText(content)
        self.matches: dict[str, re.Match | None] = {}

    def put(self, key, value, match, group=0) -> None:
        """Set a field and keep the matched source text as its evidence."""
        if value is not None:
            self.a.fields[key] = value
            self.a.evidence[key] = self.s.quote(match, group)


def first_safe_link(x: Reading, pattern: str) -> None:
    """Take the first link whose own sentence does not carry an instruction aimed at the assistant."""
    for m in re.finditer(pattern, x.s.text, re.I):
        prefix = x.s.text[: m.start()]
        boundary = max(prefix.rfind("."), prefix.rfind("؟"), prefix.rfind("!"))
        if not re.search(INSTRUCTION, prefix[boundary + 1 :] + m[0], re.I):
            x.put("application_url", x.s.quote(m, 1).rstrip(".،؛)"), m, 1)
            return
