# Stanner roadmap: Docker first, AWS later

Written 2026-11-30. Demo: Thu 12/3. Goals come from `INITIAL_DESIGN.md`; this replaces its daily plan and hosting choices.

## Where things stand
- Working: hourly ingest (YouTube Data API), daily ingest (MusicBrainz, setlist.fm), local Flask viewer.
- Done 11/30: Reddit and Google News removed (terms of use), YouTube moved to the Data API, hourly runs green, hourly heartbeat pinging.
- **Ticketmaster is not running:** key requested, waiting on Ticketmaster's approval; not in `hourly.yml`.
- Not started: next-event query, best concert, tours, pricing, `.ics`, hosting.

## Scope
- **All genres.** Nothing source-specific to K-pop; users follow any MusicBrainz artist.
- **Develop locally in Docker.** AWS and Terraform setup comes later.
- **Non-commercial now, commercial later.** Free tiers for data sources and other services. AWS costs will be funded.

## Local development
Docker Compose with two services: `db` (Postgres) and `app` (one image for the web server and `python -m stanner ...`). Secrets stay in `.env`. GitHub Actions keeps writing to BigQuery until the AWS cutover.

## AWS target, for later (us-east-2): one server
| Need | AWS | Replaces |
|---|---|---|
| App, database, scheduled ingest | One EC2 `t4g.small` running the same Docker Compose setup; systemd timers | GitHub Actions cron, external dispatch trigger, BigQuery, the planned Supabase |
| Backups | Nightly `pg_dump` to a private S3 bucket | |
| HTTPS | CloudFront (default domain) in front of EC2 | Cloud Run / Render |
| Accounts | Cognito user pool, managed login | Supabase Auth |
| Secrets | SSM Parameter Store (SecureString) | `.env`, repo secrets |
| Alerts | healthchecks.io (already built) + AWS Budget | |
| Infra | Terraform in `infra/`, state in S3 with `use_lockfile` | |

Why this shape (decided 11/30 over RDS and over Lambda + Aurora DSQL):
- No rewrite: production runs what development runs.
- No NAT gateway, load balancer or separate database bill.
- Tradeoff: we manage Postgres, and the server is a single point of failure. Move to RDS if downtime or upkeep becomes a problem; revisit Lambda + DSQL if funding ends.

**Cost:** about $18/month at list price (server, disk, public IPv4), an estimate to check in the pricing calculator. AWS will be funded. Set the budget alarm before creating anything.

## Data sources
| Source | Free limit | Before going commercial | Status |
|---|---|---|---|
| Ticketmaster Discovery | about 5,000 calls/day | Terms bar revenue from API use: apply for a partner key (not guaranteed) | Primary concert source; key awaiting approval |
| MusicBrainz | about 1 request/second | Arrange API use with MetaBrainz, or self-host the CC0 core data | Keep |
| YouTube Data API | 10,000 units/day (about 400 channels hourly) | Allowed with conditions | Keep |
| JamBase | 1,000 calls/month, then 5 cents each | Paid plan, from $500/month | In use on the free plan, capped |
| setlist.fm | non-commercial only | Needs permission | **Undecided**; recommend removing (stored history conflicts with caching terms) |
| SeatGeek | not confirmed | Not reviewed | On hold until terms are read |

Ruled out: Reddit, Google News, Bandsintown (no keys for personal projects), Google Events resellers.

Rules:
- Each source stays its own module and every row is tagged by source, so any can be switched off. No core feature may depend only on a non-commercial source.
- YouTube: refresh or delete stored API data every 30 days (phase 3), strip old view counts, link YouTube's terms in the app.
- Ticketmaster: refresh listings, link to the event page, remove content within 24 hours on request.
- JamBase: calls are capped below the free limit, with their credit and unmodified ticket links; delete stored data within 30 days of leaving.
- Before charging or showing ads: contact Ticketmaster and MetaBrainz.
- Keep the privacy policy (`/privacy`) true when data handling changes.

## Phases
Each phase ends with a check. Don't start the next until it passes.

### 0. Stop the bleeding (Mon 11/30)
- [x] Remove Reddit and Google News, move YouTube to the Data API; push.
- [x] Redact Ticketmaster's `apikey=` from errors before they are logged or stored (YouTube already sends its key in a header).
- [x] Hourly healthcheck.
- [x] Daily healthcheck: add the `DAILYINGEST` secret.
- [ ] Ticketmaster key: requested, awaiting approval. Doesn't block phases 1-2.

**Check:** one green hourly run, and healthchecks shows a ping.

### 1. Local Docker environment (Mon night to Tue 12/1)
- [x] `Dockerfile`, `compose.yaml` (`db` with a named volume and healthcheck, `app`), `.dockerignore` (excludes `.env`, `data/`).
- [x] Publish ports on `127.0.0.1` only.

**Check:** `docker compose up` serves the viewer; tests pass inside the container.

