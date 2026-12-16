---
name: pinecone-chroma-migration
description: Migrate vectors from Chroma (open-source or Chroma Cloud) to Pinecone, or to Postgres with pg_pinecone, Pinecone's open-source Postgres extension. Use when the user wants to move off Chroma, is affected by the Chroma Cloud shutdown, or wants their vectors in Pinecone or next to their app data in Postgres. Reads the user's repo to see which Chroma client and database they use, recommends a destination, and asks them to confirm it. Asks for approval before every step that reads or changes data, and the user can stop at any step. For Chroma Cloud, which stops serving reads on Dec 22, 2026, it first offers to save a local snapshot of each collection. Pinecone needs an account and API key. pg_pinecone needs neither.
---

# Migrate from Chroma to Pinecone or pg_pinecone

This skill moves the vectors in the user's Chroma collections to one of two places, checks that search results match, updates the app's code, and switches the app over:

- Pinecone, hosted knowledge infrastructure for AI. It needs a Pinecone account and API key.
- Postgres with pg_pinecone, an open-source extension. Everything runs inside Postgres. You don't need a Pinecone account.

[Pick the destination](#pick-the-destination) first. For Pinecone, follow [references/to-pinecone.md](references/to-pinecone.md). For Postgres, follow Steps 1 to 7 below.

> **Tell the user up front:** "I'll read your code first and suggest where to move your vectors. Then I'll ask before every step that reads or changes your data, and you can stop at any step."

The Postgres path is tested with pg_pinecone 0.15.0 on PostgreSQL 17 and 18, with chromadb 0.6 and 1.x.

## Pick the destination

Do this before anything else. It only reads the user's code. Never print a connection string or key you find. Report the host name only.

### What to look for

| Question | Where to look |
|---|---|
| Which Chroma? | `CloudClient` is Chroma Cloud. `PersistentClient`, `EphemeralClient`, and `HttpClient` are open source. An `HttpClient` pointed at `api.trychroma.com` is Chroma Cloud. |
| Does the app use Postgres? | Drivers and ORMs in the dependency files (`psycopg`, `asyncpg`, `sqlalchemy`, `pg`, `prisma`, `drizzle-orm`), a `postgres` image in a compose file, or a `postgresql://` URL in the config |
| Who runs that Postgres? | The host in the URL. `localhost`, a compose service, or the user's own server can install extensions. Managed hosts such as RDS, Cloud SQL, Supabase, and Neon usually only allow extensions from their own list. |
| Does it use Pinecone already? | The `pinecone` package or `PINECONE_API_KEY` in the config |

### What to recommend

Use the first row that matches:

| What you found | Recommend | Why |
|---|---|---|
| The app already uses Pinecone | Pinecone | The account and client are already there |
| Chroma Cloud | Pinecone | They use a hosted service today, so there is no new server to run |
| Open-source Chroma, and a Postgres server they can install extensions on | Postgres with pg_pinecone | Vectors sit next to their app data, with no new service |
| Open-source Chroma, and Postgres on a managed host | Ask | pg_pinecone needs a host that allows it. If theirs doesn't, the choice is Pinecone or a separate Postgres server. |
| Open-source Chroma, no Postgres | Ask | Pinecone if they want it hosted, pg_pinecone if they want to run it themselves |

Two facts override the table:

- A collection has more than 2,038 dimensions: pg_pinecone's native index can't hold it. Recommend Pinecone. The code may not show the dimension, so check it again when `inventory.json` exists, and come back to this choice if it's over.
- The data must stay on the user's own servers: recommend pg_pinecone.

### Confirm with the user

Tell them what you found, what you recommend, and why, in two or three sentences. Where the table says to ask, don't recommend one. Explain the difference and ask which they prefer. Say what the code can't tell you: whether they can install Postgres extensions, and whether they'd rather have it hosted. Say that Pinecone stores their vectors, text, and metadata in Pinecone's cloud, and link to https://www.pinecone.io/pricing/ for cost.

Choices: **Pinecone** / **Postgres with pg_pinecone** / **Exit**. On Chroma Cloud, add **Save a snapshot first, decide later**, because the snapshot is the same for both. For that choice, do Steps 1 and 2 of [references/to-pinecone.md](references/to-pinecone.md) without its dry run, then ask again.

Stop and wait for the answer. The user decides, even against the recommendation.

## Chroma Cloud: read this first

If the app uses `CloudClient`, Chroma Cloud is shutting down. Writes stopped on Dec 7, 2026, and reads stop on Dec 22, 2026. After Dec 22 the data can't be read at all. This changes the Postgres steps below. The Pinecone steps already allow for it.

- Before Step 2, offer to run `scripts/export.py` for every collection (APPROVAL). It reads Chroma Cloud and writes `<collection>.jsonl.gz` and `<collection>.manifest.json` to the current folder. Nothing in Chroma changes. If today is Dec 21 or later, say plainly that this is urgent. `export.py` fails if the snapshot is missing a row or the row count changed while it ran. If it fails, run it again before you go on.
- In Step 4, copy from the snapshot: run `migrate.py --from-export <collection>` instead of `--collection`. It doesn't need Chroma at all.
- Skip Step 6. The data can't change any more, so the trial copy is the final copy and no write pause is needed.
- Run the Step 4d check before Dec 22 if you can. `validate.py` queries Chroma Cloud, so its comparison only works while reads do. After that, check that `loaded` equals `exported` in the manifest, run the index check, and measure Postgres latency alone with `validate.py --no-chroma --queries queries_<collection>.jsonl`.
- After Dec 22 there is no going back to Chroma Cloud. Where a step below says to stay on Chroma or keep the Chroma data, the snapshot files are what the user keeps. Tell them this before Step 7.
- A snapshot takes about 9 bytes per dimension per row, about 13 GB per million 1,536-dimension rows. Check free disk space first.
- The scripts read 100 rows at a time from Chroma Cloud. If a read fails with a quota or size error, lower `--batch-size`.

## Rules

1. Ask before every step marked APPROVAL. At each one, tell the user in plain words what you will run, what it reads, what it changes, and how to undo it. Then offer: **Approve** (run it), **Change** (adjust, then ask again), or **Exit** (stop).
2. **If the user chooses Exit, or says stop at any time:** finish the command that is running, run nothing else, and give the [exit summary](#exit-summary).
3. **Never** pause writes, edit app code, deploy, or delete anything without approval.
4. Never write to Chroma. Run the scripts with the same chromadb version the app uses. A newer chromadb can upgrade an older Chroma folder on disk when it opens it, and that is a write.
5. **Never** drop or change a table you did not create in this session.
6. Keep a log of every command you run and its result.
7. Use simple words. Define a term the first time you use it, using [Terms](#terms).

The steps from here on are for Postgres with pg_pinecone.

## Step 1: Explain the plan and ask to start (APPROVAL)

Run nothing before this approval. Tell the user:

- What this does: copies their Chroma vectors into Postgres, checks the copy, helps update their code, and switches the app over.
- The six approvals they will see: start, set up Postgres, trial copy, code changes, pause writes for the final copy, and switch over. For Chroma Cloud: a snapshot first, and no write pause or final copy (see [Chroma Cloud](#chroma-cloud-read-this-first)).
- What Step 2 does. It only reads: it searches their code for how they use Chroma, lists their Chroma collections, reads up to 1,000 rows from each, and checks their Postgres or Docker setup. It writes `inventory.json` to the current folder. Nothing in Chroma or Postgres changes.

Choices: **Approve** (run the read-only checks) / **Exit**.

## Step 2: Check prerequisites (read only)

### 2a. Find the inputs

Search the code. Ask the user for anything you can't find.

| Input | How to find it |
|---|---|
| Chroma client type | Search for `PersistentClient`, `HttpClient`, or `CloudClient` |
| Chroma location | Path for `PersistentClient`; host and port for `HttpClient`; tenant, database and API key for `CloudClient` |
| chromadb version | The app's lockfile, `requirements.txt` or `pyproject.toml` |
| Embedding model | The embedding function in the code, or `embedding_function` in `inventory.json` after Step 2b. If the code never names one, it's usually Chroma's default, `all-MiniLM-L6-v2` with 384 dimensions. Confirm it with the user. |
| Filter key per collection | The metadata key the code most often matches by equality in `where=` (`{"key": value}` or `$eq`). Often a tenant or user ID. Only equality uses the filter column. |
| Target Postgres | Ask: a new local Docker container, or an existing server |
| Postgres connection string | Ask, or use `postgresql://postgres:secret@localhost:5432/app` for Docker |

### 2b. Run the checks

The scripts are in this skill's `scripts/` folder. They declare their own dependencies, so `uv run` needs no setup. Set the environment for every script run:

```bash
export CHROMA_CLIENT=persistent        # persistent | http | cloud
export CHROMA_PATH=./chroma            # persistent only
# export CHROMA_HOST=localhost CHROMA_PORT=8000                        # http only
# export CHROMA_TENANT=... CHROMA_DATABASE=... CHROMA_API_KEY=...      # cloud only
export PG_DSN=postgresql://postgres:secret@localhost:5432/app
export SCRIPTS=<absolute path to the scripts folder>
```

Run the scripts from the app's folder by their absolute path. With a wrong path, `uv run` falls back to the app's own project and creates `.venv/` and `uv.lock` in it.

Then run:

```bash
uv run --with "chromadb==<app's version>" "$SCRIPTS/inventory.py" > inventory.json
```

For an existing Postgres server, connect with `psql` and run only the read-only queries below.

| # | Check | How | Pass | Fix to tell the user |
|---|---|---|---|---|
| 1 | uv installed | `uv --version` | Prints a version | Install uv: https://docs.astral.sh/uv/getting-started/installation/ |
| 2 | chromadb version known | Step 2a | Found | Ask the user. If unknown, offer to copy the Chroma folder and point `CHROMA_PATH` at the copy, so the original can't change. |
| 3 | Chroma reachable | `inventory.py` runs | Lists collections | Check the Chroma path, host, or Cloud credentials. If `CHROMA_HOST` is a compose service name, use `localhost` and its published port. If it publishes none, ask the user to publish one. |
| 4 | Vectors stored | `has_embeddings` in `inventory.json` | `true` | The collection has no vectors to copy. It would need re-embedding first. |
| 5 | Dimension | `dimension` in `inventory.json` | 2,038 or less | Over 2,038, the native engine can't index it. See [Dimension rules](#dimension-rules). |
| 6a | Docker (Docker path) | `docker info` | Runs | Install or start Docker |
| 6b | Port free (Docker path) | `psql postgresql://localhost:5432 -c ''` fails to connect | Nothing on 5432 | Not a blocker: use another port, for example `-p 5433:5432`, in Step 3c and `PG_DSN` |
| 6c | Postgres version (existing server) | `SHOW server_version_num;` | 170000 or higher | Upgrade to PostgreSQL 17 or 18 |
| 6d | Superuser (existing server) | `SELECT rolsuper FROM pg_roles WHERE rolname = current_user;` | `true` | Use a superuser account. Managed hosts that don't allow your own extensions can't run pg_pinecone. Try it in Docker, and use a host from the pg_pinecone README's Deploy section (Railway or Render) for production, or go back and pick Pinecone. |
| 6e | Extensions available (existing server or compose service) | `SELECT name FROM pg_available_extensions WHERE name IN ('vector', 'pg_pinecone');` | Both listed | Install pg_pinecone on the server first: https://github.com/pinecone-io/pg_pinecone#quickstart. For a compose service on the stock `postgres` image, propose changing the image to `pineconeteam/pg_pinecone:0.15.0-pg17` or `-pg18`, matching its major version. Back up the database first, and ask before changing the file. |

### 2c. Report the results

Show the checks as a table with ✅ or ❌, then one of:

- **All passed:** "Ready to continue." Go to Step 3.
- **Something failed:** "Blocked by: <check>. To fix: <fix>." Don't fix it yourself if that changes the user's system. Offer: **Check again** / **Exit**.

## Step 3: Approve the plan and set up Postgres (APPROVAL)

### 3a. Build the plan

For each collection, pick a filter column from `metadata_keys`:

- All `int` values: type `bigint`.
- All `str` values: type `text`.
- Mixed `int` and `str`: ask the user.
- `float` or `bool`: can't be a filter column. It stays in `metadata` only.
- The code never filters: no filter column.

If `present_in` is lower than `sample_size`, some rows lack the key. Those rows never match a filter. Tell the user how many.

Table names use lowercase letters, digits, and `_`. Replace other characters in the collection name with `_`. Name the filter column the same as the filter key.

If `metric` is `l2`, tell the user and confirm it's intended. It's Chroma's default, and chromadb 1.x records it as `configuration` even when the app never set one.

### 3b. Ask for approval

Show:

| Collection | Rows | Dim | Metric | Table | Filter column (type) | Rows missing the filter key |
|---|---|---|---|---|---|---|
| docs | 52,310 | 384 | cosine | docs | user_id (bigint) | 0 |

Then say what will change:

- **Docker path:** starts a container named `pg_pinecone` on port 5432 (or the port from check 6b) and creates the database `app`. Undo: `docker rm -f pg_pinecone`.
- **Existing server:** enables the `vector` and `pg_pinecone` extensions in the target database. Undo: `DROP EXTENSION pg_pinecone; DROP EXTENSION vector;` (only if nothing else uses them).
- **Both:** creates one empty table per collection. Undo: `DROP TABLE <table>;`.
- Chroma does not change, and writes are not paused yet.

Choices: **Approve** / **Change** (a different filter column, skip a collection) / **Exit**.

### 3c. Run it

Docker path:

```bash
PORT=5432   # or the port from check 6b
docker run -d --name pg_pinecone -p $PORT:5432 \
  -e POSTGRES_PASSWORD=secret \
  pineconeteam/pg_pinecone:0.15.0-pg17 \
  -c shared_preload_libraries=pg_pinecone
for i in $(seq 60); do psql postgresql://postgres:secret@localhost:$PORT -c '' 2>/dev/null && break; sleep 1; done
psql postgresql://postgres:secret@localhost:$PORT -c "CREATE DATABASE app;" &&
  export PG_DSN=postgresql://postgres:secret@localhost:$PORT/app
```

Use the tag `0.15.0-pg18` for PostgreSQL 18.

Both paths, in the target database:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_pinecone;

CREATE TABLE <table> (
  id         text PRIMARY KEY,
  embedding  vector(<dimension>) STORAGE PLAIN NOT NULL,   -- see Dimension rules
  document   text,
  metadata   jsonb NOT NULL DEFAULT '{}',
  <filter_key> <bigint|text>                               -- omit if no filter column
);
```

Don't create the index yet. An index built on an empty table stays a flat scan.

## Step 4: Trial copy, index, and check (APPROVAL)

### 4a. Ask for approval

Tell the user:

- This reads every row of the approved collections and writes copies into the new tables.
- Chroma does not change. Writes are not paused, so this copy may be slightly out of date. Step 6 makes the final copy.
- It also builds the index and compares search results between Chroma and Postgres.
- Rough time, from the row counts.
- Undo: `DROP TABLE <table>;`

Choices: **Approve** / **Approve one collection first** / **Exit**.

### 4b. Copy

```bash
uv run --with "chromadb==<version>" "$SCRIPTS/migrate.py" \
  --collection <collection> --table <table> --filter-key <key> --filter-type <bigint|text>
```

Leave out `--filter-key` and `--filter-type` if there is no filter column. If the script fails partway, run it again. It skips rows already copied.

| Check | Pass | If it fails |
|---|---|---|
| `loaded` vs `source_count` | Equal, or close (writes are still on) | Run once more. If still far apart, stop and report. |
| `filter_unconverted` | 0 | Show the user `filter_unconverted_examples`. Those rows got NULL in the filter column. |

### 4c. Index

```sql
SELECT pinecone.create_index(
  '<table>',
  'embedding',
  metric        => '<l2|cosine|ip>',
  filter_column => '<filter_key>'   -- omit if no filter column
);
ANALYZE <table>;
```

### 4d. Check

Run the check the user deploys on with the queries their app actually sends, not random stored vectors. Collect 20 to 100 typical query texts: from the app's logs if it keeps them, from its tests or fixtures, or by asking the user. Embed each one with the app's own embedding function, the same one it passes to Chroma (if Chroma's default embedding function fails with `no attribute 'enable_truncation'`, add `--with "tokenizers<1"`), and write `queries_<collection>.jsonl` with one line per query:

```json
{"text": "refund policy for annual plans", "embedding": [0.012, -0.044, ...]}
```

Show the user the query texts and ask if they are representative. If you can't build the file, run the check without `--queries`, and tell the user it used random stored vectors instead.

```bash
uv run --with "chromadb==<version>" "$SCRIPTS/validate.py" \
  --collection <collection> --table <table> --metric <l2|cosine|ip> --queries queries_<collection>.jsonl
```

Pass: `mean_overlap` of 0.9 or higher. Show the user `lowest_overlap`, the five queries that matched least.

If the table has a filter column, run the check again with `--filter-key <key> --filter-type <bigint|text> --filter-value <a common value>`. Same pass bar.

With normalized embeddings, which most models produce, l2, cosine and ip rank results the same, so a high overlap doesn't confirm the metric. Take the metric from `inventory.json`.

Also show `latency_postgres` and `latency_chroma` (p50 and p95 in milliseconds). Both are measured from where the script runs, so a remote Chroma Cloud against a local Postgres isn't a like-for-like comparison. If the user has a latency budget, pass it as `--max-p95-ms <ms>`. For numbers that predict production, run the check from where the app runs.

Then check that queries use the index. Use the operator for the metric: `<->` for l2, `<=>` for cosine, `<#>` for ip.

```sql
SET enable_seqscan = off;
EXPLAIN (COSTS OFF)
SELECT id FROM <table>
ORDER BY embedding <operator> (SELECT embedding FROM <table> ORDER BY id LIMIT 1)
LIMIT 10;
```

Pass: `Index Scan using <table>_embedding_pinecone_idx`. A `Seq Scan` means the operator doesn't match the index metric.

Under 10,000 rows the index is a flat scan, which is expected and still returns exact results.

Show the user the results for each collection before going on.

## Step 5: Update the application code (APPROVAL)

Find every Chroma call in the code and write the Postgres version, using [references/query-mapping.md](references/query-mapping.md). Don't save the changes yet.

Show the user:

- The diff.
- Conditions on keys other than the filter column. They run after the search, so a rare match can return fewer rows than `LIMIT`. Fixes: make that key the filter column, or `SET pinecone.max_scan_tuples = 100000;` (default 20,000).
- Chroma features with no mapping, and a proposed fix for each.

Choices: **Approve** (save the changes; don't commit or deploy) / **Change** / **Exit**.

If approved, save the changes and run the project's tests against the trial data, if it has tests.

## Step 6: Pause writes and make the final copy (APPROVAL)

### 6a. Ask for approval

Tell the user:

- They need to pause all writes to the collections being moved, and keep them paused until Step 7. You can't do this for them unless they ask.
- You'll drop the trial tables and copy again from scratch, because re-running the copy doesn't pick up rows changed or deleted since the trial.
- Rough time. Writes stay paused about that long.
- Undo: resume writes to Chroma. Nothing in Chroma changes.

Choices: **Approve** (writes are paused) / **Exit**.

### 6b. Run it

For each collection, run `DROP TABLE <table>;` (only tables created in Step 3), then repeat the `CREATE TABLE` from 3c, then 4b, 4c, and 4d.

Extra check: `loaded` must equal `source_count` exactly. Writes are paused, so any difference is an error. Stop and report it.

## Step 7: Switch over (APPROVAL)

Show the final row counts, overlap scores (and whether they came from real queries), Postgres latency and index checks for each collection. Tell the user:

- The local Docker container is for trying the migration. For production, run these steps against the Postgres server the deployed app uses.
- Deploying the code from Step 5 sends reads and writes to Postgres. Then they resume writes.
- Keep the Chroma data until they trust the new setup.
- Chroma won't get writes made after the switch. To roll back cleanly, they need to write to both for a while, or copy changed rows back into Chroma first.

Choices: **Approve** (they deploy, or you deploy if they ask) / **Exit** (stay on Chroma and resume writes).

## Stop conditions

Stop, say what happened, and offer **Check again** / **Exit** if:

- A Step 2 check fails.
- The filter key has mixed types and the user hasn't picked one.
- `mean_overlap` is below 0.9 after confirming the metric matches.
- The index check shows `Seq Scan` after fixing the operator.
- In Step 6, `loaded` doesn't equal `source_count`.
- Any command fails twice with the same error.

## Exit summary

When the user exits, at any step:

1. **If writes are paused, say this first:** resume writes to Chroma.
2. Steps finished.
3. What changed: containers, databases, extensions, tables, files, and code.
4. Undo commands for each change. Don't run them unless asked.
5. Where to pick up later.

## Final report

After Step 7:

```
Migration report
- Postgres: <docker | existing server>, version <n>, pg_pinecone <version>
- Collections:
  | Collection | Table | Rows (Chroma / Postgres) | Dim | Metric | Filter column | Overlap | Index check |
- Code changes: <files changed>
- Switch-over: <done / not done>
- Open issues: <anything flagged and not fixed>
- Rollback: Chroma data kept at <location>. Writes after the switch are only in Postgres.
```

## Dimension rules

| Dimension | What to do |
|---|---|
| 1,998 or less | Use `STORAGE PLAIN`. It keeps each vector in its row, so search doesn't need an extra read per candidate. |
| 1,999 to 2,038 | Leave out `STORAGE PLAIN`. A full row would not fit in one 8 KB page. The index still works. |
| Over 2,038 | Stop. The native engine refuses it. pg_pinecone's remote engine supports up to 20,000, but it needs a Pinecone API key. Offer [Pinecone](references/to-pinecone.md) instead. |

## Terms

| Term | Meaning |
|---|---|
| Collection | A Chroma set of vectors. Becomes one Postgres table. |
| Metric | How distance is measured: `l2`, `cosine` or `ip` (inner product). Must match between Chroma and Postgres. |
| Operator | The SQL symbol for a metric: `<->` for l2, `<=>` for cosine, `<#>` for ip. |
| Filter column | The one column pg_pinecone filters on during the search. Other conditions run after the search. |
| Native engine | pg_pinecone's default index. Runs inside Postgres, with no API key. |
| Flat scan | An exact search that checks every row. Indexes built on fewer than 10,000 rows use one until rebuilt with `REINDEX`. |
| Overlap | Share of the top 10 results that Chroma and Postgres have in common for the same query. |

## Learn more

- pg_pinecone repo, quickstart, and SQL reference: https://github.com/pinecone-io/pg_pinecone
