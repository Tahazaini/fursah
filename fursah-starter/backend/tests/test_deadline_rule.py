import importlib
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")

DATA = Path(__file__).resolve().parents[2] / "data"
NOW = "2026-10-18T12:00:00+03:00"
NEXT_DAY = "2026-10-19T12:00:00+03:00"


@pytest.fixture(scope="module")
def helpers():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(DATA))
        return importlib.import_module("preparation_helpers")


def _frame(*dates):
    contents = [f"ورشة. آخر يوم للتقديم {d}." if d else "ورشة بدون موعد." for d in dates]
    return pd.DataFrame({"cleaned_content": contents})


def _states(helpers, now, *dates):
    return list(helpers.review_deadlines(_frame(*dates), now)["deadline_state"])


def test_date_only_deadline_states_on_18_october(helpers):
    states = _states(helpers, NOW, "17 أكتوبر 2026", "18 أكتوبر 2026", "19 أكتوبر 2026", None)
    assert states == ["passed", "uncertain", "not_passed", "uncertain"]


def test_clock_move_to_19_october_closes_18_october_deadline(helpers):
    assert _states(helpers, NOW, "18 أكتوبر 2026") == ["uncertain"]
    assert _states(helpers, NEXT_DAY, "18 أكتوبر 2026") == ["passed"]


def test_late_utc_evaluation_uses_riyadh_date(helpers):
    assert _states(helpers, "2026-10-18T22:00:00+00:00", "18 أكتوبر 2026") == ["passed"]
    assert _states(helpers, "2026-10-18T20:00:00+00:00", "18 أكتوبر 2026") == ["uncertain"]


def test_shipped_corpus_counts_on_18_october(helpers):
    raw = pd.read_csv(DATA / "raw/raw_opportunities.csv", encoding="utf-8-sig", dtype="string")
    assert len(raw) == 1000
    result = helpers.prepare_announcements(raw, NOW)
    dates = result["deadline_date"]
    on_17 = result["deadline_state"][dates == pd.Timestamp("2026-10-17")]
    on_18 = result["deadline_state"][dates == pd.Timestamp("2026-10-18")]
    on_19 = result["deadline_state"][dates == pd.Timestamp("2026-10-19")]
    assert len(on_17) == 19 and set(on_17) == {"passed"}
    assert len(on_19) == 29 and set(on_19) == {"not_passed"}
    assert len(on_18) > 0 and set(on_18) == {"uncertain"}
