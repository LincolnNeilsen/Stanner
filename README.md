# Stanner

# CS452 Final Project Log

This is the starting point for CS452.

| Date | What | Hours |
|------|------|-------|
| 11/17/2026 | Created repo and project log | 0.5 |
| 11/30/2026 | Data scraping and legal terms review; moved to Docker and Postgres For development; added accounts, follows, JamBase concerts and upcoming pages, Created Roadmap. | 6.0 |
| 12/01/2026 | Design and planning with Professor Reynolds. | 0.5 |
| 12/02/2026 | Added privacy policy, account deletion, profile page, artist groups and favorites, per-user genres, concert ranking, tours and calendar export, YouTube 30-day refresh, better logging and retries. | 4.0 |
| 12/02/2026 | Testing: added Python and dashboard test suites with 80% coverage thresholds. | 1.0 |
| 12/02/2026 | UI/UX design. | 3.0 |
| 12/03/2026 | UI implementation and fixing: new front-end design, live landing page demos, miles wording and tab titles. | 4.0 |
| 12/03/2026 | Data scraping and other research: ran the data ingest, researched artist images and sources for upcoming releases. | 5.0 |
| **Total** | | **24.0** |


Artist tracker data pipeline (CS 452). Ingests MusicBrainz, YouTube, and concert data on a schedule into BigQuery.

## Layout
| Path | What |
|---|---|
| `config/follows.toml` | Artists you follow (MusicBrainz IDs) plus per-artist overrides |
| `sql/schema.sql` | Tables and bronze → silver → gold views |
| `stanner/sources/` | One fetcher per source |
| `stanner/pipeline.py` | Live run: fetch since watermark → staging → dedupe → `ingest_runs` |
| `stanner/seed.py` | One-time seed: bulk fetch → `data/raw/` → Parquet → `bq load` |
| `.github/workflows/` | `hourly.yml` (youtube, ticketmaster), `daily.yml` (musicbrainz, setlistfm) |

## Run in Docker
Needs Docker Desktop and a `.env` file (copy `.env.example`).
```powershell
docker compose up --build                 # viewer on http://127.0.0.1:5000, plus Postgres
docker compose run --rm app python -m unittest discover tests
docker compose run --rm app python -m stanner run musicbrainz --dry-run   # no keys needed
docker compose down                       # add -v to also erase the database
```
Data still lives in BigQuery, so the viewer needs your Google login until the move to Postgres. Set `GCP_PROJECT` in `.env`, log in once (no local gcloud install needed), then add the override file:
```powershell
docker run -it --rm -v "$env:APPDATA\gcloud:/root/.config/gcloud" google/cloud-sdk:slim gcloud auth application-default login --no-launch-browser
docker compose -f compose.yaml -f compose.bigquery.yaml up --build
```

## Run without Docker
```powershell
python -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt
copy .env.example .env   # fill in values
python -m stanner run musicbrainz --dry-run      # no BigQuery needed; caches the artist tree
python -m stanner run youtube --dry-run
python -m stanner setup                          # dataset, tables, views
python -m stanner seed fetch                     # history -> data/raw/
python -m stanner seed load                      # data/raw -> Parquet -> BigQuery
python -m stanner run musicbrainz setlistfm      # what daily.yml runs
python -m stanner run youtube ticketmaster   # what hourly.yml runs
```

## Viewer (local)
```powershell
.\.venv\Scripts\python web\app.py    # then open http://127.0.0.1:5000
```
Browse followed artists as a tree (group → sub-units → members), with per-artist releases, videos, concerts, upcoming events, and pipeline status. Reads BigQuery with your `gcloud auth application-default login` credentials; nothing is deployed.

## Roadmap
Plan, data source terms and limits: [`ROADMAP.md`](ROADMAP.md).

**Potential future source:** [JamBase](https://data.jambase.com/) as a second concert source beside Ticketmaster. Skipped for now. The free plan is non-commercial, 1,000 calls a month (then 5 cents each) and requires attribution.

## Design notes
- **Artist tree.** Each seed follow is expanded through MusicBrainz `member of band` and `subgroup` relations, to any depth (cap 6). Members' own release groups are their solo activity.
- **Idempotency.** Each run loads into `events_staging` (truncate), then adds only rows whose `(source, source_id)` is not already in `events`. The BigQuery sandbox has no DML, so this is one atomic query job that rewrites `events` as `events UNION ALL new_rows`; with billing enabled, `BQ_USE_DML=true` switches to a real `MERGE`. Running a fetcher twice leaves the row count unchanged.
- **Gaps.** Each source fetches since its last successful watermark minus one day. The seed records its fetch time as the first watermark, so the first live run covers the seed-to-live lag. A failed run is logged as `status=error` without moving the watermark, and the workflow exits non-zero. The next good run backfills from the old watermark. Empty runs log `status=ok, rows_new=0`.
- **Concurrency.** Both workflows share the `bq-writes` concurrency group, so two runs never rewrite `events` at once.
- **Sandbox limits.** `events` is clustered but not partitioned: the sandbox's forced 60-day partition expiration would delete seeded history. Tables in the sandbox also expire 60 days after creation, which is fine for the one-week check.
- **Known limits.** GitHub disables scheduled workflows after 60 days without repo activity, and cron runs can start late. Ticketmaster events are insert-only, so a rescheduled show keeps its first-seen date. YouTube uses the Data API (at least 1 quota unit per channel per run, 10,000 per day) and pages back to the watermark, so gaps are backfilled.
- **Cost.** Expected $0: GitHub Actions is free for public repos, BigQuery sandbox is free (10 GB storage, 1 TB queries/month), all APIs are free tiers.
