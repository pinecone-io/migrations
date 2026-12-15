#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "chromadb",  # unpinned on purpose: run with --with "chromadb==<the app's version>"
# ]
# ///
"""List every Chroma collection with what the migration needs to know. Read only."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict

from _chroma import collection_names, get_client, get_embedding_function, get_metric, open_collection

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--sample", type=int, default=1000, help="rows to sample per collection")
args = parser.parse_args()

client = get_client()
report = []
for name in collection_names(client):
    collection = open_collection(client, name)
    metric, source = get_metric(collection)
    page = collection.get(limit=args.sample, include=["embeddings", "metadatas"])
    embeddings = page["embeddings"]
    has_embeddings = embeddings is not None and len(embeddings) > 0 and embeddings[0] is not None

    key_types: dict[str, Counter] = defaultdict(Counter)
    for meta in page["metadatas"] or []:
        for key, value in (meta or {}).items():
            key_types[key][type(value).__name__] += 1

    report.append({
        "collection": name,
        "count": collection.count(),
        "has_embeddings": has_embeddings,
        "dimension": len(embeddings[0]) if has_embeddings else None,
        "metric": metric,
        "metric_source": source,
        "embedding_function": get_embedding_function(collection),
        "sample_size": len(page["ids"]),
        "metadata_keys": {
            key: {"types": dict(types), "present_in": sum(types.values())}
            for key, types in key_types.items()
        },
    })

print(json.dumps(report, indent=2))
