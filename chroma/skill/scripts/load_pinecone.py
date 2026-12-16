#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pinecone==11.0.0"]
# ///
"""Load an export.py snapshot into a Pinecone document index. Doesn't need Chroma.

Upserts overwrite by ID, so a failed run can be re-run with --resume.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import re
import time
from collections import Counter, defaultdict

from _pinecone import is_zero, pinecone_id, valid_id

METRICS = {"l2": "euclidean", "cosine": "cosine", "ip": "dotproduct"}
MAX_DIMENSION = 20_000
MAX_KEY_BYTES = 64
MAX_METADATA_BYTES = 40 * 1024
MAX_TEXT_BYTES = 100 * 1024
MAX_TEXT_TOKENS = 10_000
MAX_TOKEN_BYTES = 1024
MAX_EXACT_INT = 2**53
ROWS_PER_CALL = 1000
REQUEST_BYTES = 1_500_000

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--from-export", required=True, metavar="PREFIX", help="snapshot export.py wrote")
parser.add_argument("--index", help="Pinecone index name")
parser.add_argument("--namespace", help="default: the Chroma collection name")
parser.add_argument("--dry-run", action="store_true", help="only check the rows; no account needed")
parser.add_argument("--create", action="store_true", help="create the index if it doesn't exist")
parser.add_argument("--cloud", default="aws")
parser.add_argument("--region", default="us-east-1")
parser.add_argument("--resume", action="store_true", help="allow a namespace that already has rows")
parser.add_argument("--rename", action="append", default=[], metavar="OLD=NEW", help="rename a metadata key")
parser.add_argument("--ints-as-strings", action="append", default=[], metavar="KEY",
                    help="store this key as text, to keep integers over 2^53 exact")
parser.add_argument("--lists-as-strings", action="store_true", help="store non-text lists as lists of text")
parser.add_argument("--omit-long-text", action="store_true",
                    help="load rows whose document is over the text limit without the document")
parser.add_argument("--remap-ids", action="store_true",
                    help="give IDs Pinecone refuses a new ID, and save both in PREFIX.id_map.jsonl")
parser.add_argument("--skip-zero-vectors", action="store_true", help="leave out rows whose vector is all zeros")
parser.add_argument("--wait", type=int, default=300, help="seconds to wait for the row count to settle")
args = parser.parse_args()
if not args.dry_run and not args.index:
    raise SystemExit("Pass --index, or --dry-run to only check the rows.")
if any("=" not in r for r in args.rename):
    raise SystemExit("--rename takes OLD=NEW.")
renames = dict(r.split("=", 1) for r in args.rename)

with open(f"{args.from_export}.manifest.json", encoding="utf-8") as f:
    manifest = json.load(f)
if not manifest.get("pass", True):
    raise SystemExit(f"This snapshot is incomplete. Run export.py again. {manifest['problems']}")
if manifest["metric"] not in METRICS:
    raise SystemExit(f"Unknown metric {manifest['metric']!r}.")
namespace = args.namespace or manifest["collection"]
dimension = manifest["dimension"]
metric = METRICS[manifest["metric"]]


def rows():
    with gzip.open(f"{args.from_export}.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def convert(row) -> tuple[dict, list[str], Counter]:
    """Return (Pinecone document, problems that block the load, changes made)."""
    problems: list[str] = []
    changes: Counter = Counter()
    id_, vector, text = row["id"], row["embedding"], row["document"]
    new_id = id_
    if not valid_id(id_):
        if args.remap_ids:
            new_id = pinecone_id(id_)
            changes["IDs replaced"] += 1
        else:
            problems.append("ID is empty, not ASCII or over 512 characters")
    if len(vector) != dimension:
        problems.append("vector has a different dimension")
    if not all(map(math.isfinite, vector)):
        problems.append("vector holds NaN or infinity")
    if is_zero(vector) and not args.skip_zero_vectors:
        problems.append("vector is all zeros")

    metadata = {}
    for old_key, value in (row["metadata"] or {}).items():
        key = renames.get(old_key, old_key)
        if value is None:
            changes["null metadata values left out"] += 1
            continue
        if not key or key[0] in "_$" or len(key.encode()) > MAX_KEY_BYTES:
            problems.append(f"metadata key {key!r} is empty, starts with _ or $, or is over 64 bytes")
        elif key in ("embedding", "document"):
            problems.append(f"metadata key {key!r} clashes with a field name")
        elif key in metadata:
            problems.append(f"two metadata keys are named {key!r}")
        if old_key in args.ints_as_strings and isinstance(value, int):
            value = str(value)
            changes[f"{old_key} stored as text"] += 1
        if isinstance(value, list) and not all(isinstance(v, str) for v in value):
            if args.lists_as_strings:
                value = [v if isinstance(v, str) else json.dumps(v) for v in value]
                changes[f"{old_key} stored as a list of text"] += 1
            else:
                problems.append(f"{old_key} is a list of non-text values")
        elif isinstance(value, dict):
            problems.append(f"{old_key} is a nested object")
        elif isinstance(value, int) and abs(value) > MAX_EXACT_INT:
            problems.append(f"{old_key} has integers over 2^53, which Pinecone would round")
        elif isinstance(value, float) and not math.isfinite(value):
            problems.append(f"{old_key} holds NaN or infinity")
        metadata[key] = value
    if new_id != id_:
        if "chroma_id" in metadata:
            problems.append("metadata key 'chroma_id' is needed for the old ID")
        metadata["chroma_id"] = id_
    if len(json.dumps(metadata, ensure_ascii=False).encode()) > MAX_METADATA_BYTES:
        problems.append("metadata is over 40 KB")

    document = {"_id": new_id, "embedding": vector, **metadata}
    if text:
        # Pinecone's tokenizer isn't public, so this word count is an estimate.
        words = re.findall(r"[^\W_]+", text)
        too_long = (
            len(text.encode()) > MAX_TEXT_BYTES
            or len(words) > MAX_TEXT_TOKENS
            or any(len(w.encode()) > MAX_TOKEN_BYTES for w in words)
        )
        if too_long and args.omit_long_text:
            changes["documents left out for length"] += 1
        elif too_long:
            problems.append("document is over 100 KB or 10,000 words, or has a word over 1,024 bytes")
        else:
            document["document"] = text
    return document, problems, changes


checked, text_rows, skipped = 0, 0, 0
ids: set[str] = set()
id_map: dict[str, str] = {}
problem_ids: dict[str, list] = defaultdict(list)
problem_counts: Counter = Counter()
changes: Counter = Counter()
if not dimension or dimension > MAX_DIMENSION:
    problem_counts[f"dimension {dimension} isn't between 1 and {MAX_DIMENSION:,}"] = 1
for row in rows():
    document, problems, changed = convert(row)
    checked += 1
    if args.skip_zero_vectors and is_zero(row["embedding"]):
        skipped += 1
        continue
    if document["_id"] in ids:
        problems.append("ID appears more than once")
    ids.add(document["_id"])
    if document["_id"] != row["id"]:
        id_map[row["id"]] = document["_id"]
    text_rows += "document" in document
    changes.update(changed)
    for problem in set(problems):
        problem_counts[problem] += 1
        if len(problem_ids[problem]) < 5:
            problem_ids[problem].append(row["id"])
if checked != manifest["exported"]:
    problem_counts[f"snapshot has {checked} rows, manifest says {manifest['exported']}"] = 1

report = {
    "source": f"{args.from_export}.jsonl.gz",
    "index": args.index,
    "namespace": namespace,
    "dimension": dimension,
    "metric": metric,
    "rows_checked": checked,
    "rows_skipped": skipped,
    "rows_with_document": text_rows,
    "changes": dict(changes),
    "problems": [
        {"problem": p, "rows": n, "example_ids": problem_ids.get(p, [])}
        for p, n in problem_counts.most_common()
    ],
}
if args.dry_run or problem_counts:
    print(json.dumps({**report, "pass": not problem_counts}, indent=2))
    raise SystemExit(1 if problem_counts else 0)

if "PINECONE_API_KEY" not in os.environ:
    raise SystemExit("Set PINECONE_API_KEY.")

from pinecone import ForbiddenError, NotFoundError, Pinecone, SchemaBuilder  # noqa: E402

pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
created = False
if not pc.indexes.exists(name=args.index):
    if not args.create:
        raise SystemExit(f"Index {args.index!r} doesn't exist. Pass --create to create it.")
    schema = (
        SchemaBuilder()
        .add_dense_vector_field("embedding", dimension=dimension, metric=metric)
        .add_string_field("document", full_text_search={"language": "en"})
        .build()
    )
    try:
        pc.indexes.create(
            name=args.index,
            schema=schema,
            deployment={"deployment_type": "managed", "cloud": args.cloud, "region": args.region},
        )
    except ForbiddenError as e:
        raise SystemExit(
            f"Pinecone refused to create index {args.index!r}: {e}\n"
            "If the project is at its index limit, pass --index with an index this script created "
            "for the same dimension and metric (each collection gets its own namespace), delete "
            "an index you don't need, or upgrade the plan."
        ) from None
    created = True

fields = pc.indexes.describe(name=args.index).schema.fields
vector_field = fields.get("embedding")
if (
    vector_field is None
    or getattr(vector_field, "dimension", None) != dimension
    or getattr(vector_field, "metric", None) != metric
    or "document" not in fields
):
    raise SystemExit(
        f"Index {args.index!r} needs an 'embedding' field ({dimension} dimensions, {metric}) "
        "and a 'document' text field. Use another index name."
    )
index = pc.index(name=args.index)


def count() -> int:
    try:
        return index.namespaces.describe(name=namespace).record_count
    except NotFoundError:
        return 0


before = count()
if before and not args.resume:
    raise SystemExit(
        f"Namespace {namespace!r} already has {before} rows. Pass --resume if an earlier run "
        "of this load wrote them, or use another --namespace."
    )

sent, errors = 0, []
expected = checked - skipped
if id_map:
    with open(f"{args.from_export}.id_map.jsonl", "w", encoding="utf-8") as f:
        for old, new in id_map.items():
            f.write(json.dumps({"chroma_id": old, "pinecone_id": new}) + "\n")


def send(documents):
    global sent
    largest = max(len(json.dumps(d).encode()) for d in documents)
    batch_size = max(1, min(500, REQUEST_BYTES // largest))
    result = index.documents.batch_upsert(
        namespace=namespace, documents=documents, batch_size=batch_size, show_progress=False
    )
    sent += result.successful_item_count
    errors.extend(e.error_message for e in result.errors)


pending = []
for row in rows():
    if args.skip_zero_vectors and is_zero(row["embedding"]):
        continue
    pending.append(convert(row)[0])
    if len(pending) == ROWS_PER_CALL:
        send(pending)
        pending = []
if pending:
    send(pending)

deadline = time.monotonic() + args.wait
loaded = count()
while loaded < expected and not errors and time.monotonic() < deadline:
    time.sleep(5)
    loaded = count()

print(json.dumps({
    **report,
    "index_created": created,
    "source_count": expected,
    "id_map": f"{args.from_export}.id_map.jsonl" if id_map else None,
    "sent_this_run": sent,
    "loaded": loaded,
    "errors": errors[:5],
    "pass": not errors and loaded == expected,
}, indent=2))
raise SystemExit(0 if not errors and loaded == expected else 1)
