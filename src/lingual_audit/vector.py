"""Optional dense-vector indexing and deterministic retrieval ablation helpers."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import unicodedata
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any, Protocol

from lingual_audit.evaluate import _load_golden_set, _score_arm
from lingual_audit.retrieval import (
    normalize_text,
    read_index,
    retrieve_for_item,
    snapshot_hash,
)

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
_METRICS = (
    "evidence_recall_at_k",
    "citation_integrity_rate",
    "verdict_accuracy",
    "term_accuracy",
    "conflict_detection_rate",
    "abstention_precision",
    "false_abstention_rate",
)


class Embedder(Protocol):
    model_name: str
    dimension: int

    def embed_texts(self, texts: Sequence[str], *, is_query: bool = False) -> list[list[float]]: ...


class HashedNgramEmbedder:
    """Deterministic feature-hashed Unicode token and character n-gram embeddings."""

    model_name = "hashed-ngram-v1"

    def __init__(self, dimension: int = 256) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be positive")
        self.dimension = dimension

    @staticmethod
    def _features(text: str) -> list[str]:
        normalized = " ".join(unicodedata.normalize("NFKC", text).lower().split())
        compact = normalized.replace(" ", "")
        features = [f"w:{token}" for token in _TOKEN.findall(normalized)]
        for size in (2, 3, 4):
            features.extend(
                f"c{size}:{compact[index : index + size]}"
                for index in range(max(0, len(compact) - size + 1))
            )
        return features

    def embed_texts(self, texts: Sequence[str], *, is_query: bool = False) -> list[list[float]]:
        del is_query
        embeddings = []
        for text in texts:
            vector = [0.0] * self.dimension
            for feature in self._features(str(text)):
                digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=9).digest()
                index = int.from_bytes(digest[:8], "big") % self.dimension
                vector[index] += 1.0 if digest[8] & 1 else -1.0
            norm = math.sqrt(sum(value * value for value in vector))
            embeddings.append([value / norm for value in vector] if norm else vector)
        return embeddings


class SentenceTransformerEmbedder:
    """Lazy optional sentence-transformers adapter with E5 prompt prefixes."""

    def __init__(self, model_name: str = "intfloat/multilingual-e5-small") -> None:
        self.model_name = model_name
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise RuntimeError(
                    "SentenceTransformerEmbedder requires the optional "
                    "'sentence-transformers' package"
                ) from exc
            self._model = SentenceTransformer(self.model_name)
        return self._model

    @property
    def dimension(self) -> int:
        return int(self._load().get_sentence_embedding_dimension())

    def embed_texts(self, texts: Sequence[str], *, is_query: bool = False) -> list[list[float]]:
        prefix = "query: " if is_query else "passage: "
        prepared = (
            [prefix + text for text in texts] if "e5" in self.model_name.lower() else list(texts)
        )
        encoded = self._load().encode(prepared, normalize_embeddings=True)
        return [[float(value) for value in row] for row in encoded]


def populate_embeddings(db_path: Path, embedder: Embedder) -> dict[str, Any]:
    """Replace dense embedding tables atomically and record their model metadata."""
    with closing(sqlite3.connect(db_path, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            glossary_rows = db.execute(
                """SELECT glossary_id, en_term, zh_term, definition, field_code, excerpt
                   FROM glossary_entries ORDER BY glossary_id"""
            ).fetchall()
            chunk_rows = db.execute(
                "SELECT chunk_id, text_verbatim FROM document_chunks ORDER BY chunk_id"
            ).fetchall()
            glossary_texts = [
                " ".join(str(value) for value in row[1:] if value) for row in glossary_rows
            ]
            chunk_texts = [str(row[1] or "") for row in chunk_rows]
            glossary_vectors = embedder.embed_texts(glossary_texts)
            chunk_vectors = embedder.embed_texts(chunk_texts)
            if len(glossary_vectors) != len(glossary_rows) or len(chunk_vectors) != len(chunk_rows):
                raise ValueError("Embedder returned an unexpected number of vectors")
            if any(len(vector) != embedder.dimension for vector in glossary_vectors + chunk_vectors):
                raise ValueError("Embedder returned a vector with an unexpected dimension")

            db.execute("DROP TABLE IF EXISTS glossary_embeddings")
            db.execute("DROP TABLE IF EXISTS chunk_embeddings")
            db.execute(
                "CREATE TABLE glossary_embeddings("
                "glossary_id TEXT PRIMARY KEY, embedding_json TEXT NOT NULL, model_name TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE chunk_embeddings("
                "chunk_id TEXT PRIMARY KEY, embedding_json TEXT NOT NULL, model_name TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT INTO glossary_embeddings VALUES (?, ?, ?)",
                (
                    (row[0], json.dumps(vector), embedder.model_name)
                    for row, vector in zip(glossary_rows, glossary_vectors, strict=True)
                ),
            )
            db.executemany(
                "INSERT INTO chunk_embeddings VALUES (?, ?, ?)",
                (
                    (row[0], json.dumps(vector), embedder.model_name)
                    for row, vector in zip(chunk_rows, chunk_vectors, strict=True)
                ),
            )
            db.executemany(
                "INSERT OR REPLACE INTO metadata(key, value) VALUES (?, ?)",
                (("embedding_model", embedder.model_name), ("embedding_dim", str(embedder.dimension))),
            )
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    return {
        "model_name": embedder.model_name,
        "dimension": embedder.dimension,
        "glossary_embeddings": len(glossary_rows),
        "chunk_embeddings": len(chunk_rows),
    }


def _naive_bundle(db_path: Path, case: dict[str, Any], top_k: int, direction: str) -> dict[str, Any]:
    item = case["item"]
    source, target = direction.split("_to_")
    words = _TOKEN.findall(normalize_text(item[f"{source}_text"]))
    with read_index(db_path) as db:
        rows = []
        for row in db.execute(
            "SELECT chunk_id, doc_id, doc_version, text_verbatim, excerpt_hash FROM document_chunks"
        ):
            text = normalize_text(row["text_verbatim"])
            score = sum(text.count(word) for word in words)
            if score:
                rows.append((score, row))
        candidates = [
            {
                "evidence_id": row["chunk_id"],
                "doc_id": row["doc_id"],
                "doc_version": row["doc_version"],
                "excerpt_hash": row["excerpt_hash"],
                f"candidate_{target}": None,
                "applicability": "out_of_scope",
                "support_type": "reference_material",
                "channels": ["naive_keyword"],
            }
            for _, row in sorted(rows, key=lambda pair: (-pair[0], pair[1]["chunk_id"]))[:top_k]
        ]
        corpus_hash = snapshot_hash(db)
    return {
        "audit_direction": direction,
        "corpus_snapshot_hash": corpus_hash,
        "candidates": candidates,
        "conflict_flags": {
            "same_scope_conflict": False,
            "regional_variant_present": False,
            f"{source}_only_evidence": False,
            "no_authoritative_hit": True,
            f"conflicting_{target}_terms": [],
        },
    }


def run_three_arm_ablation(
    golden_set_path: Path,
    db_path: Path,
    *,
    split: str = "all",
    top_k: int = 8,
    policy_path: Path | None = None,
    embedder: Embedder | None = None,
    direction: str | None = None,
) -> dict[str, Any]:
    """Evaluate naive document scan, deterministic FTS, and hybrid dense retrieval."""
    golden = _load_golden_set(golden_set_path, split, direction)
    direction = golden["audit_direction"]
    source = direction.split("_to_")[0]
    active_embedder = embedder or HashedNgramEmbedder()
    populate_embeddings(db_path, active_embedder)

    def controlled(case: dict[str, Any], mode: str) -> dict[str, Any]:
        item = dict(case["item"])
        if mode == "hybrid_vector":
            query = " ".join(
                filter(
                    None,
                    (
                        item[f"{source}_text"],
                        item.get("hierarchy_path"),
                        " ".join(item.get("sibling_labels", [])),
                    ),
                )
            )
            item["query_embedding"] = active_embedder.embed_texts([query], is_query=True)[0]
        return retrieve_for_item(
            db_path,
            item,
            item["domain_tag"],
            case["target_region"],
            case["target_locale"],
            policy_path,
            top_k,
            mode,
            direction=direction,
        )

    arms = {
        "v1_naive_doc_scan": _score_arm(
            golden,
            db_path,
            split,
            "v1_naive_doc_scan",
            lambda case: _naive_bundle(db_path, case, top_k, direction),
            predictions={},  # The naive document scan retrieves evidence without issuing verdicts.
        ),
        "glossary_fts": _score_arm(
            golden, db_path, split, "glossary_fts", lambda case: controlled(case, "glossary_fts")
        ),
        "hybrid_vector": _score_arm(
            golden, db_path, split, "hybrid_vector", lambda case: controlled(case, "hybrid_vector")
        ),
    }
    baseline = arms["v1_naive_doc_scan"]["metrics"]
    comparison = [
        {
            "metric": metric,
            **{name: report["metrics"][metric] for name, report in arms.items()},
            "glossary_fts_delta": arms["glossary_fts"]["metrics"][metric] - baseline[metric],
            "hybrid_vector_delta": arms["hybrid_vector"]["metrics"][metric] - baseline[metric],
        }
        for metric in _METRICS
    ]
    return {"split": split, "top_k": top_k, "arms": arms, "comparison_table": comparison}


run_ablation = run_three_arm_ablation
