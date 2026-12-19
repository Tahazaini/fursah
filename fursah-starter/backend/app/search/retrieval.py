"""Block: rank candidates by how well they match the topic.

Spec
----
search(text, candidates, top_k) -> list[Candidate]

Input:  the topic text (Arabic, may mix in English such as "Power BI"), the
        candidates that passed the rules, and how many to return.
Output: at most `top_k` candidates, best first, each with `score` set
        (higher is better). Candidates with no real match are left out.

Rules:
- Match on the opportunity's own words (title, description quotes), not on
  the city or type: those are filters, already applied.
- Arabic needs normalizing before matching: أ/إ/آ -> ا, ة -> ه, ى -> ي,
  remove tashkeel and tatweel.
- Any method is fine: keywords (BM25), embeddings, or the model as a reranker.

Check: checks/test_retrieval.py: for sample topics, the expected opportunity
is in your top results.

Design
------
Keyword matching with IDF weights, no model and no network, so it is fast,
free and gives the same order every time.
1. Normalize (arabic.normalize), split into words, drop filler words (في، عن،
   أبحث، ورشة…), strip a leading «ال» and a trailing «ة/ه». A few English
   terms also match their Arabic spelling (بايثون = Python).
2. coverage = the IDF weight of the query words found in the title (full
   weight) or the description (half weight), divided by the weight of all
   query words. Rare words count more than common ones.
3. A candidate is a real match only when coverage >= MIN_COVERAGE: sharing
   one common word («تصميم») with a different topic is not a match.
   Words that no announcement in the whole store uses («للمبتدئين») are dropped
   from the query first (`known_words`, Day 4 fix): they can match nothing, so
   they must not count against every candidate. If fewer than half of the
   topic's words are known, the topic itself is unknown: no match.
4. score = 100 * coverage, plus a bonus when the whole topic appears as one
   phrase in the title. Ties keep a stable order (opportunity_id).
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import replace

from ..data.arabic import normalize
from ..models import Candidate

MIN_COVERAGE = 0.6
MIN_KNOWN_SHARE = 0.5  # at least half of the topic's words must appear somewhere in the store
DESCRIPTION_WEIGHT = 0.5
PHRASE_BONUS = 20.0

STOPWORDS = {normalize(w) for w in """
في من الى إلى على عن مع او أو و ثم كل اي أي هذا هذه ذلك التي الذي ب ل لل
ابحث أبحث أريد اريد ابغى أبغى ابي أبي احتاج أحتاج اود أود ابحث عن
نشاط انشطه فرصه فرص برنامج برامج ورشه ورش دوره دورات تدريب فعاليه فعاليات مسابقه تطوع
مجال موضوع حول بخصوص بعنوان
للمجتمع مجتمع للمهتمين مهتمين خطوه بخطوه الممارسه ممارسه الفكره التطبيق
the a an of for in on to and or with about
""".split()}

# Words a user may type in Arabic for a term the announcements write in English.
ALIASES = {
    "بايثون": "python", "بيثون": "python",
    "اكسل": "excel", "اكسيل": "excel",
    "باور": "power", "بي": "bi",
    "سيكوال": "sql",
}


def _stem(word: str) -> str:
    for prefix in ("وال", "بال", "كال", "فال", "لل", "ال"):
        if word.startswith(prefix) and len(word) - len(prefix) >= 3:
            word = word[len(prefix):]
            break
    if word.endswith("ه") and len(word) >= 4:
        word = word[:-1]
    return word


def words(text: str | None) -> list[str]:
    tokens = re.findall(r"[0-9a-z\u0621-\u064a]+", normalize(text))
    out = []
    for token in tokens:
        if token in STOPWORDS:
            continue
        token = ALIASES.get(token, token)
        stemmed = _stem(token)
        if stemmed and stemmed not in STOPWORDS:
            out.append(stemmed)
    return out


def _fields(candidate: Candidate) -> tuple[set[str], set[str], str]:
    opportunity = candidate.opportunity
    title = opportunity.value("title") or ""
    description = " ".join(
        str(v) for v in (opportunity.value("description"), opportunity.value("mandatory_requirements")) if v
    )
    return set(words(title)), set(words(description)), " ".join(words(title))


def vocabulary(opportunities) -> Counter:
    """How many opportunities of the whole store use each word (title or description)."""
    counts: Counter = Counter()
    for opportunity in opportunities:
        title, description, _ = _fields(Candidate(opportunity, None, None))  # type: ignore[arg-type]
        counts.update(title | description)
    return counts


def search(text: str, candidates: list[Candidate], top_k: int = 10, known_words: Counter | None = None) -> list[Candidate]:
    query = list(dict.fromkeys(words(text)))
    if known_words is not None and query:
        # A word no announcement in the whole store uses («للمبتدئين», «أساسيات») cannot tell candidates
        # apart, so it must not count against them. A word the store uses but this pool lacks still counts:
        # the filters removed those opportunities, and sharing the other words is not a match.
        known = [w for w in query if known_words.get(w, 0) > 0]
        if len(known) < MIN_KNOWN_SHARE * len(query):
            return []  # most of the topic is unknown to the data: «الطبخ الصحي» is not «النوم الصحي»
        query = known
    if not query or not candidates or top_k <= 0:
        return []

    fields = [_fields(c) for c in candidates]
    total = len(candidates)
    document_frequency = Counter(w for title, description, _ in fields for w in title | description)

    def idf(word: str) -> float:
        return math.log(1 + (total + 1) / (document_frequency.get(word, 0) + 1))

    weights = {w: idf(w) for w in query}
    full = sum(weights.values())
    phrase = " ".join(query)

    scored = []
    for candidate, (title, description, title_text) in zip(candidates, fields):
        found = sum(weights[w] if w in title else weights[w] * DESCRIPTION_WEIGHT if w in description else 0.0
                    for w in query)
        coverage = found / full if full else 0.0
        if coverage < MIN_COVERAGE:
            continue
        score = 100.0 * coverage
        if len(query) > 1 and phrase in title_text:
            score += PHRASE_BONUS
        scored.append((round(score, 3), candidate))

    scored.sort(key=lambda item: (-item[0], item[1].opportunity.opportunity_id))
    return [replace(candidate, score=score) for score, candidate in scored[:top_k]]
