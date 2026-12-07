import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import flask
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import app as web
import auth
from stanner import config, db, log
from stanner.sources import musicbrainz
from test_db import GROUP, NEW, PASSWORD, add_follow, register, submit
from tests_support import TestDatabase


class SecretKey(unittest.TestCase):
    def test_environment_wins_then_a_stored_key(self):
        with mock.patch.dict("os.environ", {"SECRET_KEY": "from-env"}):
            self.assertEqual(auth._secret_key(), "from-env")
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict("os.environ", {"SECRET_KEY": ""}), \
                mock.patch.object(config, "DATA_DIR", Path(folder) / "data"):
            first = auth._secret_key()
            self.assertEqual(len(first), 64)
            self.assertEqual(auth._secret_key(), first)


class Start(unittest.TestCase):
    def test_running_the_file_sets_up_and_serves_locally(self):
        with mock.patch.object(log, "setup") as logs, mock.patch.object(db, "setup") as setup, \
                mock.patch.object(flask.Flask, "run") as serve, mock.patch.dict("os.environ", {}, clear=False), \
                mock.patch.object(sys, "path", list(sys.path)):
            sys.modules["os"].environ.pop("HOST", None)
            runpy.run_path(str(ROOT / "web" / "app.py"), run_name="__main__")
        logs.assert_called_once_with("web")
        setup.assert_called_once_with()
        serve.assert_called_once_with(host="127.0.0.1", port=5000, debug=False)


class Hosted(unittest.TestCase):
    def test_the_production_entry_sets_up_logging_and_tables(self):
        with mock.patch.object(log, "setup") as logs, mock.patch.object(db, "setup") as setup:
            served = runpy.run_path(str(ROOT / "web" / "wsgi.py"))["app"]
        logs.assert_called_once_with("web")
        setup.assert_called_once_with()
        self.assertIs(served, web.app)

    def seen(self, proxies):
        with mock.patch.dict("os.environ", {"TRUSTED_PROXIES": proxies, "SECRET_KEY": "test"}):
            app = flask.Flask("proxied")
            auth.init_app(app)
        app.add_url_rule("/seen", "seen", lambda: f"{flask.request.remote_addr} {flask.request.scheme}")
        headers = {"X-Forwarded-For": "6.6.6.6, 203.0.113.9", "X-Forwarded-Proto": "https"}
        return app.test_client().get("/seen", headers=headers).get_data(as_text=True)

    def test_visitor_addresses_are_read_only_from_a_trusted_proxy(self):
        self.assertEqual(self.seen(""), "127.0.0.1 http")
        self.assertEqual(self.seen("1"), "203.0.113.9 https")


