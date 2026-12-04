"""ChromaDB indexing, stable ids, re-indexing and semantic search."""

from __future__ import annotations

from pathlib import Path

from db_vetorial import VectorDatabase


def _vectors(tmp_path: Path) -> VectorDatabase:
    return VectorDatabase(tmp_path / "chroma")


def test_upsert_with_stable_ids_does_not_duplicate(tmp_path: Path) -> None:
    vectors = _vectors(tmp_path)
    vectors.upsert(["cdc-art-26"], [[1.0, 0.0]], ["texto A"], [{"text_sha256": "1"}])
    vectors.upsert(["cdc-art-26"], [[1.0, 0.0]], ["texto A revisado"], [{"text_sha256": "2"}])

    assert vectors.count() == 1
    assert vectors.existing_hashes() == {"cdc-art-26": "2"}


def test_search_returns_nearest_entries_with_cosine_distance(tmp_path: Path) -> None:
    vectors = _vectors(tmp_path)
    vectors.upsert(
        ["near", "far"],
        [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        ["perto", "longe"],
        [{"article_id": "Art. 1"}, {"article_id": "Art. 2"}],
    )

    hits = vectors.search([0.9, 0.1, 0.0], n_results=1)

    assert [hit.doc_id for hit in hits] == ["near"]
    assert hits[0].document == "perto"
    assert hits[0].metadata["article_id"] == "Art. 1"
    assert 0.0 <= hits[0].distance < 0.1


def test_delete_missing_removes_only_stale_entries(tmp_path: Path) -> None:
    vectors = _vectors(tmp_path)
    vectors.upsert(["a", "b", "c"], [[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]], ["a", "b", "c"], [{"n": 1}, {"n": 2}, {"n": 3}])

    removed = vectors.delete_missing({"a", "c"})

    assert removed == 1
    assert vectors.count() == 2
    assert set(vectors.existing_hashes()) == {"a", "c"}


def test_index_survives_reopening(tmp_path: Path) -> None:
    _vectors(tmp_path).upsert(["x"], [[1.0, 0.0]], ["doc"], [{"n": 1}])
    assert _vectors(tmp_path).count() == 1
