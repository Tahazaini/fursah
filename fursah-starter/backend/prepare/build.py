"""Writes data/prepared/opportunities.json from the raw announcements, and the vectors file beside it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import date, datetime
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import numpy as np

from app import llm
from app.data import Announcement, decode
from app.embeddings import vectors_path
from app.infrastructure.config import Settings
from app.infrastructure.errors import ErrorCode, FursahError
from app.text import clip

from .extraction import announcement_with, extract_announcement
from .raw_csv import load_raw_with_fingerprint


MAX_EMBEDDING_CHARS = 2000
EMBED_BATCH_SIZE = 16


def encode(value):
    if isinstance(value, datetime):
        return {"datetime": value.isoformat()}
    if isinstance(value, date):
        return {"date": value.isoformat()}
    if isinstance(value, set):
        return sorted(value)
    raise TypeError(type(value).__name__)


def embedding_text(ann: Announcement) -> str:
    """The text embedded for one announcement: its extracted metadata, then its content."""
    names = ("title", "organizer", "opportunity_type", "delivery_mode", "city")
    parts = [clip(str(ann.fields[name]), 200) for name in names if ann.fields.get(name)]
    return clip("\n".join([*parts, clip(ann.content, MAX_EMBEDDING_CHARS)]), MAX_EMBEDDING_CHARS)


def save_vectors(path: Path, model: str, source_ids: Sequence[str], vectors: Sequence[Sequence[float]]) -> None:
    """Write unit vectors as float16 beside the model that made them."""
    matrix = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if not np.all(norms > 0):
        raise FursahError(ErrorCode.INVALID_MODEL_OUTPUT)
    temp = path.with_suffix(".tmp.npz")
    np.savez_compressed(temp, ids=np.array(source_ids), vectors=(matrix / norms).astype(np.float16), model=model)
    os.replace(temp, path)


def prepare(settings: Settings, extracted: Mapping[str, Mapping[str, Any]] | None = None) -> int:
    """Read every raw announcement into a record and write them with the raw file's fingerprint.

    `extracted` maps source IDs to an extraction made earlier (fields, evidence, warnings) that is used as it is.
    """
    extracted = extracted or {}
    raw_sha256, rows = load_raw_with_fingerprint(settings.data_dir)
    records = []
    for row in rows:
        stored = extracted.get(row["source_id"])
        announcement = announcement_with(row, dict(stored)) if stored else extract_announcement(row)
        if any(excerpt not in announcement.content for excerpt in announcement.evidence.values()):
            raise ValueError(f"Unverifiable excerpt in {announcement.source_id}")
        records.append(asdict(announcement))
    payload = {
        "version": 1,
        "raw_sha256": raw_sha256,
        "count": len(records),
        "records": records,
    }
    dest = settings.data_dir / "prepared/opportunities.json"
    dest.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=dest.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(
            json.dumps(payload, default=encode, ensure_ascii=False, sort_keys=True),
            encoding="utf-8",
        )
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)
    return len(records)


async def prepare_embeddings(settings: Settings) -> int:
    """Embed every prepared announcement and write the vectors file. The whole file is rebuilt."""
    payload = json.loads(
        (settings.data_dir / "prepared/opportunities.json").read_text(encoding="utf-8"), object_hook=decode
    )
    announcements = [Announcement(**record) for record in payload["records"]]
    texts = [embedding_text(a) for a in announcements]
    vectors = [
        vector
        for start in range(0, len(texts), EMBED_BATCH_SIZE)
        for vector in await llm.embed(settings, texts[start : start + EMBED_BATCH_SIZE])
    ]
    if len({len(vector) for vector in vectors}) > 1:
        raise FursahError(ErrorCode.INVALID_MODEL_OUTPUT)
    save_vectors(vectors_path(settings), settings.embedding_model, [a.source_id for a in announcements], vectors)
    return len(announcements)
