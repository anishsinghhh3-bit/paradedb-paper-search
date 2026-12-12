"""Query and HTTP entry points for the paper search service."""

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

DEFAULT_DSN = "postgresql://search:search-local@127.0.0.1:55432/paper_search"
QUERIES = {
    "postgres": """
        WITH terms AS (
            SELECT to_tsquery('simple', string_agg(quote_literal(term), ' | ')) AS q
            FROM unnest(tsvector_to_array(to_tsvector('english', %s))) AS t(term)
        )
        SELECT id, title, ts_rank_cd(search_vector, terms.q) AS score
        FROM paper_search.documents CROSS JOIN terms
        WHERE search_vector @@ terms.q
        ORDER BY score DESC, id LIMIT %s
    """,
    "bm25": """
        SELECT id, title, pdb.score(id) AS score
        FROM paper_search.documents
        WHERE title ||| %s::text OR abstract ||| %s::text
        ORDER BY score DESC, id LIMIT %s
    """,
    "bm25-title": """
        SELECT id, title, pdb.score(id) AS score
        FROM paper_search.documents
        WHERE title ||| (%s::text)::pdb.boost(2) OR abstract ||| %s::text
        ORDER BY score DESC, id LIMIT %s
    """,
}


def database_url():
    return os.environ.get("DATABASE_URL", DEFAULT_DSN)


def search(conn, query, engine, limit):
    if engine not in QUERIES:
        raise ValueError("engine must be postgres, bm25, or bm25-title")
    if not 1 <= limit <= 50:
        raise ValueError("limit must be between 1 and 50")
    query = query.strip()
    if not query or len(query) > 1000 or "\x00" in query:
        raise ValueError("q must contain 1 to 1000 characters")
    params = (query, limit) if engine == "postgres" else (query, query, limit)
    return conn.execute(QUERIES[engine], params).fetchall()


def serve(port):
    with ConnectionPool(
        database_url(),
        min_size=1,
        max_size=6,
        timeout=2,
        kwargs={
            "autocommit": True,
            "row_factory": dict_row,
            "options": "-c statement_timeout=5000 -c default_transaction_read_only=on",
        },
    ) as pool:
        pool.wait(timeout=10)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                try:
                    target = urlsplit(self.path)
                    if target.path == "/healthz":
                        with pool.connection() as conn:
                            conn.execute("SELECT 1 FROM paper_search.documents LIMIT 1")
                        self.reply(200, {"status": "ok"})
                    elif target.path == "/search":
                        self.run_search(target.query)
                    else:
                        self.reply(404, {"error": "unknown route"})
                except ValueError as error:
                    self.reply(400, {"error": str(error)})
                except (psycopg.Error, PoolTimeout):
                    self.log_error("database query failed")
                    self.reply(503, {"error": "search is temporarily unavailable"})

            def run_search(self, raw_query):
                values = parse_qs(raw_query, keep_blank_values=True, max_num_fields=3)
                if set(values) - {"q", "engine", "limit"} or any(
                    len(items) != 1 for items in values.values()
                ):
                    raise ValueError("provide q and optionally engine and limit once each")
                query = values.get("q", [""])[0]
                engine = values.get("engine", ["bm25"])[0]
                try:
                    limit = int(values.get("limit", ["10"])[0])
                except ValueError:
                    raise ValueError("limit must be an integer") from None
                started = time.perf_counter()
                with pool.connection() as conn:
                    results = search(conn, query, engine, limit)
                self.reply(
                    200,
                    {
                        "engine": engine,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                        "results": results,
                    },
                )

            def reply(self, status, content):
                data = json.dumps(content, allow_nan=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
            print(f"Search API listening at http://127.0.0.1:{port}", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    try:
        serve(parser.parse_args().port)
    except KeyboardInterrupt:
        pass
