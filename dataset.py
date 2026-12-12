"""Download and atomically load the official BEIR SciFact corpus."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

import psycopg

from search import database_url

DATASET_URL = "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip"
DATASET_MD5 = "5f7d1de60b170fc8027bb7898e2efca1"


def dataset(path):
    if not path.exists():
        with urlopen(DATASET_URL, timeout=45) as response:
            data = response.read()
        if hashlib.md5(data, usedforsecurity=False).hexdigest() != DATASET_MD5:
            raise ValueError("download does not match BEIR's published checksum")
        path.write_bytes(data)
    with path.open("rb") as handle:
        digest = hashlib.file_digest(
            handle, lambda: hashlib.md5(usedforsecurity=False)
        ).hexdigest()
    if digest != DATASET_MD5:
        raise ValueError(f"{path} does not match BEIR's published checksum")
    return ZipFile(path)


def json_records(archive, name):
    with archive.open(f"scifact/{name}.jsonl") as source:
        for line in source:
            yield json.loads(line)


def judgments(archive, split):
    with archive.open(f"scifact/qrels/{split}.tsv") as source:
        rows = csv.DictReader(io.TextIOWrapper(source, encoding="utf-8"), delimiter="\t")
        results = {}
        for row in rows:
            docs = results.setdefault(row["query-id"], {})
            docs[int(row["corpus-id"])] = int(row["score"])
        return results


def ingest(path):
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    with dataset(path) as archive, psycopg.connect(database_url()) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(724153, 1)")
        conn.execute(schema)
        conn.execute("""
            CREATE TEMP TABLE incoming (id bigint PRIMARY KEY, title text, abstract text)
            ON COMMIT DROP
        """)
        with conn.cursor().copy("COPY incoming (id, title, abstract) FROM STDIN") as copy:
            count = 0
            for row in json_records(archive, "corpus"):
                copy.write_row((int(row["_id"]), row["title"], row["text"]))
                count += 1
        if count != 5183:
            raise ValueError(f"expected 5183 corpus records, found {count}")
        merged = conn.execute("""
            INSERT INTO paper_search.documents AS d (id, title, abstract)
            SELECT id, title, abstract FROM incoming
            ON CONFLICT (id) DO UPDATE SET title = EXCLUDED.title, abstract = EXCLUDED.abstract
            WHERE (d.title, d.abstract) IS DISTINCT FROM (EXCLUDED.title, EXCLUDED.abstract)
        """).rowcount
    with psycopg.connect(database_url(), autocommit=True) as conn:
        conn.execute("VACUUM ANALYZE paper_search.documents")
    print(f"Loaded {count:,} corpus documents. {merged:,} rows inserted or updated.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("scifact.zip"))
    ingest(parser.parse_args().dataset)
