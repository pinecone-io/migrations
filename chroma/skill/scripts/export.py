#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "chromadb",  # unpinned on purpose: run with --with "chromadb==<the app's version>"
# ]
# ///
"""Save one Chroma collection to a local snapshot file. Reads Chroma only."""

from __future__ import annotations

import argparse
import datetime
import gzip
import json
import os

from _chroma import get_client, get_metric, open_collection

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--collection", required=True)
parser.add_argument("--out", required=True, help="path prefix for the two output files")
parser.add_argument(
    "--batch-size",
    type=int,
    default=100 if os.environ.get("CHROMA_CLIENT") == "cloud" else 1000,
    help="rows per read (default 100 for Chroma Cloud, 1000 otherwise)",
)
args = parser.parse_args()

collection = open_collection(get_client(), args.collection)
metric, metric_source = get_metric(collection)
total = collection.count()
written = 0
dimension = None

with gzip.open(f"{args.out}.jsonl.gz", "wt", encoding="utf-8") as f:
    for offset in range(0, total, args.batch_size):
        page = collection.get(
            include=["embeddings", "documents", "metadatas"],
            limit=args.batch_size,
            offset=offset,
        )
        if page["embeddings"] is None:
            raise SystemExit(f"No embeddings returned at offset {offset}.")
        for id_, emb, doc, meta in zip(
            page["ids"], page["embeddings"], page["documents"], page["metadatas"]
        ):
            if emb is None:
                raise SystemExit(f"Row {id_!r} has no embedding.")
            values = [float(x) for x in emb]
            dimension = dimension or len(values)
            f.write(json.dumps({
                "id": id_,
                "embedding": values,
                "document": doc,
                "metadata": meta or {},
            }) + "\n")
            written += 1

manifest = {
    "collection": args.collection,
    "chroma_count": total,
    "exported": written,
    "dimension": dimension,
    "metric": metric,
    "metric_source": metric_source,
    "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
}
with open(f"{args.out}.manifest.json", "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2)

print(json.dumps({**manifest, "pass": written == total}, indent=2))
