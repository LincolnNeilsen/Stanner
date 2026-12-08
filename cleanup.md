# Cleanup audit

Leftover BigQuery pieces and other redundant code. Nothing here has been changed yet.

## BigQuery leftovers

| Item | Status |
|---|---|
| `compose.bigquery.yaml` | Only mounts Google credentials. Nothing uses it now. |
| `scripts/copy_from_bigquery.py` | One-off copy script, already run. |
| `CopyFromBigQuery` test in `tests/test_pipeline.py` | Tests only that script. |
| README "Copy the history from BigQuery" section and its layout row | Describes the script. |
| `GCP_PROJECT` and `BQ_DATASET` in `.env.example` | Nothing reads them. |
| `GCP_PROJECT` in local `.env` | Same. |
| `HANDOFF.md` | Describes the BigQuery and GCP setup, so it is stale. |
| ROADMAP "BigQuery to Postgres" phase and the Pub/Sub notes | Historical. |
| `INITIAL_DESIGN.md` and `docs/initial-design-*.svg` | Historical design, still showing BigQuery. |
| `*service-account*.json` and `gcp-key*.json` in `.gitignore` | Harmless, keep. |

`requirements.txt` is already clean (no `google-cloud-bigquery` or `pyarrow`).

## Outside the repo (manual)

- Delete the GCP dataset and service account.
- Remove the `GCP_*` GitHub secrets.
- Revoke the external dispatch token.

## Other redundant code

- `stanner/seed.py` and the `seed` command: old fetch-to-Parquet-to-BigQuery seeding path, unused by the Neon workflows. Its tests and the `seed_follows` loading in `pipeline.py` would go with it. Check the table and roadmap references before deleting.
- `docs/architecture.html` and `.pdf`: old architecture docs, replaced by the "Stanner System Design" artifact.
- `ref/Stanner dashboard design mockup.zip`: design reference. Keep or ignore.
- `sql/schema.sql` views `monthly_vs_10yr` and `daily_growth`: only checked by tests. Leave them, they may be part of the class deliverable.
- Ticketmaster module: key still awaiting approval. Intentional, keep.

## Proposed cleanup

1. Delete `compose.bigquery.yaml`, `scripts/copy_from_bigquery.py` and its test.
2. Remove the matching README section and layout row.
3. Remove the two GCP lines from `.env.example`.
4. Add a "historical" note to `HANDOFF.md`, or delete it.
5. Decide on `stanner/seed.py`.
