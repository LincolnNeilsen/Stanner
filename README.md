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
| 12/07/2026 | Hosting and polish: put the site online on Render with Neon, moved the scheduled ingest to GitHub Actions and retired BigQuery, fixed the MusicBrainz User-Agent and Tours map errors, added artist photos to the concert album, group frames and release TV, added a TV tour-stops channel, made a demo account, and wrote the system design page. | 4.0 |
| Class days | In class collaboration | 4.0 |
| **Total** | | **32.0** |


Artist tracker data pipeline (CS 452). Ingests MusicBrainz, YouTube, and concert data into Postgres.

Scheduled GitHub Actions on `main` write to the Neon database: `hourly.yml` runs `youtube` at :17, `daily.yml` runs `musicbrainz setlistfm jambase wikimedia` at 09:41 UTC, and `weekly.yml` runs `refresh-youtube` on Mondays at 08:23 UTC. They share one concurrency group so runs never overlap, and each can also be started by hand from the Actions tab. They need these repository secrets: `NEON_DATABASE_URL` (the direct connection string), `YOUTUBE_API_KEY`, `SETLIST_FM_API_KEY`, `JAMBASE_API_KEY`, and optionally `TICKETMASTER_API_KEY`, `MUSICBRAINZ_USER_AGENT` and the healthchecks ping URLs `HC_PING_HOURLY`, `DAILYINGEST` and `HC_PING_WEEKLY`. BigQuery is no longer used.

