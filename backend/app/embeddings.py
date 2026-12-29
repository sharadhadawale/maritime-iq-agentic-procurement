"""Turns text into vectors with a small model that runs on this computer.

No text leaves the machine. python -m app.embeddings downloads the model once;
afterwards it loads without the internet.
"""

import sys
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding
from tokenizers import Tokenizer

from app.config import REPO_ROOT

MODEL = "BAAI/bge-small-en-v1.5"  # 384 dimensions, MIT licence
WINDOW = 500  # The model reads at most 512 tokens, including its own markers.


class EmbeddingUnavailable(Exception):
    """The model files are missing. Keyword search still works."""


class Embedder:
    def __init__(self, models_dir: Path, download: bool = False):
        try:
            self._model = TextEmbedding(
                MODEL, cache_dir=str(models_dir), threads=2, local_files_only=not download
            )
        except Exception as exc:
            raise EmbeddingUnavailable(MODEL) from exc
        # A copy without the model's length limit, so that long texts are counted fully.
        self._tokenizer = Tokenizer.from_str(self._model.model.tokenizer.to_str())
        self._tokenizer.no_truncation()
        self._tokenizer.no_padding()
        self._lock = threading.Lock()

    def tokens(self, text: str) -> int:
        return len(self._tokenizer.encode(text, add_special_tokens=False).ids)

    def _windows(self, text: str) -> list[str]:
        """Pieces the model can read whole. Without this, the rest would be ignored silently."""
        offsets = self._tokenizer.encode(text, add_special_tokens=False).offsets
        starts = range(0, max(len(offsets), 1), WINDOW)
        if len(starts) == 1:
            return [text]
        return [text[offsets[i][0] : offsets[min(i + WINDOW, len(offsets)) - 1][1]] for i in starts]

    def passages(self, texts: list[str]) -> list[list[float]]:
        windows = [self._windows(t) for t in texts]
        with self._lock:
            vectors = iter(list(self._model.embed([w for group in windows for w in group])))
        result = []
        for group in windows:
            mean = np.mean([next(vectors) for _ in group], axis=0)
            result.append((mean / np.linalg.norm(mean)).tolist())
        return result

    def query(self, text: str) -> list[float]:
        with self._lock:
            return next(iter(self._model.query_embed(text[:2000]))).tolist()


_loading = threading.Lock()


@lru_cache(maxsize=1)
def _load(models_dir: Path) -> Embedder:
    return Embedder(models_dir)


def get_embedder(models_dir: Path) -> Embedder:
    """One model per process. Blocks while it loads, so call it from a thread."""
    with _loading:
        return _load(models_dir)


if __name__ == "__main__":
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO_ROOT / ".models"
    print(f"{MODEL}: {len(Embedder(folder, download=True).query('ready'))} dimensions in {folder}")
