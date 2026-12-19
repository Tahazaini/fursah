from datetime import datetime
import json
from pathlib import Path
from unittest.mock import patch

from conftest import raw_reading
from fastapi.testclient import TestClient
import pytest

from app.text import BASE_CITY_ALIASES
from app.reading import RequestReading
from app.infrastructure.config import Settings
from app.data import catalog_cities
from app import main
from app.infrastructure.errors import FursahError
from app.main import app
from prepare.build import prepare
from app.data import OpportunityRepository
from app.embeddings import load_vectors, vectors_path
from app.data import decode

NOW = datetime.fromisoformat("2026-10-18T12:00:00+03:00")
SHIPPED_DATA = Path(__file__).resolve().parents[2] / "data"
SHIPPED_RAW = SHIPPED_DATA / "raw/raw_opportunities.csv"
SHIPPED_PREPARED = SHIPPED_DATA / "prepared/opportunities.json"


def _write_raw(directory: Path, content: bytes) -> Path:
    raw = directory / "raw/raw_opportunities.csv"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(content)
    return raw


def test_committed_snapshot_is_ready_and_has_no_crlf():
    repo = OpportunityRepository(SHIPPED_DATA)
    assert repo.is_ready()
    payload = json.loads(SHIPPED_PREPARED.read_text(encoding="utf-8"))
    assert all("\r" not in r["content"] for r in payload["records"])
    assert all("\r" not in quote for r in payload["records"] for quote in r["evidence"].values())


def test_lf_and_crlf_prepare_and_cross_load_identically(tmp_path):
    lf_bytes = SHIPPED_RAW.read_bytes().replace(b"\r\n", b"\n")
    crlf_bytes = lf_bytes.replace(b"\n", b"\r\n")

    lf_dir = tmp_path / "lf"
    crlf_dir = tmp_path / "crlf"
    _write_raw(lf_dir, lf_bytes)
    _write_raw(crlf_dir, crlf_bytes)

    assert prepare(Settings(data_dir=lf_dir)) == 1000
    assert prepare(Settings(data_dir=crlf_dir)) == 1000

    lf_json = (lf_dir / "prepared/opportunities.json").read_bytes()
    crlf_json = (crlf_dir / "prepared/opportunities.json").read_bytes()
    assert lf_json == crlf_json
    assert lf_json == SHIPPED_PREPARED.read_bytes()

    cross_dir = tmp_path / "cross"
    _write_raw(cross_dir, crlf_bytes)
    (cross_dir / "prepared").mkdir(parents=True, exist_ok=True)
    (cross_dir / "prepared/opportunities.json").write_bytes(lf_json)
    assert OpportunityRepository(cross_dir).is_ready()


def test_a_raw_file_that_changed_after_preparing_is_not_ready(tmp_path):
    lf_bytes = SHIPPED_RAW.read_bytes().replace(b"\r\n", b"\n")
    raw = _write_raw(tmp_path, lf_bytes)
    prepare(Settings(data_dir=tmp_path))
    assert OpportunityRepository(tmp_path).is_ready()

    raw.write_bytes(lf_bytes + b"\n")
    repo = OpportunityRepository(tmp_path)
    assert not repo.is_ready()
    with pytest.raises(FursahError):
        repo.snapshot(__import__("datetime").datetime.fromisoformat("2026-10-18T12:00:00+03:00"))


@pytest.mark.parametrize("field", ["content", "evidence"])
def test_corrupted_record_fields_fail_closed(tmp_path, field):
    sample_csv = (
        "source_id,source_type,source_name,published_at,content\n"
        'SRC-1,portal,جهة,2026-10-10T10:00:00+03:00,"ورشة «اختبار»\nسطر ثاني"\n'
    ).encode("utf-8")
    _write_raw(tmp_path, sample_csv)
    assert prepare(Settings(data_dir=tmp_path)) == 1
    prep = tmp_path / "prepared/opportunities.json"
    data = json.loads(prep.read_text(encoding="utf-8"))
    data["records"][0][field] = None
    prep.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    repo = OpportunityRepository(tmp_path)
    assert not repo.is_ready()
    with pytest.raises(FursahError):
        repo.snapshot(__import__("datetime").datetime.fromisoformat("2026-10-18T12:00:00+03:00"))


