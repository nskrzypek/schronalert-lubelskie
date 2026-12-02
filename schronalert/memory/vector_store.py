"""Lightweight vector store used for guideline retrieval and long-term memory.

`HashingEmbedder` produces deterministic, offline embeddings (hashed word
stems + bigrams, L2-normalised) so tests and CI need no network. The
`Embedder` protocol allows swapping in Vertex AI `text-embedding-005` in
production (`VertexAiEmbedder`), and `SqliteVectorStore` persists vectors so
memory survives restarts.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ..text_utils import normalize

_STOPWORDS = {
    "i", "w", "na", "z", "do", "sie", "jest", "nie", "to", "co", "jak", "o", "a", "the", "is", "an",
    "of", "in", "and", "or", "for", "what", "how", "czy", "dla", "po", "przy", "od", "lub", "jesli",
}


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", normalize(text))
    return [w[:6] for w in words if len(w) > 1 and w not in _STOPWORDS]


class Embedder(Protocol):
    dim: int

    def embed(self, text: str) -> list[float]: ...


class HashingEmbedder:
    """Deterministic feature-hashing embedder (no network, no model download)."""

    def __init__(self, dim: int = 512):
        self.dim = dim

    def _bucket(self, feature: str) -> tuple[int, float]:
        h = int.from_bytes(hashlib.blake2b(feature.encode(), digest_size=8).digest(), "big")
        return h % self.dim, (1.0 if (h >> 63) & 1 else -1.0)

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        toks = _tokens(text)
        feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:], strict=False)]
        for f in feats:
            idx, sign = self._bucket(f)
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class VertexAiEmbedder:  # pragma: no cover - requires Google Cloud
    """Vertex AI text embeddings (opt-in via EMBEDDINGS_BACKEND=vertex)."""

    def __init__(self, model: str = "text-embedding-005", dim: int = 768):
        from google import genai

        self._client = genai.Client(vertexai=True)
        self._model = model
        self.dim = dim

    def embed(self, text: str) -> list[float]:
        resp = self._client.models.embed_content(model=self._model, contents=text)
        return list(resp.embeddings[0].values)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


@dataclass
class Document:
    id: str
    text: str
    metadata: dict = field(default_factory=dict)


@dataclass
class ScoredDocument:
    document: Document
    score: float


class InMemoryVectorIndex:
    """Small in-memory index for static knowledge (guidelines)."""

    def __init__(self, embedder: Embedder | None = None):
        self._embedder = embedder or HashingEmbedder()
        self._docs: list[tuple[Document, list[float]]] = []

    def add(self, docs: Sequence[Document]) -> None:
        for d in docs:
            self._docs.append((d, self._embedder.embed(d.text + " " + d.metadata.get("title", ""))))

    def search(self, query: str, top_k: int = 3, min_score: float = 0.05) -> list[ScoredDocument]:
        q = self._embedder.embed(query)
        scored = [ScoredDocument(d, cosine(q, v)) for d, v in self._docs]
        scored.sort(key=lambda s: s.score, reverse=True)
        return [s for s in scored[:top_k] if s.score >= min_score]


class SqliteVectorStore:
    """Persistent vector store on SQLite (thread-safe; used via asyncio.to_thread)."""

    def __init__(self, path: str, embedder: Embedder | None = None):
        self._embedder = embedder or HashingEmbedder()
        self._path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS memories (
                       id TEXT PRIMARY KEY, app_name TEXT NOT NULL, user_id TEXT NOT NULL,
                       session_id TEXT, author TEXT, timestamp TEXT, text TEXT NOT NULL,
                       embedding TEXT NOT NULL, metadata TEXT)"""
            )
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_mem_user ON memories(app_name, user_id)")
            self._conn.commit()

    def upsert(
        self, *, memory_id: str, app_name: str, user_id: str, text: str, session_id: str | None = None,
        author: str | None = None, timestamp: str | None = None, metadata: dict | None = None,
    ) -> None:
        emb = self._embedder.embed(text)
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO memories VALUES (?,?,?,?,?,?,?,?,?)",
                (memory_id, app_name, user_id, session_id, author, timestamp, text,
                 json.dumps(emb), json.dumps(metadata or {})),
            )
            self._conn.commit()

    def search(self, *, app_name: str, user_id: str, query: str, top_k: int = 5,
               min_score: float = 0.08) -> list[tuple[dict, float]]:
        q = self._embedder.embed(query)
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, session_id, author, timestamp, text, embedding, metadata FROM memories "
                "WHERE app_name=? AND user_id=?", (app_name, user_id),
            ).fetchall()
        scored = []
        for rid, sid, author, ts, text, emb, meta in rows:
            score = cosine(q, json.loads(emb))
            if score >= min_score:
                scored.append(({"id": rid, "session_id": sid, "author": author, "timestamp": ts,
                                "text": text, "metadata": json.loads(meta or "{}")}, score))
        scored.sort(key=lambda s: s[1], reverse=True)
        return scored[:top_k]

    def count(self, *, app_name: str, user_id: str) -> int:
        with self._lock:
            return self._conn.execute(
                "SELECT COUNT(*) FROM memories WHERE app_name=? AND user_id=?", (app_name, user_id)
            ).fetchone()[0]

    def delete(self, *, app_name: str, user_id: str, memory_id: str | None = None) -> None:
        with self._lock:
            if memory_id:
                self._conn.execute(
                    "DELETE FROM memories WHERE app_name=? AND user_id=? AND id=?", (app_name, user_id, memory_id)
                )
            else:
                self._conn.execute("DELETE FROM memories WHERE app_name=? AND user_id=?", (app_name, user_id))
            self._conn.commit()
