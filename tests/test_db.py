import sys
import unittest
from datetime import timedelta
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import app as web
import auth
from stanner import artists, config, db
from stanner.sources import event

REAL_URL = config.DATABASE_URL
TEST_DB = "stanner_test"
PASSWORD = "correct-horse-battery"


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
        db.setup()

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
        self.assertEqual(db.insert_events([video, video, show]), 2)
        changed = [{**video, "title": "changed"}, {**show, "title": "New title"}]
        self.assertEqual(db.insert_events(changed), 0)
        titles = {r["source"]: r["title"] for r in db.query("SELECT source, title FROM events")}
        self.assertEqual(titles, {"youtube": "Hello 100% World", "ticketmaster": "New title"})

        db.record_run(run_id="1", source="youtube", mode="live", started_at=now, finished_at=now,
                      status="ok", rows_fetched=1, rows_new=1, watermark=now, error=None)
        self.assertEqual(db.last_watermark("youtube"), now)
        self.assertIsNone(db.last_watermark("setlistfm"))

        client = web.app.test_client()
        web._cache.clear()
        self.assertEqual(client.get("/api/graph").status_code, 401)
        register(client, "viewer@example.com")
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

    def test_accounts(self):
        client = web.app.test_client()
        self.assertIn(b"Create an account", client.get("/").data)
        self.assertEqual(client.get("/app").headers["Location"], "/login")
        for path, method in (("/api/graph", "get"), ("/api/status", "get"), ("/api/me", "get"), ("/api/events", "post")):
            self.assertEqual(getattr(client, method)(path).status_code, 401, path)

        client.get("/register")
        self.assertEqual(client.post("/register", data={"email": "a@example.com"}).status_code, 400)
        self.assertEqual(register(client, "bad").status_code, 400)
        self.assertEqual(register(client, "a@example.com", "short").status_code, 400)
        self.assertEqual(register(client, "a@example.com", confirm="different-password").status_code, 400)

        r = register(client, "  A@Example.com ")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/app"))
        stored = db.query("SELECT email, password_hash FROM users WHERE email = 'a@example.com'")[0]
        self.assertNotIn(PASSWORD, stored["password_hash"])
        method, salt, _ = stored["password_hash"].split("$")
        self.assertTrue(method.startswith("scrypt:"))
        self.assertEqual(len(salt), 16)
        register(web.app.test_client(), "twin@example.com")
        twin = db.query("SELECT password_hash FROM users WHERE email = 'twin@example.com'")[0]["password_hash"]
        self.assertNotEqual(twin.split("$")[1], salt)
        self.assertNotEqual(twin, stored["password_hash"])
        with client.session_transaction() as s:
            self.assertIn("csrf", s)
        with client.get("/app") as page:
            self.assertEqual(page.status_code, 200)
        self.assertEqual(client.get("/").headers["Location"], "/app")
        self.assertEqual(client.post("/api/events", data="{}", content_type="text/plain").status_code, 415)
        self.assertEqual(register(web.app.test_client(), "a@example.com").status_code, 409)

        self.assertEqual(client.post("/logout").status_code, 400)
        token = client.get("/api/me").get_json()["csrf"]
        self.assertEqual(client.post("/logout", data={"csrf": token}).status_code, 302)
        self.assertEqual(client.get("/app").status_code, 302)

        self.assertEqual(login(client, "a@example.com", "wrong-password").status_code, 401)
        self.assertEqual(login(client, "nobody@example.com").status_code, 401)
        self.assertEqual(login(client, "A@example.com").status_code, 302)

        other = web.app.test_client()
        for _ in range(auth.MAX_FAILURES):
            login(other, "viewer2@example.com", "wrong-password")
        self.assertEqual(login(other, "viewer2@example.com").status_code, 429)

        db.query("DELETE FROM users WHERE email = 'a@example.com' RETURNING id")
        self.assertEqual(client.get("/api/me").status_code, 401)


def submit(client, path, **form):
    client.get(path)
    with client.session_transaction() as s:
        form["csrf"] = s.get("csrf", "")
    return client.post(path, data=form)


def register(client, email, password=PASSWORD, confirm=None):
    return submit(client, "/register", email=email, password=password, confirm=confirm or password)


def login(client, email, password=PASSWORD):
    return submit(client, "/login", email=email, password=password)


if __name__ == "__main__":
    unittest.main()