## Layout
| Path | What |
|---|---|
| `config/follows.toml` | Artists always ingested (MusicBrainz IDs) plus per-artist overrides |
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
docker compose run --rm app python -m stanner run musicbrainz # ingest by hand (sources: musicbrainz setlistfm youtube ticketmaster jambase wikimedia)
docker compose run --rm app python -m unittest discover tests
docker compose down                                           # add -v to also erase the database
```
Nothing schedules ingest locally; run it when you want fresh data.

## Cover art
Release cover art is shown straight from the [Cover Art Archive](https://coverartarchive.org) by the MusicBrainz release group ID; nothing is downloaded or stored. A release with no cover shows a placeholder or no image. The images belong to their copyright owners, so check this again before going commercial.

## Artist photos
`python -m stanner run wikimedia` looks each stored artist up on [Wikidata](https://www.wikidata.org) by MusicBrainz ID and saves the photo's address, author, license and file page from [Wikimedia Commons](https://commons.wikimedia.org). No image files are stored. Each artist is looked up again after 30 days. A picture shows in this order: the artist's YouTube channel picture, their Commons photo, then the picture of the group they belong to, then initials. Every Commons photo needs its credit shown.

## Hosting on Render and Neon
`render.yaml` runs the web app on Render's free plan from the `main` branch, with the database on Neon's free plan. Ingest runs from the scheduled workflows, or by hand from your machine.

1. In Neon, create a project with Postgres 17 in the AWS US West (Oregon) region. Copy the **direct** connection string, not the pooled one, which rejects the app's connection options.
2. Put it in `.env` as `NEON_DATABASE_URL=` with no quotes.
3. Copy the local database into the empty Neon database, accounts included:
```powershell
docker run --rm --network stanner_default --env-file .env postgres:17-alpine sh -c 'PGPASSWORD=stanner-local pg_dump --no-owner --no-privileges -h db -U stanner stanner | psql -q -v ON_ERROR_STOP=1 "$NEON_DATABASE_URL"'
```
4. In Render, choose New, then Blueprint, pick this repository and the `main` branch, and paste the same connection string when asked for `DATABASE_URL`.

To collect data for the online site, or give an account admin access there, point the command at Neon:
```powershell
docker compose run --rm app sh -c 'DATABASE_URL="$NEON_DATABASE_URL" python -m stanner run musicbrainz youtube setlistfm jambase wikimedia'
docker compose run --rm app sh -c 'DATABASE_URL="$NEON_DATABASE_URL" python -m stanner refresh-youtube'
docker compose run --rm app sh -c 'DATABASE_URL="$NEON_DATABASE_URL" python -m stanner admin you@example.com'
```
- New follows have no releases, videos or concerts until the next ingest. The site shows new data within 10 minutes.
- Run `refresh-youtube` against Neon at least weekly.
- The JamBase call count is kept in each database, so ingest only into Neon to stay under the cap.
- A free Render service sleeps after 15 minutes without visitors and takes about a minute to wake.
- Pushing to `main` redeploys the site.

## When ingest fails
One failing artist or source does not stop the rest. Each source run ends as:

| Status | Meaning |
|---|---|
| `ok` | Everything succeeded |
| `partial` | Some calls failed or a limit was hit; what succeeded is stored |
| `error` | The source stored nothing, or storing failed |

- The reason is printed, saved in `ingest_runs.error` and shown on the admin page (`/admin`). The command exits with code 1 for `partial` or `error`.
- Only `ok` runs advance the watermark, so the next run fetches missed items again.
- A source stops trying after 5 failures in a row.
- If a MusicBrainz or YouTube lookup fails while listing artists, earlier data for that artist is kept.
- An API key left as its `your-...` placeholder counts as not set.

### Logs
Failures are logged with the time, the source or page, the artist, the error and the service's reply; bugs include a traceback. API keys in URLs are masked.

| Where | Holds |
|---|---|
| `data/logs/ingest.log` | `python -m stanner ...` commands |
| `data/logs/web.log` | Search and follow failures, rejected form tokens, server errors |
| `docker compose logs app` | The web app's console, including every request |

Each file rotates at 2 MB and keeps 5 old copies. Everything goes through the `stanner` logger, so saving to the database later means adding one handler in `stanner/log.py`.

## Copy the history from BigQuery
Set `GCP_PROJECT` in `.env`, log in once (PowerShell shown; in Command Prompt use `%APPDATA%`), then copy. Safe to re-run.
```powershell
docker run -it --rm -v "$env:APPDATA\gcloud:/root/.config/gcloud" google/cloud-sdk:slim gcloud auth application-default login --no-launch-browser
docker compose -f compose.yaml -f compose.bigquery.yaml run --rm app sh -c "pip install -q google-cloud-bigquery && python scripts/copy_from_bigquery.py"
```

## Web app
`/` is the landing page, which the Stanner logo opens; when logged in it offers **Open your shelf**. Its demos are the dashboard itself at the public `/demo`, filled with made-up data from `web/static/demo.html`; changes are refused and nothing is saved. Register (display name, email, password) or log in to reach the dashboard at `/app`; log out from the menu under your initials. Without **Keep me logged in**, the session ends when the browser closes. Passwords are stored hashed in Postgres. Each account has its own follows (up to 50): use **+ Add artists** to search MusicBrainz, then follow or unfollow. If MusicBrainz is busy, search and follow try again up to 3 times, pausing 1, 2 and 3 seconds. Results show up to two genres, taken from MusicBrainz community tags that match its genre list; artists nobody has tagged show none. A new account starts empty.

Ingest covers the artists in `config/follows.toml` plus everything any account follows. A newly followed artist shows no events, members or sub-units until ingest runs; run `musicbrainz` first, then the other sources:
```powershell
docker compose run --rm app python -m stanner run musicbrainz youtube setlistfm
```

The dashboard is one page (`web/static/index.html`) with these views:

| View | What it shows |
| --- | --- |
| **Shelf** | Followed artists as jewel cases, arranged by group, A–Z, activity or genre, with dots for new releases (past 7 days) and shows within 160 km or 100 mi. Click one for its next concert, next release and latest video (counting members and sub-units, also on the artist's full page), plus its feed, concerts, releases, videos and members. **None announced** means nothing is in the collected data. **All activity** is the combined feed. |
| **Concerts** | A flip-through album of upcoming shows. Each photo opens that artist's or group's list; **All shows and filters** is the full list. |
| **Tours** | An artist's or group's stops (past 60 days and upcoming) on a map. |
| **Releases** | Upcoming releases and teasers as TV channels (arrow keys, 0–6). |
| **Groups** | Groups as frames on a wall. Open one for its feed and to add or remove artists. |

Artists with a linked YouTube channel show its profile picture, whole and linked to the channel, in the artist drawer, on the artist page and on the shelf's face-out cover. Pictures are fetched by a `youtube` run or `refresh-youtube` (1 quota unit per 50 channels); only their address is stored. Other artists, spines and map pins use initials and striped placeholders, and there is no cover art. The map uses Leaflet from unpkg and OpenStreetMap tiles, and every page loads Google Fonts; if the map can't load, the stop list still works.

Every account has a **Favorites** group that can't be deleted. Click the star next to an artist (artist drawer, artist page or a group) to add or remove it.

Each artist is stored once in `artists` and shared by everyone; a follow only links a user to it. Following an artist adds it there right away, and a `musicbrainz` run never removes one that someone follows.

**Edit genre** on a followed artist's page sets up to two genres of your own, saved in lowercase. Only your view changes: the shelf, genre feeds and your search results use it, and the first genre picks the shelf. **Reset to default** brings back the MusicBrainz genres. Unfollowing discards your choice.

**Groups** holds your own sets of followed artists (up to 20 besides Favorites). **Genre** on the shelf sorts artists by their top MusicBrainz genre, and each genre has its own feed. Genres for artists already stored appear after the next `musicbrainz` run. Every page ends with the same footer (`web/templates/_footer.html`).

**All shows and filters** under Concerts lists shows from today onward, filtered by text, artist and country. The same show from two sources (same artist, date, and venue or city) appears once. **Add to calendar** on a show, or **Download all (.ics)**, gives a calendar file.

**Sort by best for you** gives each show a score where lower is better: one point for every 50 km from home, 100 in ticket price, or 365 days of waiting, so distance counts far more than price, and date least. A missing distance or price counts as typical (the median of the others), so it neither helps nor hurts. Prices in a less common currency count as missing. Cancelled shows go last. Home is the browser's location, only if shared, rounded to about 10 km. Distance and price appear only where a source supplies them; JamBase rows gain them at their next weekly refresh, and its prices are often empty. **Releases** covers dated releases from today onward and official teasers from the last 30 days. "Today" follows the browser's time zone.

**Profile** (account menu, `/profile`) sets distance units (kilometers or miles) and the default concert sort, removes the saved location, lists followed artists with an **Unfollow** button for each, changes the password (which logs out other devices) and deletes the account after a password check. The privacy policy is at `/privacy`.

## Admin account
`/admin` shows pipeline status, recent ingest runs and their error text. Everyone else gets "not found", and admins see an **Admin** link in the account menu. No account is an admin until you make it one: register it in the web app, then run this with its email (`--remove` takes access away):
```powershell
docker compose run --rm app python -m stanner admin you@example.com
```

## YouTube 30-day refresh
YouTube's terms require stored API data to be refreshed or deleted within 30 days. Run this at least weekly:
```powershell
docker compose run --rm app python -m stanner refresh-youtube
```
It looks up every stored video older than 20 days (1 quota unit per 50 videos), updates it, and deletes those YouTube no longer returns. It also fetches missing channel pictures and refreshes those older than 20 days; any older than 30 days are hidden and removed. If it fails, nothing else is deleted; it reports how many rows are over 30 days old.

Browse followed artists as a tree (group → sub-units → members), with per-artist releases, videos, concerts and upcoming events.

## Roadmap
Plan, data source terms and limits: [`ROADMAP.md`](ROADMAP.md).

## JamBase
Concert source from [JamBase](https://data.jambase.com/). Put the key in `.env` as `JAMBASE_API_KEY`, then:
```powershell
docker compose up -d
docker compose run --rm app python -m stanner run musicbrainz jambase
```
- **Plan:** the free Developer plan is non-commercial, with 1,000 calls a month, then 5 cents each. It is not hard-capped by JamBase.
- **Cap:** `JAMBASE_MONTHLY_CAP` (default 900) limits attempts in any rolling 31 days. It counts only calls recorded in this database, so calls made elsewhere with the same key are extra. Erasing the database erases the count.
- **Coverage:** directly followed artists only (not their members or sub-units), each at most once every 7 days, which fits about 200 artists. Upcoming shows only. A dry run makes no calls.
- **Terms:** show the "Concert data by JamBase" link, leave ticket links unchanged, and run `python -m stanner purge jambase` within 30 days if the account ends.

## Design notes
- **Artist tree.** Each seed follow is expanded through MusicBrainz `member of band` and `subgroup` relations, to any depth (cap 6). Members' own release groups are their solo activity.
- **Idempotency.** `(source, source_id)` is the primary key. Each run inserts with `ON CONFLICT`: existing rows are left alone, except Ticketmaster's, which are refreshed so reschedules show. Running a fetcher twice adds nothing.
- **Gaps.** Each source fetches since its last successful watermark minus one day. The seed records its fetch time as the first watermark. A failed run is logged as `status=error` without moving the watermark, and the next good run backfills. Empty runs log `status=ok, rows_new=0`.
- **Known limits.** YouTube uses the Data API (at least 1 quota unit per channel per run, 10,000 per day) and pages back to the watermark. Run one ingest at a time.
