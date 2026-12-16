# Migrate from Chroma

Move your Chroma collections to one of two places:

| Destination | Good fit | Pinecone account |
| --- | --- | --- |
| [Pinecone](https://docs.pinecone.io), hosted knowledge infrastructure for AI | You use Chroma Cloud, or want a hosted service | Yes |
| Postgres with [pg_pinecone](https://github.com/pinecone-io/pg_pinecone), an open-source extension | You use open-source Chroma and run your own Postgres | No |

Your coding agent reads your repo, recommends one, and asks you to confirm before it does anything.

- With a coding agent that reads skills (Claude Code): install [skill/](skill/) and ask it to migrate your Chroma collections. The skill is now named `pinecone-chroma-migration`. If you installed it as `pinecone-chroma-to-postgres`, remove that copy.
- With any other coding agent: point it at [RUNBOOK.md](RUNBOOK.md).
- By hand: follow [RUNBOOK.md](RUNBOOK.md) for Postgres, or [to-pinecone.md](skill/references/to-pinecone.md) for Pinecone.

## On Chroma Cloud?

Reads stop on Dec 22, 2026. Save a snapshot now, even if you haven't picked a destination. It works for both:

```bash
export CHROMA_CLIENT=cloud CHROMA_TENANT=... CHROMA_DATABASE=... CHROMA_API_KEY=...
uv run --with "chromadb==<your app's version>" skill/scripts/export.py --collection <name> --out <name>
```

Check that it prints `"pass": true`. If it doesn't, the snapshot may be missing rows, so run it again.

## Scripts

| Script | What it does |
| --- | --- |
| `inventory.py` | Lists collections with row count, dimension, metric, and metadata keys. Read only. |
| `export.py` | Saves a collection to `<name>.jsonl.gz` plus a manifest. Read only. |
| `load_pinecone.py` | Checks a snapshot against Pinecone's limits, then loads it into an index. Use `--dry-run` to only check. |
| `validate_pinecone.py` | Runs your real queries on Pinecone and compares them with exact results from the snapshot. Read only. |
| `migrate.py` | Copies a collection, or a snapshot, into a Postgres table. Safe to re-run. |
| `validate.py` | Runs your real queries on Chroma and Postgres, and compares top-10 results and latency. Read only. |
