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
"""Copy one Chroma collection into an existing Postgres table. Reads Chroma only.

Commits per batch with ON CONFLICT (id) DO NOTHING, so a failed run can be re-run
without duplicates.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os

import numpy as np
import psycopg
from pgvector.psycopg import register_vector
from psycopg import sql
from psycopg.types.json import Jsonb

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
source = parser.add_mutually_exclusive_group(required=True)
source.add_argument("--collection", help="read this collection from Chroma")
source.add_argument("--from-export", metavar="PREFIX", help="read the snapshot export.py wrote")
parser.add_argument("--table", required=True)
parser.add_argument("--filter-key", help="metadata key copied into its own column")
parser.add_argument("--filter-type", choices=["bigint", "text"])
parser.add_argument(
    "--batch-size",
    type=int,
    default=100 if os.environ.get("CHROMA_CLIENT") == "cloud" else 1000,
    help="rows per batch (default 100 for Chroma Cloud, 1000 otherwise)",
)
args = parser.parse_args()
if bool(args.filter_key) != bool(args.filter_type):
    raise SystemExit("Pass both --filter-key and --filter-type, or neither.")
if "PG_DSN" not in os.environ:
    raise SystemExit("Set PG_DSN to the Postgres connection string.")

columns = ["id", "embedding", "document", "metadata"]
if args.filter_key:
    columns.append(args.filter_key)
insert = sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT (id) DO NOTHING").format(
    sql.Identifier(args.table),
    sql.SQL(", ").join(map(sql.Identifier, columns)),
    sql.SQL(", ").join(sql.Placeholder() * len(columns)),
)

unconverted: list = []


def to_filter_value(value):
    if value is None:
        return None
    if args.filter_type == "bigint":
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lstrip("-").isdigit():
            return int(value)
        unconverted.append(value)
        return None
    return str(value)


def chroma_batches():
    """Yield lists of (id, embedding, document, metadata) from Chroma."""
    from _chroma import get_client, open_collection

    collection = open_collection(get_client(), args.collection)
    total = collection.count()
    for offset in range(0, total, args.batch_size):
        page = collection.get(
            include=["embeddings", "documents", "metadatas"],
            limit=args.batch_size,
            offset=offset,
        )
        if page["embeddings"] is None:
            raise SystemExit(f"No embeddings returned at offset {offset}.")
        yield list(zip(page["ids"], page["embeddings"], page["documents"], page["metadatas"]))


def export_batches():
    """Yield lists of (id, embedding, document, metadata) from an export.py snapshot."""
    batch = []
    with gzip.open(f"{args.from_export}.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            batch.append((r["id"], r["embedding"], r["document"], r["metadata"]))
            if len(batch) == args.batch_size:
                yield batch
                batch = []
    if batch:
        yield batch


if args.collection:
    from _chroma import get_client, open_collection

    source_count = open_collection(get_client(), args.collection).count()
    batches = chroma_batches()
else:
    with open(f"{args.from_export}.manifest.json", encoding="utf-8") as f:
        manifest = json.load(f)
    if not manifest.get("pass", True):
        raise SystemExit(f"This snapshot is incomplete. Run export.py again. {manifest['problems']}")
    source_count = manifest["exported"]
    batches = export_batches()

read = 0
null_filter = 0

with psycopg.connect(os.environ["PG_DSN"]) as conn:
    register_vector(conn)
    for batch in batches:
        rows = []
        for id_, emb, doc, meta in batch:
            if emb is None:
                raise SystemExit(f"Row {id_!r} has no embedding.")
            meta = meta or {}
            row = [id_, np.asarray(emb, dtype=np.float32), doc, Jsonb(meta)]
            if args.filter_key:
                value = to_filter_value(meta.get(args.filter_key))
                null_filter += value is None
                row.append(value)
            rows.append(row)
        with conn.cursor() as cur:
            cur.executemany(insert, rows)
        conn.commit()
        read += len(rows)

    pg_count = conn.execute(
        sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(args.table))
    ).fetchone()[0]

print(json.dumps({
    "source": args.collection or f"{args.from_export}.jsonl.gz",
    "table": args.table,
    "source_count": source_count,
    "loaded": pg_count,
    "rows_read_this_run": read,
    "filter_null": null_filter if args.filter_key else None,
    "filter_unconverted": len(unconverted),
    "filter_unconverted_examples": [repr(v) for v in unconverted[:5]],
}, indent=2))
