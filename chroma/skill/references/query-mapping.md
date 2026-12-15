# Chroma to Postgres query mapping

Use this to rewrite the app's Chroma calls in Step 5. `t` is the table, `<op>` is the operator for the collection's metric: `<->` for l2, `<=>` for cosine, `<#>` for ip.

## Reads

| Chroma | Postgres |
|---|---|
| `collection.query(query_embeddings=[v], n_results=k)` | `SELECT id, document, metadata FROM t ORDER BY embedding <op> %s LIMIT k` |
| `collection.query(query_texts=[...])` | Embed the text with the **same** embedding function the app uses today, then query as above. |
| `where={"<filter_key>": x}` | `WHERE <filter_key> = %s` (applied during the search) |
| `where={"k": x}` on any other key | `WHERE metadata @> %s` with `Jsonb({"k": x})` (applied after the search) |
| `where={"k": {"$ne": x}}` | `WHERE NOT metadata @> %s` with `Jsonb({"k": x})` (keeps rows without `k`, like Chroma) |
| `where={"k": {"$gt": n}}` (also `$gte`, `$lt`, `$lte`) | `WHERE jsonb_path_exists(metadata, 'strict $.k ? (@ > $v)', jsonb_build_object('v', %s::numeric), true)` |
| `where={"k": {"$in": [...]}}` | `WHERE metadata->'k' = ANY(%s)` with `[Jsonb(v) for v in values]` |
| `where={"k": {"$nin": [...]}}` | `WHERE NOT coalesce(metadata->'k' = ANY(%s), false)` with `[Jsonb(v) for v in values]` (keeps rows without `k`) |
| `where={"$and": [...]}` / `{"$or": [...]}` | `AND` / `OR` |
| `where_document={"$contains": "s"}` | `WHERE strpos(document, %s) > 0` (literal and case-sensitive, like Chroma) |
| `where_document={"$not_contains": "s"}` | `WHERE strpos(coalesce(document, ''), %s) = 0` (keeps rows with no document, like Chroma) |
| `collection.get(ids=[...])` | `SELECT id, document, metadata FROM t WHERE id = ANY(%s)` |
| `collection.get(where=...)` | `SELECT id, document, metadata FROM t WHERE ...` |
| `collection.count()` | `SELECT count(*) FROM t` |
| `include=["distances"]` | Add the distance in Chroma's units to the `SELECT` list: `(embedding <-> %s)^2` for l2 (Chroma's l2 is squared), `embedding <=> %s` for cosine, `1 + (embedding <#> %s)` for ip (Chroma's ip is `1 - dot`, pgvector's `<#>` is `-dot`) |
| Distance cutoff | Compare the Chroma cutoff with the distance in Chroma's units above |

Chroma returns one list per query (`results["ids"][0]`); Postgres returns rows. Update every caller that reads the old shape.

Metadata comparisons keep Chroma's types: `5`, `"5"` and `true` are different values, and a range skips values that aren't numbers. `Jsonb` is `psycopg.types.json.Jsonb`. In a jsonpath, quote a key that isn't a plain identifier: `'strict $."my-key" ? (@ > $v)'`. `strict` keeps a range from matching inside an array, and `true` (silent) skips rows without the key.

One known difference: Chroma 1.x truncates a fractional operand when the stored value is an integer, so `{"k": 1.4}` also matches a stored `1`. Postgres compares exactly. It matters only if the app compares integer keys with fractional values.

## Writes

| Chroma | Postgres |
|---|---|
| `add` | `INSERT INTO t (id, embedding, document, metadata, <filter_key>) VALUES (...)` |
| `upsert` | Same `INSERT`, plus `ON CONFLICT (id) DO UPDATE SET embedding = EXCLUDED.embedding, document = EXCLUDED.document, metadata = EXCLUDED.metadata, <filter_key> = EXCLUDED.<filter_key>` |
| `update` | `UPDATE t SET ... WHERE id = %s` |
| `delete(ids=[...])` | `DELETE FROM t WHERE id = ANY(%s)` |
| `delete(where=...)` | `DELETE FROM t WHERE ...` |

When a write sets metadata, also set the filter column from the same key, so the two stay in step.

## Python

```python
import numpy as np
import psycopg
from pgvector.psycopg import register_vector

with psycopg.connect(dsn) as conn:
    register_vector(conn)
    rows = conn.execute(
        "SELECT id, document FROM docs WHERE user_id = %s ORDER BY embedding <=> %s LIMIT 10",
        (42, np.asarray(query_vector, dtype=np.float32)),
    ).fetchall()
```

Call `register_vector(conn)` on every connection, and pass vectors as `numpy.float32` arrays.

## Keyword search

For keyword search instead of substring matching, use Postgres full-text search through `pinecone.search_docs()` with the local engine. It needs no API key:

```sql
SELECT d.id, s.score
FROM pinecone.search_docs('docs', 'refund policy', field => 'document', engine => 'local', k => 10) s
JOIN docs d ON d.id = s.id
ORDER BY s.rank;
```
