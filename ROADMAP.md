# Stanner roadmap: AWS + Terraform

Written 2026-11-30. Demo: Thu 12/3. Goals come from `INITIAL_DESIGN.md`; this replaces its daily plan and hosting choices.

## Where things stand
- Working: hourly ingest (YouTube Data API), daily ingest (MusicBrainz, setlist.fm), local Flask viewer.
- Done 11/30: Reddit and Google News removed (terms of use), YouTube moved to the Data API, hourly runs green, hourly heartbeat pinging.
- **Daily heartbeat is not set up:** the repo has no `DAILYINGEST` secret.
- **Ticketmaster is not running:** no repo secret, local key empty or placeholder, not in `hourly.yml`.
- Not started: accounts, per-user follows, next-event query, best concert, tours, pricing, `.ics`, hosting.

## Scope
- **All genres.** Nothing source-specific to K-pop; users follow any MusicBrainz artist.
- **Non-commercial now, commercial later.** Free tiers for data sources and other services. AWS costs will be funded.

## Target architecture (us-east-2)
| Need | AWS | Replaces |
|---|---|---|
| Ingest + web app | One EC2 `t4g.small`: systemd timers + gunicorn | GitHub Actions cron, external dispatch trigger |
| All data | RDS Postgres `db.t4g.micro`, private, automated backups | BigQuery and the planned Supabase |
| HTTPS | CloudFront (default domain) in front of EC2 | Cloud Run / Render |
| Accounts | Cognito user pool, managed login | Supabase Auth |
| Secrets | SSM Parameter Store (SecureString) | `.env`, repo secrets |
| Alerts | healthchecks.io (already built) + AWS Budget | |
| Infra | Terraform in `infra/`, state in S3 with `use_lockfile` | |

Why this shape:
- Daily runs take 12-27 minutes, over Lambda's 15-minute limit.
- A public-subnet EC2 reaches the APIs and RDS with no NAT gateway or load balancer.
- One database removes the cross-store join problem, and the BigQuery no-DML rewrite and 60-day table expiry go away.

**Cost:** AWS will be funded. Expect roughly $25-35/month at list price (EC2, RDS, public IPv4), an estimate to check in the pricing calculator. Set the budget alarm first.

## Data sources
| Source | Free limit | Before going commercial | Status |
|---|---|---|---|
| Ticketmaster Discovery | about 5,000 calls/day | Terms bar revenue from API use: get permission or a partner arrangement | Primary concert source; needs key |
| MusicBrainz | about 1 request/second | Arrange API use with MetaBrainz, or self-host the CC0 core data | Keep |
| YouTube Data API | 10,000 units/day (about 400 channels hourly) | Allowed with conditions | Keep |
| JamBase | 1,000 calls/month, then 5 cents each | Paid plan, from $500/month | Future option; skipped for now |
| setlist.fm | non-commercial only | Needs permission | **Undecided**; recommend removing (stored history conflicts with caching terms) |
| SeatGeek | not confirmed | Not reviewed | On hold until terms are read |

Ruled out: Reddit, Google News, Bandsintown (no keys for personal projects), Google Events resellers.

Rules:
- Each source stays its own module and every row is tagged by source, so any can be switched off. No core feature may depend only on a non-commercial source.
- YouTube: refresh or delete stored API data every 30 days (phase 4), strip old view counts, link YouTube's terms in the app.
- Ticketmaster: refresh listings, link to the event page, remove content within 24 hours on request.
- JamBase, if added later: cap calls at the free limit, show their credit and unmodified ticket links, delete stored data within 30 days of leaving.
- Before charging or showing ads: contact Ticketmaster and MetaBrainz.
- Before public sign-up: privacy policy and account deletion (phase 5).

## Phases
Each phase ends with a check. Don't start the next until it passes.

### 0. Stop the bleeding (Mon 11/30)
- [x] Remove Reddit and Google News, move YouTube to the Data API; push.
- [ ] Redact Ticketmaster's `apikey=` from errors before they are logged or stored (YouTube already sends its key in a header).
- [x] Hourly healthcheck.
- [ ] Daily healthcheck: add the `DAILYINGEST` secret.
- [ ] Get the Ticketmaster key (approval is outside your control, so chase it now).

