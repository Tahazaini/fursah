"""Stored announcement vectors for prepare/ and evaluation scripts; unused at request time."""

from __future__ import annotations

from functools import cache
from pathlib import Path
import zipfile

import numpy as np

from .infrastructure.config import Settings
from .infrastructure.errors import ErrorCode, FursahError


def vectors_path(settings: Settings) -> Path:
    return settings.data_dir / "prepared" / "embeddings.npz"


@cache
def load_vectors(path: Path, model: str) -> dict[str, np.ndarray]:
    """The stored vector of each announcement, read once. A missing, unreadable or foreign file is an error."""
    try:
        with np.load(path, allow_pickle=False) as data:
            stored, ids, vectors = str(data["model"]), data["ids"].tolist(), data["vectors"].astype(np.float32)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        raise FursahError(ErrorCode.DATA, f"Embeddings file could not be read: {path}") from error
    if stored != model or vectors.ndim != 2 or not len(ids) == len(vectors) > 0:
        raise FursahError(ErrorCode.DATA, f"Embeddings file does not hold {model} vectors: {path}")
    return dict(zip(ids, vectors))
