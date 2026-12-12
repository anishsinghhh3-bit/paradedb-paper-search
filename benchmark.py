"""Compare ranking relevance and warm, single-client query latency."""

import argparse
import json
import math
import random
import statistics
import time
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from dataset import dataset, json_records, judgments
from search import QUERIES, database_url, search


def ndcg_at_10(ids, grades):
    def dcg(values):
        return sum((2 ** grade - 1) / math.log2(rank + 2) for rank, grade in enumerate(values))

    ideal = dcg(sorted(grades.values(), reverse=True)[:10])
    return dcg([grades.get(doc_id, 0) for doc_id in ids]) / ideal if ideal else 0.0


def evaluate(path, split, passes):
    with dataset(path) as archive:
        queries = {item["_id"]: item["text"] for item in json_records(archive, "queries")}
        qrels = judgments(archive, split)
    query_ids = sorted(qrels)
    rng = random.Random(29)
    by_engine = {
        name: {"ndcg": [], "recall": [], "latency": []}
        for name in QUERIES
    }
    with psycopg.connect(database_url(), autocommit=True, row_factory=dict_row) as conn:
        metadata = conn.execute("""
            SELECT current_setting('server_version') AS postgres,
                   (SELECT extversion FROM pg_extension WHERE extname = 'pg_search') AS paradedb,
                   (SELECT count(*) FROM paper_search.documents) AS documents
        """).fetchone()
        if metadata["documents"] != 5183:
            raise ValueError("the SciFact benchmark requires the 5183-document snapshot")
        warmup = rng.sample(query_ids, min(30, len(query_ids)))
        for engine in QUERIES:
            for query_id in warmup:
                search(conn, queries[query_id], engine, 10)
        for run in range(passes):
            rng.shuffle(query_ids)
            for query_id in query_ids:
                engines = list(QUERIES)
                rng.shuffle(engines)
                for engine in engines:
                    start = time.perf_counter_ns()
                    hits = search(conn, queries[query_id], engine, 10)
                    elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
                    scores = by_engine[engine]
                    scores["latency"].append(elapsed_ms)
                    if run == 0:
                        ids = [hit["id"] for hit in hits]
                        grades = qrels[query_id]
                        relevant = {doc_id for doc_id, score in grades.items() if score > 0}
                        scores["ndcg"].append(ndcg_at_10(ids, grades))
                        scores["recall"].append(len(relevant.intersection(ids)) / len(relevant))
    result = {}
    for name, scores in by_engine.items():
        timings = sorted(scores["latency"])
        result[name] = {
            "ndcg_at_10": round(statistics.mean(scores["ndcg"]), 5),
            "recall_at_10": round(statistics.mean(scores["recall"]), 5),
            "p50_ms": round(statistics.median(timings), 3),
            "p95_ms": round(timings[math.ceil(len(timings) * 0.95) - 1], 3),
        }
    return {
        "dataset": "BEIR SciFact",
        "split": split,
        "queries": len(query_ids),
        "timed_queries_per_engine": len(query_ids) * passes,
        **metadata,
        "engines": result,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("scifact.zip"))
    parser.add_argument("--split", choices=["train", "test"], default="test")
    parser.add_argument("--passes", type=int, default=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.passes < 1:
        parser.error("--passes must be at least 1")
    report = json.dumps(evaluate(args.dataset, args.split, args.passes), indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")
