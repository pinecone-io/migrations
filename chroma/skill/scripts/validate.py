#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "chromadb",  # unpinned on purpose: run with --with "chromadb==<the app's version>"
#   "numpy",
#   "pgvector==0.5.1",
#   "psycopg[binary]==3.3.6",
# ]
# ///
"""Compare search results and query latency between Chroma and Postgres. Read only.

Both systems search approximately, so the pass bar is a mean top-k overlap of 0.9,
not 1.0. Latency includes network time from this machine, so run it from where
the app runs for numbers that predict production.
"""

from __future__ import annotations

import argparse
import json
import os
import time

import numpy as np
import psycopg
from pgvector.psycopg import register_vector
from psycopg import sql

OPERATORS = {"l2": "<->", "cosine": "<=>", "ip": "<#>"}
WARMUP = 3

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--collection", help="Chroma collection (not needed with --no-chroma)")
parser.add_argument("--table", required=True)
parser.add_argument("--metric", required=True, choices=OPERATORS)
parser.add_argument("--k", type=int, default=10)
parser.add_argument("--queries", help="JSONL of real queries: {\"embedding\": [...], \"text\": \"...\"}")
parser.add_argument("--samples", type=int, default=100, help="random stored vectors, if no --queries")
parser.add_argument("--no-chroma", action="store_true", help="measure Postgres latency only")
parser.add_argument("--max-p95-ms", type=float, help="fail if Postgres p95 latency is above this")
parser.add_argument("--filter-key", help="filter column: compare filtered searches")
parser.add_argument("--filter-type", choices=["bigint", "text"])
parser.add_argument("--filter-value", help="value of the filter column to search within")
args = parser.parse_args()
if len({bool(args.filter_key), bool(args.filter_type), args.filter_value is not None}) > 1:
    raise SystemExit("Pass --filter-key, --filter-type and --filter-value together, or none.")
if "PG_DSN" not in os.environ:
    raise SystemExit("Set PG_DSN to the Postgres connection string.")
if not args.no_chroma and not args.collection:
    raise SystemExit("Pass --collection, or --no-chroma to measure Postgres only.")
K = args.k


def as_list(vec) -> list[float]:
    # pgvector returns a Vector in newer versions and a numpy array in older ones.
    return vec.to_list() if hasattr(vec, "to_list") else np.asarray(vec).tolist()


def percentiles(ms: list[float]) -> dict | None:
    if not ms:
        return None
    return {
        "p50_ms": round(float(np.percentile(ms, 50)), 2),
        "p95_ms": round(float(np.percentile(ms, 95)), 2),
        "max_ms": round(max(ms), 2),
    }


table = sql.Identifier(args.table)
where, where_params, chroma_where = sql.SQL(""), (), None
if args.filter_key:
    value = int(args.filter_value) if args.filter_type == "bigint" else args.filter_value
    where = sql.SQL("WHERE {} = %s ").format(sql.Identifier(args.filter_key))
    where_params, chroma_where = (value,), {args.filter_key: value}
knn = sql.SQL(
    "SELECT id FROM {} {}ORDER BY embedding " + OPERATORS[args.metric] + " %s LIMIT %s"
).format(table, where)

collection = None
if not args.no_chroma:
    from _chroma import get_client, open_collection

    collection = open_collection(get_client(), args.collection)

with psycopg.connect(os.environ["PG_DSN"]) as conn:
    register_vector(conn)
    pg_count = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0]

    if args.queries:
        queries = []
        with open(args.queries, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if line.strip():
                    q = json.loads(line)
                    queries.append((q.get("text") or f"query {n}", q["embedding"], None))
        source = f"real queries from {args.queries}"
    else:
        rows = conn.execute(
            sql.SQL("SELECT id, embedding FROM {} {}ORDER BY random() LIMIT %s").format(table, where),
            (*where_params, args.samples),
        ).fetchall()
        queries = [(f"stored row {i}", as_list(v), i) for i, v in rows]
        source = "random stored vectors"
    if not queries:
        raise SystemExit("No queries to run.")

    def run_pg(vec):
        return [r[0] for r in conn.execute(knn, (*where_params, np.asarray(vec, dtype=np.float32), K + 1))]

    def run_chroma(vec):
        return collection.query(query_embeddings=[vec], n_results=K + 1, where=chroma_where)["ids"][0]

    for _, vec, _ in queries[:WARMUP]:
        run_pg(vec)
        if collection is not None:
            run_chroma(vec)

    pg_ms, chroma_ms, results = [], [], []
    for label, vec, own_id in queries:
        t = time.perf_counter()
        pg_ids = run_pg(vec)
        pg_ms.append((time.perf_counter() - t) * 1000)
        if collection is None:
            continue
        t = time.perf_counter()
        chroma_ids = run_chroma(vec)
        chroma_ms.append((time.perf_counter() - t) * 1000)
        chroma_top = [i for i in chroma_ids if i != own_id][:K]
        pg_top = [i for i in pg_ids if i != own_id][:K]
        if chroma_top:
            overlap = len(set(chroma_top) & set(pg_top)) / len(chroma_top)
            results.append((overlap, label))

mean = sum(o for o, _ in results) / len(results) if results else None
pg_latency = percentiles(pg_ms)
overlap_ok = True if collection is None else (mean is not None and mean >= 0.9)
latency_ok = args.max_p95_ms is None or pg_latency["p95_ms"] <= args.max_p95_ms

print(json.dumps({
    "collection": args.collection,
    "table": args.table,
    "query_source": source,
    "filter": f"{args.filter_key} = {args.filter_value}" if args.filter_key else None,
    "queries": len(queries),
    "chroma_count": collection.count() if collection is not None else None,
    "pg_count": pg_count,
    "mean_overlap": round(mean, 3) if mean is not None else None,
    "lowest_overlap": [
        {"query": label, "overlap": round(o, 2)} for o, label in sorted(results)[:5]
    ],
    "latency_postgres": pg_latency,
    "latency_chroma": percentiles(chroma_ms),
    "max_p95_ms": args.max_p95_ms,
    "pass": overlap_ok and latency_ok,
}, indent=2))
