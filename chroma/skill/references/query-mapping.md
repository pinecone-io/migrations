# Chroma to Postgres query mapping

Use this to rewrite the app's Chroma calls in Step 5. `t` is the table, `<op>` is the operator for the collection's metric: `<->` for l2, `<=>` for cosine, `<#>` for ip.

## Reads

| Chroma | Postgres |
|---|---|
| `collection.query(query_embeddings=[v], n_results=k)` | `SELECT id, document, metadata FROM t ORDER BY embedding <op> %s LIMIT k` |
| `collection.query(query_texts=[...])` | Embed the text with the **same** embedding function the app uses today, then query as above. |
| `where={"<filter_key>": x}` | `WHERE <filter_key> = %s` (applied during the search) |
| `where={"k": x}` on any other key | `WHERE metadata->>'k' = %s` (applied after the search) |
| `where={"k": {"$ne": x}}` | `WHERE metadata->>'k' <> %s` |
| `where={"k": {"$gt": n}}` (also `$gte`, `$lt`, `$lte`) | `WHERE (metadata->>'k')::numeric > %s` |
| `where={"k": {"$in": [...]}}` | `WHERE metadata->>'k' = ANY(%s)` |
| `where={"k": {"$nin": [...]}}` | `WHERE NOT (metadata->>'k' = ANY(%s))` |
| `where={"$and": [...]}` / `{"$or": [...]}` | `AND` / `OR` |
| `where_document={"$contains": "s"}` | `WHERE document LIKE '%' || %s || '%'` (case-sensitive, like Chroma) |
| `where_document={"$not_contains": "s"}` | `WHERE document NOT LIKE '%' || %s || '%'` |
| `collection.get(ids=[...])` | `SELECT id, document, metadata FROM t WHERE id = ANY(%s)` |
| `collection.get(where=...)` | `SELECT id, document, metadata FROM t WHERE ...` |
| `collection.count()` | `SELECT count(*) FROM t` |
| `include=["distances"]` | Add `embedding <op> %s AS distance` to the `SELECT` list |
| Distance cutoff with `l2` | Use the square root of the Chroma cutoff. Chroma returns squared l2; pgvector doesn't. |

`$eq` with a number compares text: `metadata->>'k' = '5'`. To compare as numbers, cast: `(metadata->>'k')::numeric = 5`.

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