class Web(TestDatabase):
    def setUp(self):
        super().setUp()
        web._cache.clear()
        auth._failures.clear()
        self.addCleanup(auth._failures.clear)
        self.client = web.app.test_client()
        register(self.client, "web@example.com")
        self.token = self.client.get("/api/me").get_json()["csrf"]

    def post(self, path, body):
        return self.client.post(path, json=body, headers={"X-CSRF-Token": self.token})

    def test_security_headers(self):
        headers = self.client.get("/privacy").headers
        self.assertEqual((headers["X-Content-Type-Options"], headers["X-Frame-Options"], headers["Cache-Control"]),
                         ("nosniff", "DENY", "no-store"))

    def test_privacy_policy_names_the_hosts(self):
        page = self.client.get("/privacy").get_data(as_text=True)
        self.assertIn("Render", page)
        self.assertIn("Neon", page)
        self.assertIn("Cover Art Archive", page)
        self.assertIn("Wikimedia Commons", page)

    def test_bad_bodies_are_refused(self):
        self.assertEqual(self.post("/api/follow", ["list"]).status_code, 400)

    def test_short_search_asks_nobody(self):
        with mock.patch.object(musicbrainz, "search") as search:
            self.assertEqual(self.client.get("/api/search?q=a").get_json(), [])
        search.assert_not_called()

    def test_follow_when_musicbrainz_is_busy(self):
        with mock.patch.object(musicbrainz, "find", side_effect=requests.ConnectionError("busy")), \
                self.assertLogs("stanner.web"):
            self.assertEqual(self.post("/api/follow", {"mbid": NEW}).status_code, 502)
        self.assertEqual(db.query("SELECT * FROM user_follows"), [])

    def test_group_limit_and_removing_a_member(self):
        add_follow(GROUP)
        gid = self.post("/api/groups", {"name": "One"}).get_json()["id"]
        with mock.patch.object(web, "MAX_GROUPS", 1):
            self.assertEqual(self.post("/api/groups", {"name": "Two"}).status_code, 409)
        member = {"id": gid, "mbid": GROUP}
        self.assertEqual(self.post("/api/groups/member", {**member, "member": True}).status_code, 200)
        self.assertEqual(self.post("/api/groups/member", {**member, "member": False}).status_code, 200)
        self.assertEqual(db.query("SELECT * FROM group_members"), [])
        self.assertEqual(self.post("/api/groups/delete", {"id": str(gid)}).status_code, 404)

    def test_stale_data_about_unknown_artists_is_ignored(self):
        db.load_rows("artists", [{"id": "g", "name": "G"}], db.ARTIST_FIELDS, truncate=False)
        link = {"parent_id": "g", "child_id": "g2", "relation": "member", "ended": False}
        db.load_rows("artists", [{"id": "g2", "name": "G2"}], db.ARTIST_FIELDS, truncate=False)
        db.load_rows("artist_links", [link, link, {**link, "child_id": "ghost"}], db.LINK_FIELDS, truncate=True)
        db.query("""INSERT INTO events (source, source_id, artist_id, type, title, published_at, ingested_at)
                    VALUES ('youtube', '1', 'ghost', 'video', 't', now(), now()),
                           ('youtube', '2', 'g', 'video', 't', now() - interval '2 days', now()),
                           ('youtube', '3', 'g', 'release', 't', now() - interval '1 day', now()),
                           ('youtube', '4', 'g', 'concert', 't', now() + interval '1 day', now())
                    RETURNING source_id""")
        graph = web.build_graph()
        self.assertEqual(len(graph["g"]["children"]), 1)
        self.assertEqual(graph["g"]["total"], 3)
        self.assertNotIn("ghost", graph)
        newest = db.query("SELECT published_at FROM events WHERE source_id = '3'")[0]["published_at"]
        self.assertEqual(graph["g"]["last"], newest.isoformat())

    def test_shared_member_is_listed_once(self):
        for aid in ("a", "b", "shared"):
            db.load_rows("artists", [{"id": aid, "name": aid, "kind": "group"}], db.ARTIST_FIELDS, truncate=False)
        links = [{"parent_id": p, "child_id": "shared", "relation": "member", "ended": False} for p in ("a", "b")]
        db.load_rows("artist_links", links, db.LINK_FIELDS, truncate=True)
        add_follow("a", "a")
        add_follow("b", "b")
        found = self.client.get("/api/graph").get_json()["artists"]
        self.assertEqual(sorted(found), ["a", "b", "shared"])
        self.assertEqual(len(found["shared"]["parents"]), 2)

    def test_cache_expires(self):
        calls = mock.Mock(side_effect=[1, 2])
        with mock.patch.object(web.time, "time", side_effect=[0, 5, 100, 100]):
            self.assertEqual([web.cached("k", 10, calls) for _ in range(3)], [1, 1, 2])

    def test_signed_in_users_skip_the_forms(self):
        for path in ("/login", "/register"):
            self.assertEqual(self.client.get(path).headers["Location"], "/app")

    def test_overlong_email_is_refused(self):
        other = web.app.test_client()
        self.assertEqual(register(other, "a" * 250 + "@example.com").status_code, 400)
        self.assertEqual(submit(other, "/register", email="x@example.com", password="p" * 129,
                                confirm="p" * 129).status_code, 400)

    def test_too_many_wrong_passwords_lock_the_profile_forms(self):
        def delete(password):
            return self.client.post("/profile/delete", data={"csrf": self.token, "password": password}).status_code

        for _ in range(auth.MAX_FAILURES):
            self.assertEqual(delete("wrong-password"), 401)
        self.assertEqual(delete(PASSWORD), 429)
        with mock.patch.object(auth, "WINDOW", 0):
            self.assertEqual(delete(PASSWORD), 302)


if __name__ == "__main__":
    unittest.main()
