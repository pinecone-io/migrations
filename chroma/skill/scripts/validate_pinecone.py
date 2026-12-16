#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pinecone==11.0.0"]
# ///
"""Compare Pinecone's search results with exact results from an export.py snapshot. Read only.

Pinecone searches approximately, so the pass bar is a mean top-k overlap of 0.9, not 1.0.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import random
import time

import numpy as np
from pinecone import Pinecone

from _pinecone import is_zero, pinecone_id

WARMUP = 3
CHUNK = 2000

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--from-export", required=True, metavar="PREFIX", help="snapshot export.py wrote")
parser.add_argument("--index", required=True)
parser.add_argument("--namespace", help="default: the Chroma collection name")
parser.add_argument("--k", type=int, default=10)
parser.add_argument("--queries", help="JSONL of real queries: {\"embedding\": [...], \"text\": \"...\"}")
parser.add_argument("--samples", type=int, default=100, help="random stored vectors, if no --queries")
parser.add_argument("--filter-key", help="metadata key: compare filtered searches")
parser.add_argument("--filter-value", help="JSON value to match, such as 42 or '\"acme\"'")
parser.add_argument("--max-p95-ms", type=float, help="fail if Pinecone p95 latency is above this")
args = parser.parse_args()
if (args.filter_key is None) != (args.filter_value is None):
    raise SystemExit("Pass --filter-key and --filter-value together, or neither.")
if "PINECONE_API_KEY" not in os.environ:
    raise SystemExit("Set PINECONE_API_KEY.")
K = args.k
try:
    filter_value = json.loads(args.filter_value) if args.filter_key else None
except json.JSONDecodeError:
    raise SystemExit("--filter-value must be JSON. Put text in double quotes: '\"acme\"'.") from None

with open(f"{args.from_export}.manifest.json", encoding="utf-8") as f:
    manifest = json.load(f)
metric = manifest["metric"]
namespace = args.namespace or manifest["collection"]


zero_ids: set[str] = set()


def same(a, b) -> bool:
    return a == b and isinstance(a, bool) == isinstance(b, bool)


def chunks():
    """Yield (ids, vectors) for the snapshot rows that match the filter."""
    ids, vectors = [], []
    with gzip.open(f"{args.from_export}.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            if is_zero(row["embedding"]):
                zero_ids.add(row["id"])
                continue
            if args.filter_key and not same((row["metadata"] or {}).get(args.filter_key), filter_value):
                continue
            ids.append(pinecone_id(row["id"]))
            vectors.append(row["embedding"])
            if len(ids) == CHUNK:
                yield ids, np.asarray(vectors, dtype=np.float32)
                ids, vectors = [], []
    if ids:
        yield ids, np.asarray(vectors, dtype=np.float32)


if args.queries:
    with open(args.queries, encoding="utf-8") as f:
        loaded = [json.loads(line) for line in f if line.strip()]
    queries = [(q.get("text") or f"query {n}", q["embedding"], None) for n, q in enumerate(loaded, 1)]
    source = f"real queries from {args.queries}"
else:
    rng, queries, seen = random.Random(0), [], 0
    for ids, vectors in chunks():
        for id_, vector in zip(ids, vectors):
            seen += 1
            slot = len(queries) if len(queries) < args.samples else rng.randrange(seen)
            if slot < args.samples:
                item = (f"stored row {id_}", vector.tolist(), id_)
                queries[slot:slot + 1] = [item]
    source = "random stored vectors"
if not queries:
    raise SystemExit("No queries to run.")

Q = np.asarray([q[1] for q in queries], dtype=np.float32)


def normalized(m):
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    return m / np.where(norms == 0, 1, norms)


def distances(vectors):
    if metric == "cosine":
        return -normalized(Q) @ normalized(vectors).T
    if metric == "ip":
        return -Q @ vectors.T
    return (Q**2).sum(1)[:, None] - 2 * Q @ vectors.T + (vectors**2).sum(1)[None, :]


best: list[list[tuple[float, str]]] = [[] for _ in queries]
matching = 0
for ids, vectors in chunks():
    matching += len(ids)
    d = distances(vectors)
    for i in range(len(queries)):
        top = np.argsort(d[i], kind="stable")[: K + 1]
        best[i] = sorted(best[i] + [(float(d[i][j]), ids[j]) for j in top])[: K + 1]

index = Pinecone(api_key=os.environ["PINECONE_API_KEY"]).index(name=args.index)
search_filter = {args.filter_key: {"$eq": filter_value}} if args.filter_key else None


def run(vector) -> list[str]:
    response = index.documents.search(
        namespace=namespace,
        top_k=K + 1,
        score_by=[{"type": "dense_vector", "field": "embedding", "values": vector}],
        filter=search_filter,
    )
    return [match.id for match in response.matches]


for _, vector, _ in queries[:WARMUP]:
    run(vector)

ms, results = [], []
for (label, vector, own_id), expected in zip(queries, best):
    t = time.perf_counter()
    found = run(vector)
    ms.append((time.perf_counter() - t) * 1000)
    want = [i for _, i in expected if i != own_id][:K]
    got = [i for i in found if i != own_id][:K]
    if want:
        results.append((len(set(want) & set(got)) / len(want), label))

mean = sum(o for o, _ in results) / len(results) if results else None
p95 = float(np.percentile(ms, 95))
count = index.namespaces.describe(name=namespace).record_count
expected_count = manifest["exported"] - len(zero_ids)
passed = (
    mean is not None
    and mean >= 0.9
    and count == expected_count
    and (args.max_p95_ms is None or p95 <= args.max_p95_ms)
)
print(json.dumps({
    "index": args.index,
    "namespace": namespace,
    "compared_with": f"exact search over {args.from_export}.jsonl.gz",
    "query_source": source,
    "filter": f"{args.filter_key} = {args.filter_value}" if args.filter_key else None,
    "rows_matching_filter": matching if args.filter_key else None,
    "queries": len(queries),
    "source_count": expected_count,
    "zero_vectors_skipped": len(zero_ids),
    "pinecone_count": count,
    "mean_overlap": round(mean, 3) if mean is not None else None,
    "lowest_overlap": [{"query": label, "overlap": round(o, 2)} for o, label in sorted(results)[:5]],
    "latency_pinecone": {
        "p50_ms": round(float(np.percentile(ms, 50)), 2),
        "p95_ms": round(p95, 2),
        "max_ms": round(max(ms), 2),
    },
    "max_p95_ms": args.max_p95_ms,
    "pass": passed,
}, indent=2))
raise SystemExit(0 if passed else 1)
