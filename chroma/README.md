# Chroma to Postgres with pg_pinecone

Move your Chroma collections into Postgres tables indexed by pg_pinecone, Pinecone's open-source Postgres extension. No Pinecone account or API key needed.

- **With a coding agent that reads skills (Claude Code):** install [skill/](skill/) and ask it to migrate your Chroma collections.
- **With any other coding agent:** point it at [RUNBOOK.md](RUNBOOK.md).
- **By hand:** follow [RUNBOOK.md](RUNBOOK.md) yourself.

**On Chroma Cloud?** Reads stop on Dec 22, 2026. Save a snapshot now, even if you aren't ready to migrate:

```bash
export CHROMA_CLIENT=cloud CHROMA_TENANT=... CHROMA_DATABASE=... CHROMA_API_KEY=...
uv run --with "chromadb==<your app's version>" skill/scripts/export.py --collection <name> --out <name>
```

| Script | What it does |
| --- | --- |
| `inventory.py` | Lists collections with row count, dimension, metric and metadata keys. Read only. |
| `export.py` | Saves a collection to `<name>.jsonl.gz` plus a manifest. Read only. |
| `migrate.py` | Copies a collection, or a snapshot, into a Postgres table. Safe to re-run. |
| `validate.py` | Replays your real queries against Chroma and Postgres, and compares top-10 results and latency. Read only. |
