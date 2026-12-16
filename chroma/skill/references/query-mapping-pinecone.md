# Chroma to Pinecone query mapping

Use this to rewrite the app's Chroma calls when the destination is Pinecone. It uses the Python SDK, version 11, and the index `load_pinecone.py` creates: vectors in `embedding`, text in `document`, and metadata keys as fields.

```python
import os
from pinecone import Pinecone

pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
index = pc.index(name="my-app")

response = index.documents.search(
    namespace="docs",
    top_k=10,
    score_by=[{"type": "dense_vector", "field": "embedding", "values": query_vector}],
    filter={"user_id": {"$eq": 42}},
    include_fields=["document", "user_id"],
)
for match in response.matches:
    print(match.id, match.score, match.document)
```

## Reads

| Chroma | Pinecone |
|---|---|
| `collection.query(query_embeddings=[v], n_results=k)` | `index.documents.search(...)` as above, with `top_k=k`. One query per call. |
| `collection.query(query_texts=[...])` | Embed the text with the **same** embedding model the app uses today, then search as above. |
| `collection.get(ids=[...])` | `index.documents.fetch(namespace=ns, ids=[...])`, up to 1,000 IDs per call |
| `collection.get(where=...)` | `index.documents.fetch(namespace=ns, filter=...)`, following `response.pagination` for more pages. After a bulk load it can return nothing for several minutes, while `search` with the same filter already works. |
| `collection.count()` | `index.namespaces.describe(name=ns).record_count`, which lags behind recent writes |
| `include=["documents", "metadatas"]` | `include_fields=["*"]`, or a list of names. `search` returns only the ID and score unless you ask for more. |

Chroma returns one list per query (`results["ids"][0]`). Pinecone returns matches with the fields on each one. Update every caller that reads the old shape. Numbers come back as floats, so `5` is `5.0`.

## Filters

| Chroma | Pinecone |
|---|---|
| `{"k": x}`, `$eq`, `$gt`, `$gte`, `$lt`, `$lte`, `$in`, `$and`, `$or` | The same |
| `{"k": {"$ne": x}}` and `{"k": {"$nin": [...]}}` | The same operators. Both also return rows that don't have `k`. To leave those out, add `{"k": {"$exists": True}}` with `$and`. |
| `$in` or `$nin` with true and false | Use `$eq` or `$ne`. Pinecone lists only text and numbers for `$in` and `$nin`. |
| `{"k": {"$contains": x}}` on a list | `{"k": {"$in": [x]}}`. If the load used `--lists-as-strings`, `x` must be text too. |
| `{"k": {"$not_contains": x}}` on a list | `{"k": {"$nin": [x]}}`, with `x` as text in the same case |
| `where_document={"$contains": "s"}` | `{"document": {"$match_phrase": "s"}}`, in the same `filter` |
| `where_document={"$not_contains": "s"}` | `{"document": {"$not": {"$match_phrase": "s"}}}`, in the same `filter` |
| `where_document={"$regex": ...}` | No equivalent. Filter in the app, or move the pattern into a metadata field. |

To combine a `where` and a `where_document`, put both in one filter: `{"$and": [{"user_id": {"$eq": 42}}, {"document": {"$match_phrase": "s"}}]}`.

`$contains` and `$match_phrase` are not the same. Chroma matches any substring, with exact case. Pinecone matches whole words in order, ignoring case. `"fund"` finds "refund" in Chroma but not in Pinecone. Show the user each place the app uses it.

Pinecone applies every filter during the search, so a rare match still fills the page. You don't have to choose one filter column, as you do with pg_pinecone.

## Scores

Chroma returns distances, where lower is closer. Pinecone returns scores. Convert any cutoff the app uses:

| Metric | Pinecone score | Chroma cutoff `distance < d` becomes |
|---|---|---|
| cosine | `1 - distance` | `score > 1 - d` |
| ip (dotproduct) | `1 - distance` | `score > 1 - d` |
| l2 (euclidean) | Squared distance, the same as Chroma | `score < d` |

Run one known query and check the numbers before relying on a cutoff.

## Writes

| Chroma | Pinecone |
|---|---|
| `add`, `upsert` | `index.documents.batch_upsert(namespace=ns, documents=[{"_id": id, "embedding": v, "document": text, **metadata}])`. It replaces a row with the same ID, while Chroma's `add` keeps the old one. |
| `update` | `index.documents.update(namespace=ns, documents=[{"_id": id, "key": value}])`. Fields you leave out don't change. |
| `delete(ids=[...])` | `index.documents.delete(namespace=ns, ids=[...])` |
| `delete(where=...)` | `index.documents.delete(namespace=ns, filter=...)`. Text filters such as `$match_phrase` aren't allowed here. |

`batch_upsert` doesn't raise when a batch fails. Check `result.has_errors` after each call. Writes take a moment to show up in searches, so code that writes and then reads right away needs a retry.

Leave out metadata keys with no value, because Pinecone refuses nulls.
