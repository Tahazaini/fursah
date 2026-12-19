"""What the graders see of one case, what they scored, and the single outcome that follows."""

from __future__ import annotations

import math
from dataclasses import dataclass

from evals.case_reply import summarize

OUTCOME_ORDER = ["PASS", "FAIL", "NOT EVALUATED", "PROTOCOL ERROR", "TIMEOUT", "ERROR", "GRADER ERROR"]


class CaseSpans(dict):
    """{span name: attributes}, last span wins; .all(name) and .all_spans() keep every span."""

    def __init__(self, spans: list[tuple[str, dict]]):
        super().__init__()
        self._spans = spans
        for name, attributes in spans:
            self[name] = attributes

    def all(self, name: str) -> list[dict]:
        return [attributes for span_name, attributes in self._spans if span_name == name]

    def all_spans(self) -> list[dict]:
        return [attributes for _, attributes in self._spans]


def _is_a_score(score) -> bool:
    return not isinstance(score, bool) and isinstance(score, (int, float)) and math.isfinite(score) and 0 <= score <= 1


def run_graders(graders, case, response, spans) -> tuple[list, list[str]]:
    """Valid grades, and errors for graders that raised or returned an invalid score.
    None stays valid: that metric does not apply to this case."""
    grades, errors = [], []
    for grader in graders:
        name = getattr(grader, "__name__", repr(grader))
        try:
            grade = grader(case, response, spans)
        except Exception as exc:
            errors.append(f"{name} raised {type(exc).__name__}: {summarize(exc, 120)}")
            continue
        if grade is None:
            continue
        metric, score = getattr(grade, "metric", None), getattr(grade, "score", None)
        if not isinstance(metric, str) or not metric:
            errors.append(f"{name} returned a grade without a metric name")
        elif not _is_a_score(score):
            errors.append(f"{name} returned score {score!r} for {metric}: it must be a number from 0 to 1")
        else:
            grades.append(grade)
    return grades, errors


@dataclass
class Verdict:
    """How one run of one case went."""

    grades: list
    grader_errors: list[str]
    crash: str | None
    protocol: str | None
    timed_out: str | None

    @property
    def failed(self) -> list:
        return [g for g in self.grades if g.score < 1]

    @property
    def outcome(self) -> str:
        """The first of these that applies: a grader problem, a crash, a timeout, a protocol error, nothing graded, a failed grade."""
        if self.grader_errors:
            return "GRADER ERROR"
        if self.crash:
            return "ERROR"
        if self.timed_out:
            return "TIMEOUT"
        if self.protocol:
            return "PROTOCOL ERROR"
        if not self.grades:
            return "NOT EVALUATED"
        return "FAIL" if self.failed else "PASS"