def test_prepare_uses_an_extraction_stored_earlier_as_it_is(tmp_path):
    sample_csv = (
        "source_id,source_type,source_name,published_at,content\n"
        'SRC-1,portal,page,2026-10-10T10:00:00+03:00,"A course called Introduction"\n'
    ).encode("utf-8")
    _write_raw(tmp_path, sample_csv)
    stored = {"fields": {"title": "Introduction", "opportunity_type": "course"}, "evidence": {"title": "Introduction"}}
    assert prepare(Settings(data_dir=tmp_path), extracted={"SRC-1": stored}) == 1
    (record,) = json.loads((tmp_path / "prepared/opportunities.json").read_text(encoding="utf-8"))["records"]
    assert record["fields"] == stored["fields"] and record["evidence"] == stored["evidence"]

    stored["evidence"] = {"title": "Not in the page"}
    with pytest.raises(ValueError, match="Unverifiable excerpt in SRC-1"):
        prepare(Settings(data_dir=tmp_path), extracted={"SRC-1": stored})


def test_prepare_single_read(tmp_path):
    sample_csv = (
        "source_id,source_type,source_name,published_at,content\n"
        'SRC-1,portal,جهة,2026-10-10T10:00:00+03:00,"ورشة «اختبار»\r\nسطر ثاني"\n'
    ).encode("utf-8")
    raw = _write_raw(tmp_path, sample_csv)
    reads = 0
    original_read_bytes = Path.read_bytes

    def counting_read_bytes(self):
        nonlocal reads
        if self == raw:
            reads += 1
        return original_read_bytes(self)

    with patch.object(Path, "read_bytes", counting_read_bytes):
        assert prepare(Settings(data_dir=tmp_path)) == 1
    assert reads == 1


def test_prepared_catalog_has_beginner_friendly_and_the_shipped_vectors_cover_it():
    payload = json.loads(SHIPPED_PREPARED.read_text(encoding="utf-8"), object_hook=decode)
    records = payload["records"]
    assert len(records) == 1000
    assert all(isinstance(r["fields"].get("beginner_friendly"), bool) for r in records)
    assert sum(1 for r in records if r["fields"]["beginner_friendly"]) == 111

    settings = Settings(_env_file=None)
    vectors = load_vectors(vectors_path(settings), settings.embedding_model)
    assert set(vectors) == {r["source_id"] for r in records}


def test_catalog_loads_from_its_directory_and_a_missing_catalog_falls_back(tmp_path):
    alt_a, alt_b = tmp_path / "alt_a", tmp_path / "alt_b"
    alt_a.mkdir()
    alt_b.mkdir()
    (alt_a / "profile-options.json").write_text(
        json.dumps({"CITIES": ["مدينة اختبار"]}, ensure_ascii=False), encoding="utf-8"
    )
    cities_a = tuple(catalog_cities(alt_a)) or BASE_CITY_ALIASES
    assert cities_a == ("مدينة اختبار",)

    cities_b = tuple(catalog_cities(alt_b)) or BASE_CITY_ALIASES
    assert cities_b == BASE_CITY_ALIASES
    reading = raw_reading(cities=["مدينة اختبار"])
    assert RequestReading.model_validate(reading, context={"cities": cities_a}).cities[0].name == "مدينة اختبار"
    with pytest.raises(ValueError, match="Unknown catalog city"):
        RequestReading.model_validate(reading, context={"cities": cities_b})

    for bad_payload in ("{corrupt json", '{"CITIES": [{}]}', '{"CITIES": "x"}'):
        (alt_b / "profile-options.json").write_text(bad_payload, encoding="utf-8")
        with pytest.raises(FursahError):
            catalog_cities(alt_b)


def test_corrupt_catalog_surfaces_data_error_and_unready(tmp_path, monkeypatch):
    bad_dir = tmp_path / "bad_data"
    bad_dir.mkdir()
    (bad_dir / "profile-options.json").write_text("{not-json", encoding="utf-8")
    deps = main
    monkeypatch.setattr(deps.settings, "data_dir", bad_dir)
    monkeypatch.setattr(deps.settings, "evaluation_time", NOW)
    with TestClient(app) as client:
        ready = client.get("/ready")
        assert ready.status_code == 503 and ready.json()["checks"]["storage"] is False
        disc = client.post("/api/v1/discover", json={"query": "ورشة في جدة", "profile": {}, "constraints": {}})
        assert disc.status_code == 503 and disc.json()["error_code"] == "FURSAH_DATA_ERROR"
