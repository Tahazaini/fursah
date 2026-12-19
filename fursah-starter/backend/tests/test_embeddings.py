import asyncio
from dataclasses import asdict
import json

import numpy as np
import pytest

from app import embeddings
from app.infrastructure.config import Settings
from app.infrastructure.errors import FursahError
from prepare.build import embedding_text, encode, prepare_embeddings, save_vectors
from conftest import REAL_LLM, extract_text

MODEL = "baai/bge-m3"


@pytest.fixture(autouse=True)
def the_real_vectors_file(monkeypatch):
    monkeypatch.setattr("app.embeddings.load_vectors", REAL_LLM["load_vectors"])


def _settings(tmp_path, **overrides):
    return Settings(_env_file=None, data_dir=tmp_path, model_api_key="k", **overrides)


def _write(tmp_path, ids, vectors):
    path = embeddings.vectors_path(_settings(tmp_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    save_vectors(path, MODEL, ids, vectors)


def test_the_file_holds_float16_unit_vectors_and_the_model(tmp_path):
    _write(tmp_path, ["A", "B"], [[3.0, 4.0], [0.0, 2.0]])
    with np.load(embeddings.vectors_path(_settings(tmp_path))) as data:
        assert data["vectors"].dtype == np.float16
        assert data["vectors"].tolist() == [[0.60009765625, 0.7998046875], [0.0, 1.0]]
        assert data["ids"].tolist() == ["A", "B"] and str(data["model"]) == MODEL


def test_a_file_that_cannot_be_used_is_a_data_error(tmp_path):
    settings = _settings(tmp_path)
    path = embeddings.vectors_path(settings)
    with pytest.raises(FursahError):
        embeddings.load_vectors(path, MODEL)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not an npz file")
    with pytest.raises(FursahError):
        embeddings.load_vectors(path, MODEL)
    path.write_bytes(b"PK\x03\x04truncated")
    with pytest.raises(FursahError):
        embeddings.load_vectors(path, MODEL)
    _write(tmp_path, ["A"], [[1.0, 0.0]])
    with pytest.raises(FursahError):
        embeddings.load_vectors(path, "another/model")


def test_prepare_embeddings_embeds_every_announcement_and_writes_the_file(tmp_path, monkeypatch):
    anns = [extract_text(f"Title: Workshop {i}\nFormat: Online. Free. Status: Open.", f"W-{i}") for i in range(20)]
    (tmp_path / "prepared").mkdir()
    records = {"version": 1, "records": [asdict(a) for a in anns]}
    (tmp_path / "prepared/opportunities.json").write_text(json.dumps(records, default=encode), encoding="utf-8")
    sent, sizes = [], []

    async def embed(settings, texts, timeout=None):
        sent.extend(texts)
        sizes.append(len(texts))
        return [[float(i + 1), 1.0] for i in range(len(texts))]

    monkeypatch.setattr("app.llm.embed", embed)
    settings = _settings(tmp_path)
    assert asyncio.run(prepare_embeddings(settings)) == 20
    assert sent == [embedding_text(a) for a in anns] and sizes == [16, 4]
    stored = embeddings.load_vectors(embeddings.vectors_path(settings), MODEL)
    assert list(stored) == [a.source_id for a in anns]


def test_prepare_embeddings_rejects_a_dimension_that_changes_between_batches(tmp_path, monkeypatch):
    anns = [extract_text(f"Title: Workshop {i}\nFormat: Online. Free. Status: Open.", f"W-{i}") for i in range(20)]
    (tmp_path / "prepared").mkdir()
    records = {"version": 1, "records": [asdict(a) for a in anns]}
    (tmp_path / "prepared/opportunities.json").write_text(json.dumps(records, default=encode), encoding="utf-8")
    dims = iter([2, 3])

    async def embed(settings, texts, timeout=None):
        return [[1.0] * next(dims) for _ in texts[:1]] * len(texts)

    monkeypatch.setattr("app.llm.embed", embed)
    with pytest.raises(FursahError):
        asyncio.run(prepare_embeddings(_settings(tmp_path)))
