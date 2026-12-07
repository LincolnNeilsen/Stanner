import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google.cloud import bigquery

from stanner import db

KEEP = "source NOT IN ('reddit', 'news')"
TABLES = [
    ("artists", tuple(f for f in db.ARTIST_FIELDS if f != "genres"), "TRUE"),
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
        elif name == "artists":
            db.replace_artists(rows)
            expected = len(rows)
        else:
            db.load_rows(name, rows, fields, truncate=True)
            expected = len(rows)
        have = db.query(f"SELECT COUNT(*) AS n FROM {name}")[0]["n"]
        good = have >= expected if name in ("events", "artists") else have == expected
        ok &= good
        print(f"{name:<13} bigquery={expected:>7}  postgres={have:>7}  {'ok' if good else 'MISMATCH'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