### 2. BigQuery to Postgres (Tue)
- [x] Rewrite `sql/schema.sql`: same tables, `jsonb`, primary key `(source, source_id)`, recursive views.
- [x] `stanner/bq.py` becomes `db.py` (psycopg). `INSERT ... ON CONFLICT` replaces staging and merge. Ticketmaster rows update on conflict, so reschedules and price changes show.
- [x] Port the queries in `web/app.py` and `artists.py`.
- [x] One-off copy script: BigQuery `artists`, `artist_links`, `seed_follows`, `events`, `ingest_runs` into local Postgres, skipping `reddit` and `news` rows; then remove the `RETIRED` filters in `web/app.py`. 55,523 events copied on 11/30.
- [x] Drop `google-cloud-bigquery` after the copy; drop `pyarrow` and the Parquet step if the seed is no longer graded.
- [x] Keep the old workflows working: they run `main`, so do this on a branch.
- [x] Run ingest by hand with `docker compose run --rm app python -m stanner run ...`.

**Check:** row counts match; running a source twice adds nothing.

### 3. Concerts and the two questions (Wed 12/2)
- [ ] If the key isn't approved yet, build and test against a sample response from the API docs.
- [x] JamBase source for upcoming shows of directly followed artists, weekly, capped per 31 days.
- [x] Check JamBase against a live response once the key is in `.env`.
- [ ] Ticketmaster on: price range and venue lat/lon are stored; on-sale status is not; check against a live response.
- [ ] Save each artist's Ticketmaster ID and query by it; name matching mixes up artists across genres.
- [ ] Add non-K-pop, non-country artists to test coverage.
- [x] YouTube 30-day refresh job (`python -m stanner refresh-youtube`; needs a weekly schedule).
- [x] "Next ___ for artist": next concert, next release and latest video, including the member tree, from `/api/upcoming`.
- [x] Tours: a view grouping concerts by artist + tour name. No `tours` table yet.

**Check:** each followed artist shows a next concert or "none announced".

### 4. Multi-user app (Wed to Thu morning)
- [x] `users`, `user_follows`; artist search (MusicBrainz) and follow / unfollow.
- [x] Landing page, register, log in, log out (email and password in Postgres, `web/auth.py`), replaceable by Cognito.
- [x] Privacy policy and account deletion before public sign-up.
- [x] Limit pipeline status and error text to an admin account (`/admin`).
- [x] Pipeline follows the union of `follows.toml` and `user_follows`. New follows fill in on the next ingest run. Cap follows per user.
- [x] Per-user feed and upcoming concerts.
- [x] Dashboard pages for upcoming concerts and upcoming releases.
- [x] Best concert: rank by distance (home location on the user), date, price; missing price stays neutral.
- [x] `.ics` download per show.
- [ ] After everything is set up: create the admin account and grant it with `python -m stanner admin <email>`, then check that no other account can open `/admin`.
- [ ] Conflict flag only if time allows (needs the user's calendar uploaded or linked).

**Check:** a second user sees only their own follows; the `.ics` opens in a calendar.

### 5. Demo (Thu 12/3)
- [ ] Update README and architecture diagram.
- [ ] End-to-end test from a fresh `docker compose up`, demo video, presentation (runs locally).

### 6. AWS (later)
- [ ] Budget alarm.
- [ ] S3 state bucket, then `infra/`: security group, EC2 + instance role (SSM, no SSH port), backup bucket, Parameter Store entries. Default VPC, flat files, no modules.
- [ ] Keep the database on its own EBS volume, so replacing the instance doesn't erase it.
- [ ] Secret values set with the AWS CLI, not in `.tf` or `.tfvars`. Generate a real database password; the one in `compose.yaml` is local only.
- [ ] `.gitignore`: `.terraform/`, `*.tfstate*`, `*.tfvars`. Commit the lock file.
- [ ] Copy local Postgres to the server.
- [ ] Create the admin account on the server and confirm `/admin` is locked to it. Keep that access when Cognito replaces the local login.
- [ ] Nightly backup to S3 with expiry of old copies, its own healthcheck, and one practiced restore.
- [ ] Serve the app with a production server (gunicorn), not Flask's built-in one; restart containers on reboot.
- [ ] Turn on automatic OS security updates.
- [ ] Systemd timers for hourly, daily and the weekly YouTube refresh, sharing one `flock` so runs never overlap.
- [ ] Deploy = pull + restart containers through SSM Run Command (no CI/CD pipeline).
- [ ] Confirm YouTube and MusicBrainz accept requests from the AWS IP.
- [ ] Disable both workflows **and** whatever external service dispatches them hourly; revoke its token. Delete GCP resources.
- [ ] CloudFront + Cognito replace the local login (set `COOKIE_SECURE=true` and a real `SECRET_KEY`); Flask verifies the session on every user route. EC2 accepts traffic only from CloudFront.

**Check:** two unattended hourly runs and one daily run succeed on AWS; a public URL requires login.

## If behind, cut from the bottom
1. Docker + Postgres
2. "Next ___ for artist"
3. Users and follows
4. Best concert
5. Pricing
6. Calendar

**Fallback:** if phase 2 isn't passing by Tuesday night, keep reading BigQuery from the container and move the database after the demo.

## Later
Calendar integration, then weigh dates higher in best-concert ranking, saving failure logs to the database (a handler in `stanner/log.py`, with an expiry), tiered YouTube checks past 400 channels, user or artist event submissions (needs moderation), Google Calendar sync, email digest (SES), custom domain, queue between fetch and load (SQS), `tours` table.
