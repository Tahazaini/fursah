from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from app.grouping import resolve_groups
from app.infrastructure.config import Settings
from app.infrastructure.errors import FursahError
from app.data import OpportunityRepository
from prepare.build import prepare

SHIPPED_DATA = Path(__file__).resolve().parents[2] / "data"
CLASSROOM_NOW = datetime.fromisoformat("2026-10-18T12:00:00+03:00")


def _prepared(tmp_path, rows):
    raw = tmp_path / "raw/raw_opportunities.csv"
    raw.parent.mkdir(parents=True)
    raw.write_text(
        "source_id,source_type,source_name,published_at,content\n" + "\n".join(rows) + "\n", encoding="utf-8"
    )
    prepare(Settings(data_dir=tmp_path))
    return OpportunityRepository(tmp_path)


def test_groups_are_built_again_only_when_the_visible_announcements_change():
    repo = OpportunityRepository(SHIPPED_DATA)
    base = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    calls = 0

    def counting(records, instant):
        nonlocal calls
        calls += 1
        return resolve_groups(records, instant)

    with patch("app.data.resolve_groups", side_effect=counting):
        snaps = [repo.snapshot(base + timedelta(seconds=i)) for i in range(10)]

    assert calls == 1
    assert all(s is snaps[0] for s in snaps[1:])


def test_an_announcement_published_after_the_instant_stays_invisible(tmp_path):
    repo = _prepared(
        tmp_path,
        [
            'SRC-1,portal,جهة أ,2026-10-10T10:00:00+03:00,"ورشة «أولى» عن بعد"',
            'SRC-2,portal,جهة ب,2026-10-15T10:00:00+03:00,"ورشة «ثانية» عن بعد"',
            'SRC-3,portal,جهة ج,2026-10-15T10:00:00+03:00,"ورشة «ثالثة» عن بعد"',
        ],
    )
    t_zero = datetime.fromisoformat("2026-10-01T00:00:00+03:00")
    t_one = datetime.fromisoformat("2026-10-12T00:00:00+03:00")
    t_all = datetime.fromisoformat("2026-10-15T10:00:00+03:00")

    assert len(repo.snapshot(t_zero).groups) == 0
    assert len(repo.snapshot(t_one).groups) == 1
    assert len(repo.snapshot(t_all).groups) == 3
    assert len(repo.snapshot(t_one).groups) == 1


def test_a_snapshot_that_is_not_ready_recovers_once_it_is_prepared_again(tmp_path):
    repo = _prepared(tmp_path, ['SRC-1,portal,جهة,2026-10-10T10:00:00+03:00,"ورشة «اختبار» عن بعد"'])
    prepared = tmp_path / "prepared/opportunities.json"
    good_bytes = prepared.read_bytes()
    prepared.write_text("{broken", encoding="utf-8")

    assert not repo.is_ready()
    with pytest.raises(FursahError):
        repo.snapshot(CLASSROOM_NOW)

    prepared.write_bytes(good_bytes)
    assert repo.is_ready()
    assert len(repo.snapshot(CLASSROOM_NOW).groups) == 1


def test_naive_instant_rejected():
    repo = OpportunityRepository(SHIPPED_DATA)
    with pytest.raises(FursahError):
        repo.snapshot(datetime(2026, 10, 18, 12, 0, 0))
