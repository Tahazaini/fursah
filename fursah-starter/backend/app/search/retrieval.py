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
"""
from __future__ import annotations

from ..models import Candidate


def search(text: str, candidates: list[Candidate], top_k: int = 10) -> list[Candidate]:
    raise NotImplementedError("search")
