# Stanner

Artist tracker data pipeline (CS 452). Ingests MusicBrainz, YouTube, and concert data into Postgres.

The scheduled GitHub Actions on `main` still write to BigQuery and stay that way until the AWS cutover.

## Layout
| Path | What |
|---|---|
| `config/follows.toml` | Artists you follow (MusicBrainz IDs) plus per-artist overrides |
| `sql/schema.sql` | Tables and views |
| `stanner/db.py` | Postgres access |
| `stanner/sources/` | One fetcher per source |
| `stanner/pipeline.py` | Live run: fetch since watermark → insert new events → `ingest_runs` |
| `stanner/seed.py` | One-time seed: bulk fetch → `data/raw/` → bulk `COPY` |
| `scripts/copy_from_bigquery.py` | One-off copy of the history out of BigQuery |
| `web/` | Landing page, accounts, dashboard |

## Run
Needs Docker Desktop and a `.env` file (copy `.env.example` and fill in the API keys you have).
```powershell
docker compose up -d --build                                  # Postgres + viewer on http://127.0.0.1:5000
docker compose run --rm app python -m stanner setup           # tables and views (the web app also does this on start)
docker compose run --rm app python -m stanner run musicbrainz # ingest by hand (sources: musicbrainz setlistfm youtube ticketmaster)
docker compose run --rm app python -m unittest discover tests
docker compose down                                           # add -v to also erase the database
```
Nothing schedules ingest locally; run it when you want fresh data.

## Copy the history from BigQuery
Set `GCP_PROJECT` in `.env`, log in once (PowerShell shown; in Command Prompt use `%APPDATA%`), then copy. Safe to re-run.
```powershell
docker run -it --rm -v "$env:APPDATA\gcloud:/root/.config/gcloud" google/cloud-sdk:slim gcloud auth application-default login --no-launch-browser
docker compose -f compose.yaml -f compose.bigquery.yaml run --rm app sh -c "pip install -q google-cloud-bigquery && python scripts/copy_from_bigquery.py"
```

## Web app
`/` is the landing page. Register or log in to reach the dashboard at `/app`; log out from the bottom of the sidebar. Passwords are stored hashed in Postgres. Every account sees the same follows until per-user follows are built.

Browse followed artists as a tree (group → sub-units → members), with per-artist releases, videos, concerts, upcoming events, and pipeline status.

## Roadmap
Plan, data source terms and limits: [`ROADMAP.md`](ROADMAP.md).

**Potential future source:** [JamBase](https://data.jambase.com/) as a second concert source beside Ticketmaster. Skipped for now. The free plan is non-commercial, 1,000 calls a month (then 5 cents each) and requires attribution.

## Design notes
- **Artist tree.** Each seed follow is expanded through MusicBrainz `member of band` and `subgroup` relations, to any depth (cap 6). Members' own release groups are their solo activity.
- **Idempotency.** `(source, source_id)` is the primary key. Each run inserts with `ON CONFLICT`: existing rows are left alone, except Ticketmaster's, which are refreshed so reschedules show. Running a fetcher twice adds nothing.
- **Gaps.** Each source fetches since its last successful watermark minus one day. The seed records its fetch time as the first watermark. A failed run is logged as `status=error` without moving the watermark, and the next good run backfills. Empty runs log `status=ok, rows_new=0`.
- **Known limits.** YouTube uses the Data API (at least 1 quota unit per channel per run, 10,000 per day) and pages back to the watermark. Run one ingest at a time.
