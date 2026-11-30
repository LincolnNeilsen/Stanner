# Stanner roadmap: AWS + Terraform

Written 2026-11-30. Demo: Thu 12/3. Goals come from `INITIAL_DESIGN.md`; this replaces its daily plan and hosting choices.

## Where things stand
- Working: daily ingest (MusicBrainz, setlist.fm), the YouTube fetcher, local Flask viewer.
- **Hourly runs are failing:** caused by the Reddit fetcher (combined feed 404). Reddit and Google News are removed (terms of use) and YouTube moved to the Data API; not yet pushed.
- **Heartbeat is likely silent:** workflows read secrets `HOURLYINGEST` / `DAILYINGEST`; the repo only has `HC_PING_HOURLY`.
- **Ticketmaster is not running:** no repo secret, local key empty or placeholder, removed from `hourly.yml`.
- Not started: accounts, per-user follows, next-event query, best concert, tours, pricing, `.ics`, hosting.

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

**Cost:** not $0 by default. Expect roughly $25-35/month at list price (EC2, RDS, public IPv4); credits or free tier may cover it. Check the pricing calculator and set the budget alarm first. Cheaper option: Postgres on the same EC2 with nightly `pg_dump` to S3.

## Data source rules
- Keep the project non-commercial (MusicBrainz and setlist.fm require it without a separate agreement; Ticketmaster bars revenue from the API).
- YouTube: refresh or delete stored API data every 30 days (refresh job, phase 4), strip old view counts, link YouTube's terms in the app. Quota allows roughly 400 channels hourly.
- Ticketmaster: refresh listings, link to the event page, remove content within 24 hours on request.
- **Undecided:** setlist.fm allows only short-term caching and requires attribution; we store years of history. Recommendation: remove it.
- Before public sign-up: privacy policy and account deletion (phase 5).

## Phases
Each phase ends with a check. Don't start the next until it passes.

### 0. Stop the bleeding (Mon 11/30)
- [ ] Remove Reddit and Google News, move YouTube to the Data API; push.
- [ ] Redact `apikey=` / `key=` from errors before they are logged or stored (needed before anything is public).
- [ ] Fix the healthchecks secret names.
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
Google Calendar sync, email digest (SES), custom domain, queue between fetch and load (SQS), `tours` table.