**Check:** one green hourly run, and healthchecks shows a ping.

### 1. Terraform foundation (Mon night to Tue 12/1)
- [ ] Budget alarm.
- [ ] S3 state bucket, then `infra/`: security groups, RDS, EC2 + instance role (SSM, no SSH port), Parameter Store entries. Default VPC, flat files, no modules.
- [ ] Secret values set with the AWS CLI, not in `.tf` or `.tfvars`. RDS uses `manage_master_user_password`.
- [ ] `.gitignore`: `.terraform/`, `*.tfstate*`, `*.tfvars`. Commit the lock file.

**Check:** `terraform plan` is clean after apply; SSM session reaches the box and `psql` reaches RDS.

### 2. BigQuery to Postgres (Tue)
- [ ] Rewrite `sql/schema.sql`: same tables, `jsonb`, primary key `(source, source_id)`, recursive views.
- [ ] `stanner/bq.py` becomes `db.py` (psycopg). `INSERT ... ON CONFLICT` replaces staging and merge. Ticketmaster rows update on conflict, so reschedules and price changes show.
- [ ] Port the queries in `web/app.py` and `artists.py`.
- [ ] One-off copy script: BigQuery `artists`, `artist_links`, `seed_follows`, `events`, `ingest_runs` into RDS, skipping `reddit` and `news` rows; then remove the `RETIRED` filters in `web/app.py`.
- [ ] Drop `google-cloud-bigquery`; drop `pyarrow` and the Parquet step if the seed is no longer graded.

**Check:** row counts match; running a source twice adds nothing.

### 3. Cut over ingest (Tue)
- [ ] Systemd timers for hourly and daily, sharing one `flock` so runs never overlap.
- [ ] Deploy = `git pull` + restart through SSM Run Command (a short script, no CI/CD pipeline).
- [ ] Confirm YouTube and MusicBrainz accept requests from the AWS IP.
- [ ] Disable both workflows **and** whatever external service dispatches them hourly; revoke its token.

**Check:** two unattended hourly runs and one daily run succeed on AWS.

### 4. Concerts and the two questions (Wed 12/2)
- [ ] Ticketmaster on: store price range, on-sale status, venue lat/lon.
- [ ] Save each artist's Ticketmaster ID and query by it; name matching mixes up artists across genres.
- [ ] Add non-K-pop, non-country artists to test coverage.
- [ ] YouTube 30-day refresh job.
- [ ] "Next ___ for artist": one query (includes the member tree), one endpoint, one UI control.
- [ ] Tours: a view grouping concerts by artist + tour name. No `tours` table yet.

**Check:** each followed artist shows a next concert or "none announced".

### 5. Multi-user app (Wed to Thu morning)
- [ ] CloudFront + Cognito login; Flask verifies the session on every user route. EC2 accepts traffic only from CloudFront.
- [ ] `users`, `user_follows`; artist search (MusicBrainz) and follow / unfollow.
- [ ] Pipeline follows the union of `follows.toml` and `user_follows`. New follows fill in on the next daily run. Cap follows per user.
- [ ] Per-user feed and upcoming concerts.
- [ ] Best concert: rank by distance (home location on the user), date, price; missing price stays neutral.
- [ ] `.ics` download per show. Conflict flag only if time allows (needs the user's calendar uploaded or linked).

**Check:** a second account sees only its own follows; the `.ics` opens in a calendar.

### 6. Ship (Thu 12/3)
- [ ] Update README, architecture diagram, cost figures from the real bill.
- [ ] End-to-end test, demo video, presentation.
- [ ] Delete GCP resources only after the demo.

## If behind, cut from the bottom
1. Working pipeline on AWS
2. "Next ___ for artist"
3. Accounts and follows
4. Best concert
5. Pricing
6. Calendar

**Fallback:** if phase 2 isn't passing by Tuesday night, host the app on EC2 still reading BigQuery and move the database after the demo (accounts then need RDS alongside it).

## Later
JamBase as a second concert source (14-day trial on about 20 artists first; match duplicates on artist, date, venue), tiered YouTube checks past 400 channels, user or artist event submissions (needs moderation), Google Calendar sync, email digest (SES), custom domain, queue between fetch and load (SQS), `tours` table.
