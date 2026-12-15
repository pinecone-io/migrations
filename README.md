# Migrate to Pinecone

Guides, agent skills, and scripts for moving vector data into Pinecone products from other databases. Each source database has its own folder.

| Source | Target | Folder |
| --- | --- | --- |
| Chroma (Cloud and open source) | [Pinecone](https://docs.pinecone.io), or Postgres with [pg_pinecone](https://github.com/pinecone-io/pg_pinecone) | [chroma/](chroma/) |

## What's in a folder

- `skill/`: an agent skill (`SKILL.md`) with its scripts and references. Install it in Claude Code, or any agent that reads skills.
- `RUNBOOK.md`: the same steps as a plain markdown file, for agents that don't use skills, or for doing it by hand.

Every runbook checks prerequisites first, asks before each step that reads or changes data, and never writes to the source database.

## Chroma Cloud users

Chroma Cloud stopped accepting writes on Dec 7, 2026 and stops serving reads on Dec 22, 2026. Start with `chroma/skill/scripts/export.py` to save a local snapshot of each collection before then. The snapshot works for both destinations. See [chroma/RUNBOOK.md](chroma/RUNBOOK.md).
