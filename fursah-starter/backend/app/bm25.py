"""Arabic and English text tokenization with light stemming for matching titles and terms."""

from __future__ import annotations

import re

from .text import normalize_text

_TAA_MARBUTA_AS_HAA = str.maketrans("ة", "ه")
_WORD = re.compile(r"[^\W_]+")
_DEFINITE_PREFIXES = ("وال", "بال", "فال", "كال", "لل", "ال")
_STOP_WORDS = frozenset(
    {"في", "من", "علي", "عن", "الي", "او", "مع", "هذا", "هذه", "و"}
    | {"the", "and", "for", "in", "of", "to", "a", "an", "or", "on", "at", "with"}
)


def _stem_arabic(word: str) -> str:
    for prefix in _DEFINITE_PREFIXES:
        if word.startswith(prefix) and len(word) - len(prefix) >= 3:
            return word[len(prefix) :]
    return word


def _stem_english(word: str) -> str:
    if len(word) < 5:
        return word
    if word.endswith("ies") and len(word) >= 6:
        return word[:-3] + "y"
    if word.endswith("ing") and len(word) - 3 >= 4:
        return word[:-3]
    if word.endswith("ed") and len(word) - 2 >= 4:
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    """Normalize and lightly stem Arabic and English text into index terms."""
    tokens = []
    for word in _WORD.findall(normalize_text(text).translate(_TAA_MARBUTA_AS_HAA)):
        if word in _STOP_WORDS:
            continue
        if word.isascii():
            word = _stem_english(word)
        else:
            word = _stem_arabic(word)
        if len(word) > 1 or word.isdigit():
            tokens.append(word)
    return tokens
