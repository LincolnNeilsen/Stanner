"""One-off: copy the history from BigQuery into Postgres. Safe to re-run.

Needs GCP_PROJECT, a Google login, and `pip install google-cloud-bigquery` (not in
requirements.txt). The README has the one-line Docker command.

artists / artist_links / seed_follows / ingest_runs are replaced; events are only added to.
Retired sources (reddit, news) are not copied.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google.cloud import bigquery  # noqa: E402

from stanner import db  # noqa: E402

KEEP = "source NOT IN ('reddit', 'news')"
TABLES = [  # name, fields, filter
    ("artists", db.ARTIST_FIELDS, "TRUE"),
    ("artist_links", db.LINK_FIELDS, "TRUE"),
    ("seed_follows", db.FOLLOW_FIELDS, "TRUE"),
    ("events", db.EVENT_FIELDS, KEEP),
    ("ingest_runs", db.RUN_FIELDS, KEEP),
]


def main():
    project = os.environ["GCP_PROJECT"]
    dataset = f"{project}.{os.getenv('BQ_DATASET', 'artist_pipeline')}"
    client = bigquery.Client(project=project, location=os.getenv("BQ_LOCATION", "US"))
    db.setup()
    ok = True
    for name, fields, where in TABLES:
        cols = ", ".join("TO_JSON_STRING(payload) AS payload" if f == "payload" else f for f in fields)
        rows = [dict(r.items()) for r in
                client.query(f"SELECT {cols} FROM `{dataset}.{name}` WHERE {where}").result()]
        if name == "events":
            db.insert_events(rows)
            expected = len({(r["source"], r["source_id"]) for r in rows})
        else:
            db.load_rows(name, rows, fields, truncate=True)
            expected = len(rows)
        have = db.query(f"SELECT COUNT(*) AS n FROM {name}")[0]["n"]
        # events may legitimately hold more locally, if you've run ingest since.
        good = have >= expected if name == "events" else have == expected
        ok &= good
        print(f"{name:<13} bigquery={expected:>7}  postgres={have:>7}  {'ok' if good else 'MISMATCH'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
