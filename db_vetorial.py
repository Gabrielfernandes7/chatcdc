"""ChromaDB persistence: the CDC vector collection (cosine similarity, local storage)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chromadb

COLLECTION_NAME = "cdc"


@dataclass(frozen=True)
class SearchHit:
    """One nearest-neighbour result. ``distance`` is cosine distance (0 = identical)."""

    doc_id: str
    document: str
    metadata: dict[str, Any]
    distance: float


class VectorDatabase:
    """Wraps a persistent ChromaDB collection holding one entry per CDC article."""

    def __init__(self, path: Path, collection_name: str = COLLECTION_NAME) -> None:
        path.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(path))
        self._collection = self._client.get_or_create_collection(
            name=collection_name,
            metadata={"hnsw:space": "cosine"},
        )

    def count(self) -> int:
        """Return the number of indexed articles."""
        return self._collection.count()

    def existing_hashes(self, key: str = "text_sha256") -> dict[str, str]:
        """Map each indexed document id to the hash stored under ``key``."""
        data = self._collection.get(include=["metadatas"])
        return {
            doc_id: str(metadata.get(key, ""))
            for doc_id, metadata in zip(data["ids"], data["metadatas"])
        }

    def upsert(
        self,
        doc_ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
    ) -> None:
        """Insert or replace entries by stable id, so re-indexing never duplicates them."""
        if not doc_ids:
            return
        self._collection.upsert(
            ids=doc_ids,
            embeddings=embeddings,
            documents=documents,
            metadatas=metadatas,
        )

    def update_metadata(self, metadata_by_id: dict[str, dict[str, Any]]) -> None:
        """Replace the metadata of existing entries without touching their vectors."""
        if metadata_by_id:
            self._collection.update(ids=list(metadata_by_id), metadatas=list(metadata_by_id.values()))

    def delete_missing(self, keep_ids: set[str], prefix: str = "") -> int:
        """Delete entries with ``prefix`` that are no longer in their source. Return how many."""
        existing_ids = self._collection.get(include=[])["ids"]
        stale_ids = [i for i in existing_ids if i.startswith(prefix) and i not in keep_ids]
        if stale_ids:
            self._collection.delete(ids=stale_ids)
        return len(stale_ids)

    def search(self, embedding: list[float], n_results: int) -> list[SearchHit]:
        """Return the ``n_results`` closest entries to the query embedding."""
        result = self._collection.query(
            query_embeddings=[embedding],
            n_results=n_results,
            include=["documents", "metadatas", "distances"],
        )
        return [
            SearchHit(doc_id=doc_id, document=document, metadata=dict(metadata), distance=float(distance))
            for doc_id, document, metadata, distance in zip(
                result["ids"][0],
                result["documents"][0],
                result["metadatas"][0],
                result["distances"][0],
            )
        ]
