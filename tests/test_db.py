"""Needs Postgres (skipped without it). In Docker: docker compose run --rm app python -m unittest discover tests

Runs in a throwaway database, so your real data is untouched.
"""

import sys
import unittest
from datetime import timedelta
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import app as web  # noqa: E402
from stanner import artists, config, db  # noqa: E402
from stanner.sources import event  # noqa: E402

REAL_URL = config.DATABASE_URL
TEST_DB = "stanner_test"


def admin(sql):
    with psycopg.connect(REAL_URL, autocommit=True, connect_timeout=3) as c:
        c.execute(sql)


class Database(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            admin(f"DROP DATABASE IF EXISTS {TEST_DB}")
        except psycopg.OperationalError as e:
            raise unittest.SkipTest(f"no Postgres: {e}")
        admin(f"CREATE DATABASE {TEST_DB}")
        config.DATABASE_URL = REAL_URL.rsplit("/", 1)[0] + "/" + TEST_DB
        db.setup()
        db.setup()  # re-runnable

    @classmethod
    def tearDownClass(cls):
        config.DATABASE_URL = REAL_URL
        admin(f"DROP DATABASE {TEST_DB}")

    def test_pipeline_and_viewer(self):
        now = db.now()
        for aid, name in (("g", "Group"), ("m", "Member")):
            db.load_rows("artists", [{"id": aid, "name": name}], db.ARTIST_FIELDS, truncate=False)
        db.load_rows("artist_links", [{"parent_id": "g", "child_id": "m", "relation": "member", "ended": False}],
                     db.LINK_FIELDS, truncate=True)
        db.load_rows("seed_follows", [{"mbid": "g"}], db.FOLLOW_FIELDS, truncate=True)
        tree = {a["id"]: a for a in artists.followed()}
        self.assertEqual(tree["m"]["parent_name"], "Group")
        self.assertEqual(tree["m"]["parent_ids"], ["g"])
        self.assertEqual(tree["g"]["parent_ids"], [])

        video = event("youtube", "v1", "m", "video", "Hello 100% World", "u", published_at=now - timedelta(days=1))
        show = event("ticketmaster", "t1", "g", "concert", "Old title", "u", published_at=now,
                     event_time=now + timedelta(days=9), payload={"venue": "Hall"})
        self.assertEqual(db.insert_events([video, video, show]), 2)  # duplicate within a batch
        changed = [{**video, "title": "changed"}, {**show, "title": "New title"}]
        self.assertEqual(db.insert_events(changed), 0)  # idempotent
        titles = {r["source"]: r["title"] for r in db.query("SELECT source, title FROM events")}
        self.assertEqual(titles, {"youtube": "Hello 100% World", "ticketmaster": "New title"})

        db.record_run(run_id="1", source="youtube", mode="live", started_at=now, finished_at=now,
                      status="ok", rows_fetched=1, rows_new=1, watermark=now, error=None)
        self.assertEqual(db.last_watermark("youtube"), now)
        self.assertIsNone(db.last_watermark("setlistfm"))

        client = web.app.test_client()
        web._cache.clear()
        graph = client.get("/api/graph").get_json()
        self.assertEqual((graph["seeds"], graph["artists"]["m"]["total"]), (["g"], 1))

        def search(**q):
            r = client.post("/api/events", json=q)
            self.assertEqual(r.status_code, 200)
            return [e["source_id"] for e in r.get_json()]

        self.assertEqual(sorted(search()), ["t1", "v1"])
        self.assertEqual(search(q="100% world"), ["v1"])
        self.assertEqual(search(ids=["g"], upcoming=True), ["t1"])
        self.assertEqual(search(type="video", source="youtube", ids=["m"]), ["v1"])
        status = client.get("/api/status")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.get_json()["sources"][0]["last_status"], "ok")
        for view in ("events_enriched", "upcoming_concerts", "feed_last_7d", "monthly_release_counts",
                     "monthly_vs_10yr", "daily_growth"):
            db.query(f"SELECT * FROM {view}")

        self.assertEqual(db.purge(["youtube"]), 1)


if __name__ == "__main__":
    unittest.main()
