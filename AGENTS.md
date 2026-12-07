# Project rules

Plan and status: [`ROADMAP.md`](ROADMAP.md). How to run: [`README.md`](README.md).

## Code
- **Write no comments.** No comments or docstrings in code, SQL, YAML, TOML, Dockerfile, HTML, CSS, JavaScript or env examples, including linter and tool markers. Put needed explanations in the README.
- Keep it simple: reuse what's here, then the standard library, then an installed dependency. Add a dependency only when those don't cover it.

## Testing
- **Use test-driven development** for every feature and bug fix.
  1. Write a test for the behavior first.
  2. Run it and see it fail for the expected reason.
  3. Write the least code that makes it pass.
  4. Clean up while all tests stay green.
- A bug fix starts with a test that reproduces the bug.
- Documentation and style-only changes need no new test.

## Development
- Develop and test locally in Docker.
- Run tests with `docker compose up -d --build` then `docker compose run --rm app python -m unittest discover tests`. Tests must pass before a commit.
- Commit and push only when asked.
- The scheduled workflows on `main` still use BigQuery. Don't merge the Postgres or accounts work into `main` until the AWS cutover.

## Security
- Never put secrets, keys or ping URLs in the repo, logs, error messages or chat. `.env` and `data/` stay untracked.
- Send API keys in headers where the API allows it; otherwise redact them from errors.
- Store passwords only hashed and salted.
- Every route that serves user or pipeline data requires login. Every form that changes state checks the CSRF token.
- Use parameterized SQL for all input.
- Publish local ports on `127.0.0.1` only.
- Use no personal email or name in requests to outside services.

## Product and data sources
- Support all genres. Nothing specific to one genre.
- Non-commercial for now, commercial later. Use free tiers for data sources and services, and check each new source's terms for both before adding it.
- Allowed: MusicBrainz (about 1 request per second), Wikidata and Wikimedia Commons (show each photo's author and license), Cover Art Archive, YouTube Data API, Ticketmaster (key awaiting approval), JamBase (free Developer plan, non-commercial only).
- Don't add Reddit, Google News, Bandsintown or resold Google results.
- JamBase calls stay under the cap in `JAMBASE_MONTHLY_CAP`; show its credit link wherever its data appears and leave its ticket links unchanged. A paid plan is needed before going commercial.
- SeatGeek is on hold until its terms are read. Whether to keep setlist.fm is undecided.
- Each source stays in its own module and tags its rows, so it can be switched off.
- YouTube data must be refreshed or deleted within 30 days (`python -m stanner refresh-youtube`, at least weekly).
- Update the privacy policy when what is stored or shared changes.

## AWS
- Deferred until asked. Create no AWS resources before then.
- Target: one EC2 server running the Docker Compose setup with Postgres, backed up to S3, managed with Terraform in `infra/`.
- Show the Terraform plan and get approval before applying it. Set a budget alarm first.
