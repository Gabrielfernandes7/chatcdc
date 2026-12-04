"""Evaluate retrieval (Recall@K, Precision@K) and refusal behaviour on eval/dataset.json.

Usage (Ollama running, CDC ingested):
    .venv/bin/python -m eval.run_eval            # retrieval metrics only
    .venv/bin/python -m eval.run_eval --generate # also runs answer generation and citation checks

Faithfulness and answer relevance are NOT computed automatically: the script writes the
generated answers to eval/results.json so they can be reviewed by hand against the rubric in README.md.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from db_relacional import RelationalDatabase
from db_vetorial import VectorDatabase
from rag import CDCAssistant, OllamaModels, Settings

DATASET_PATH = Path(__file__).resolve().parent / "dataset.json"
RESULTS_PATH = Path(__file__).resolve().parent / "results.json"


def build_assistant(settings: Settings) -> CDCAssistant:
    db = RelationalDatabase(settings.sqlite_path)
    db.initialize()
    return CDCAssistant(
        settings=settings,
        db=db,
        vectors=VectorDatabase(settings.chroma_path),
        models=OllamaModels(timeout=settings.ollama_timeout),
    )


def run(generate: bool) -> dict:
    settings = Settings.from_env()
    assistant = build_assistant(settings)
    if assistant.indexed_articles == 0:
        raise SystemExit("O CDC não está indexado. Rode a ingestão antes da avaliação.")

    items = json.loads(DATASET_PATH.read_text(encoding="utf-8"))["items"]
    k = settings.top_k
    per_question = []

    for item in items:
        retrieved = assistant.retrieve(item["question"])
        retrieved_ids = [article.article_id for article in retrieved]
        expected = set(item["expected_articles"])
        hits = expected & set(retrieved_ids)
        record = {
            "id": item["id"],
            "question": item["question"],
            "answerable": item["answerable"],
            "expected_articles": sorted(expected),
            "retrieved_articles": retrieved_ids,
            "top1_distance": round(retrieved[0].distance, 4) if retrieved else None,
            "recall_at_k": len(hits) / len(expected) if expected else None,
            "precision_at_k": len(hits) / k if expected else None,
            "refused_by_threshold": not retrieved or retrieved[0].distance > settings.max_distance,
        }
        if generate:
            result = assistant.answer(item["question"])
            record["refused"] = not result.sufficient  # full pipeline: distance gate + relevance gate
            record["sufficient"] = result.sufficient
            record["answer"] = result.answer
            record["unverified_citations"] = result.unverified_citations
            cited = set(_cited(result.answer))
            record["cited_articles"] = sorted(cited)
            record["cited_in_expected"] = bool(cited & expected) if expected else None
        per_question.append(record)
        print(f"{item['id']} top1={record['top1_distance']} recall={record['recall_at_k']} "
              f"precision={record['precision_at_k']} refused={record['refused_by_threshold']}")

    answerable = [r for r in per_question if r["answerable"]]
    unanswerable = [r for r in per_question if not r["answerable"]]
    refusal_key = "refused" if generate else "refused_by_threshold"
    summary = {
        "k": k,
        "max_distance": settings.max_distance,
        "refusal_measured_by": "pipeline" if generate else "distance gate only",
        "recall_at_k_mean": _mean(r["recall_at_k"] for r in answerable),
        "precision_at_k_mean": _mean(r["precision_at_k"] for r in answerable),
        "refusal_rate_on_out_of_scope": _mean(1.0 if r[refusal_key] else 0.0 for r in unanswerable),
        "false_refusal_rate_on_in_scope": _mean(1.0 if r[refusal_key] else 0.0 for r in answerable),
        "top1_distance_answerable": _range(r["top1_distance"] for r in answerable),
        "top1_distance_out_of_scope": _range(r["top1_distance"] for r in unanswerable),
    }
    # Recall by question group (id prefix), so easy questions do not hide hard ones.
    summary["recall_at_k_by_group"] = {
        group: _mean(r["recall_at_k"] for r in answerable if r["id"][0] == group)
        for group in sorted({r["id"][0] for r in answerable})
    }
    if generate:
        summary["cited_in_expected_rate"] = _mean(
            1.0 if r["cited_in_expected"] else 0.0 for r in answerable if r.get("cited_in_expected") is not None
        )
        summary["answers_with_unverified_citations"] = sum(1 for r in per_question if r.get("unverified_citations"))
    return {"summary": summary, "items": per_question}


def _cited(text: str) -> list[str]:
    from rag import extract_cited_articles

    return extract_cited_articles(text)


def _mean(values) -> float | None:
    values = [value for value in values if value is not None]
    return round(sum(values) / len(values), 4) if values else None


def _range(values) -> list[float] | None:
    values = [value for value in values if value is not None]
    return [round(min(values), 4), round(max(values), 4)] if values else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--generate", action="store_true", help="also generate answers (slow on CPU)")
    args = parser.parse_args()
    report = run(generate=args.generate)
    RESULTS_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"Detalhes gravados em {RESULTS_PATH}")


if __name__ == "__main__":
    main()
