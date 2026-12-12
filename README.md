# Research Paper Search

A Python search service over PostgreSQL 16 and ParadeDB 0.28.0. It indexes 5,183 scientific abstracts from the BEIR SciFact corpus and serves ranked search over HTTP.

## Run locally

Use Python 3.11+ and Docker Compose, or point `DATABASE_URL` at a PostgreSQL 16 database with ParadeDB 0.28.0 loaded. The Compose service binds PostgreSQL to loopback and uses demo-only credentials.

```powershell
docker compose up -d --wait
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe dataset.py
.\.venv\Scripts\python.exe search.py
```

In a second terminal, run a search and compare the rankers on the same text.

```powershell
Invoke-RestMethod 'http://127.0.0.1:8080/search?q=vitamin+D+bone+density&limit=5'
Invoke-RestMethod 'http://127.0.0.1:8080/search?q=vitamin+D+bone+density&limit=5&engine=postgres'
```

On Linux and macOS, use `.venv/bin/python` for the same commands. If the corpus archive is already available, use `dataset.py --dataset /path/to/scifact.zip`. The loader verifies BEIR’s published checksum before ingesting it.

## How it works

- The loader stages the corpus through PostgreSQL `COPY` and applies an idempotent upsert in one transaction. A repeat import avoids rewriting unchanged rows.
- PostgreSQL’s GIN index supports the baseline. The ParadeDB index tokenizes titles and abstracts with English stemming and stop words. Both allow matches on any query term.
- The API offers plain BM25, BM25 with a 2× title boost, and PostgreSQL full-text search with `ts_rank_cd`. Results use document ID as a deterministic tie-breaker. The API bounds result counts, database connections, and query time.

## Benchmark

### Held-out results

| Ranker | nDCG@10 | Recall@10 | p50 query | p95 query |
| --- | ---: | ---: | ---: | ---: |
| PostgreSQL full-text search | 0.33240 | 0.51222 | 29.464 ms | 87.460 ms |
| ParadeDB BM25 | **0.66578** | **0.80600** | **3.067 ms** | **4.356 ms** |
| ParadeDB BM25, title boosted 2× | 0.63100 | 0.76800 | 3.112 ms | 4.359 ms |

I selected plain BM25 as the API default based on nDCG@10 on the separate 809-query training split. The 2× title-boost variant scored 0.62961 versus 0.67228 for plain BM25 on that split. Both runs are included as [benchmark results](benchmark-results.json).

### Reproduce

```powershell
.\.venv\Scripts\python.exe benchmark.py --split train --passes 1
.\.venv\Scripts\python.exe benchmark.py --split test --passes 3 --output results-local.json
```

The quality metrics use BEIR relevance judgments. nDCG@10 rewards ranking relevant papers higher, and Recall@10 measures how many judged relevant papers reach the first ten results. The reported SQL latency includes query execution and fetching ten rows through Psycopg on a warmed local database. Each strategy runs 30 warm-up searches and then runs in seeded, interleaved order on the same 300 test queries across three passes. Latencies are single-client measurements on this corpus and machine.

Verification ran directly against PostgreSQL and ParadeDB in Ubuntu under WSL. A representative `EXPLAIN` showed a bitmap GIN index scan for the PostgreSQL baseline and a ParadeDB index scan for BM25. A second import updated zero rows. HTTP smoke checks exercised each ranker, query limits, empty results, and the visibility of committed inserts, updates, and deletes. The Compose file provides a local setup using the official image.

[ParadeDB source](https://github.com/paradedb/paradedb) · [ParadeDB 0.28.0 image](https://hub.docker.com/r/paradedb/paradedb/tags?page=2) · [BEIR SciFact dataset and attribution](https://huggingface.co/datasets/BeIR/scifact)
