# Migrate from Chroma to Pinecone

Follow these steps after the user picks Pinecone in [Pick the destination](../SKILL.md#pick-the-destination). The [Rules](../SKILL.md#rules) apply here too: ask at every APPROVAL step, never write to Chroma, and never change an index or namespace you didn't create in this session.

Each Chroma collection becomes one namespace in a Pinecone document index. Collections can share an index if their vectors have equal length and they use one metric. The vector goes in a field named `embedding`, the Chroma document in a full-text field named `document`, and each metadata key becomes a metadata field.

Everything loads from local snapshot files, so only Step 2 needs Chroma.

## Step 1: Explain the plan and ask to start (APPROVAL)

Run nothing before this approval. Tell the user:

- What this does: saves their Chroma collections to local files, loads them into Pinecone, checks search results, helps update their code, and switches the app over.
- The approvals they will see: start, load into Pinecone, code changes, and switch over. Open-source Chroma adds one more, to pause writes for the final copy.
- What Step 2 does: it reads every row of every collection they choose and writes files to the current folder. Nothing in Chroma changes, and nothing is sent to Pinecone.

Choices: **Approve** / **Exit**.

## Step 2: Save and check a snapshot

Set the environment from [Step 2b of the skill](../SKILL.md#2b-run-the-checks), without `PG_DSN`. Check that `uv --version` runs and that you know the app's chromadb version.

List the collections:

```bash
uv run --with "chromadb==<version>" "$SCRIPTS/inventory.py" > inventory.json
```

Any collection with `has_embeddings` false has no vectors to copy, and needs re-embedding first. If `metric` is `l2`, confirm it with the user, because it's Chroma's default.

A snapshot takes about 9 bytes per dimension per row. Check free disk space, then run this for each collection:

```bash
uv run --with "chromadb==<version>" "$SCRIPTS/export.py" --collection <collection> --out <collection>
```

Pass: `pass` is `true`, so every ID was saved once and the row count didn't change during the export. If it fails, run it again. If the app is still writing to open-source Chroma, add `--allow-changes` for this trial copy. Never use that flag for Chroma Cloud or for the final copy in Step 6.

On Chroma Cloud, stop here if the user isn't ready to load. The files are all they need after Dec 22.

Then check the rows against Pinecone's limits. This needs no account and sends nothing:

```bash
uv run "$SCRIPTS/load_pinecone.py" --from-export <collection> --dry-run
```

Each entry in `problems` blocks the load. Show the user the problem, the row count, and the example IDs, and agree on a fix:

| Problem | Fix |
|---|---|
| A metadata key starts with `_` or `$`, or clashes with `embedding` or `document` | `--rename OLD=NEW`. Use the new name in the app's code too. |
| Integers over 2^53 | `--ints-as-strings <key>`. Filters on that key then compare text, so range filters stop working. |
| A list of non-text values | `--lists-as-strings`. Filters on that key then compare text. |
| A document over 100 KB or 10,000 words, or with a word over 1,024 bytes (text without spaces, such as Chinese or Japanese, can count as one word) | Split it into chunks and re-embed them, or use `--omit-long-text` to load the row without its text. The word count is an estimate, so a document near the limit can still be refused during the load. |
| Metadata over 40 KB | Ask the user. Usually one large field belongs in another store. |
| An ID that isn't ASCII, or is over 512 characters | `--remap-ids` gives the row a new ID, keeps the old one in a `chroma_id` field, and saves both in `<collection>.id_map.jsonl` during the load. The app has to use the new ID everywhere, so ask the user first. |
| A vector that is all zeros | Re-embed the row, or use `--skip-zero-vectors` to leave it out. Tell the user how many rows that drops. |

Run the dry run again with the agreed flags until it passes. Use the same flags in Step 3.

## Step 3: Load into Pinecone (APPROVAL)

Ask the user to create an account at https://app.pinecone.io if they don't have one, and an API key. They set `PINECONE_API_KEY` in their own shell or secret store. Never ask them to paste it in chat, and never write it to a file that git tracks.

Pick a plan with them. On the Starter plan, a project can have 5 indexes, storage is limited to 2 GB for the organization, and indexes must be in AWS `us-east-1`. To stay under the index limit, put collections in one index if their vectors have equal length and they use one metric. Current limits: https://docs.pinecone.io/reference/api/database-limits/object-limits

Show the plan:

| Collection | Rows | Dim | Metric | Index | Namespace | Region |
|---|---|---|---|---|---|---|
| docs | 52,310 | 1,536 | cosine | my-app | docs | aws us-east-1 |

Then say what will change:

- It creates the index, or reuses one whose fields, dimension, and metric match, and loads the rows. It stops if the namespace already has rows. Vectors, text, and metadata are sent to Pinecone's cloud. This can cost money on a paid plan: https://www.pinecone.io/pricing/
- Pick the region closest to the app. It can't be changed later, and neither can the dimension or metric.
- Chroma does not change.
- Undo: delete the index in the Pinecone console.

Choices: **Approve** / **Approve one collection first** / **Change** / **Exit**.

```bash
uv run "$SCRIPTS/load_pinecone.py" --from-export <collection> \
  --index <index> --create --cloud <aws|gcp|azure> --region <region>
```

Pass: `pass` is `true`, so `loaded` equals `source_count`. Pinecone counts new rows with a delay, and the script waits up to 5 minutes for it. If only the count is behind, run it again with `--resume`. If `errors` isn't empty, show the user the errors and stop.

## Step 4: Check the results

Find the embedding model in the code, or in `embedding_function` in `inventory.json`, and confirm it with the user. Build `queries_<collection>.jsonl` from the app's real queries, as in [Step 4d of the skill](../SKILL.md#4d-check). Then run:

```bash
uv run "$SCRIPTS/validate_pinecone.py" --from-export <collection> \
  --index <index> --queries queries_<collection>.jsonl
```

The script works out the exact top 10 from the snapshot and compares Pinecone's results with it. It reads only the snapshot and Pinecone, so it works after Dec 22. Pass: `mean_overlap` of 0.9 or higher, and `pinecone_count` equal to `source_count`.

If the app filters, run it again with a filter it uses: `--filter-key user_id --filter-value 42`, or `--filter-value '"acme"'` for text. If Step 2 used `--rename` or `--ints-as-strings` on that key, skip this check and test the filter from the app instead, because the snapshot holds the old name and type.

Show the user `lowest_overlap` and the latency. If they have a latency budget, add `--max-p95-ms <ms>`. Run it from where the app runs for numbers that predict production.

## Step 5: Update the application code (APPROVAL)

Find every Chroma call in the code and write the Pinecone version, using [query-mapping-pinecone.md](query-mapping-pinecone.md). Don't save the changes yet. Show the user:

- The diff.
- Each filter or document search that behaves differently in Pinecone, and a proposed fix.
- The embedding code. Chroma embeds text for the app when it uses `query_texts` or adds documents without vectors. The new code has to call the same embedding model itself.

Choices: **Approve** (save the changes; don't commit or deploy) / **Change** / **Exit**.

If approved, save the changes and run the project's tests. For each kind of filter the app uses, compare one real result with what Chroma returned, or with the snapshot.

## Step 6: Final copy, open-source Chroma only (APPROVAL)

Skip this for Chroma Cloud, because its data can't change any more.

Ask the user to pause writes to the collections, and keep them paused until Step 7. Then run `export.py` again without `--allow-changes`, load into a new namespace with `--namespace <collection>-final`, and repeat Step 4 with the same `--namespace`. A new namespace matters: loading over the old one would keep rows that were deleted from Chroma since the first copy. Update the namespace in the app's code. After Step 7, offer to delete the trial namespace: `index.namespaces.delete(name="<collection>")`.

Undo: resume writes to Chroma.

## Step 7: Switch over (APPROVAL)

Show the final row counts, overlap, whether it came from real queries, and latency for each collection. Tell the user:

- Deploying the code from Step 5 sends reads and writes to Pinecone. The deployed app needs `PINECONE_API_KEY`.
- On open-source Chroma, they can roll back by deploying the old code. Chroma won't have writes made after the switch.
- On Chroma Cloud, there is no going back after Dec 22. Keep the snapshot files, which can be loaded again into Pinecone or Postgres.

Choices: **Approve** (they deploy, or you deploy if they ask) / **Exit**.

## Final report

```
Migration report
- Pinecone: index <name>, <cloud> <region>
- Collections:
  | Collection | Namespace | Rows (snapshot / Pinecone) | Dim | Metric | Overlap | p95 latency |
- Changes to the data: <renamed keys, converted values, documents left out>
- Code changes: <files changed>
- Switch-over: <done / not done>
- Open issues: <anything flagged and not fixed>
- Rollback: <Chroma at location, or snapshot files at location>
```

If the user exits early, give the [exit summary](../SKILL.md#exit-summary). List each index and namespace you created, and say how to delete it.
