import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import psycopg
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

import app as web
import auth
from stanner import __main__ as cli, artists, config, db, log, pipeline
from stanner.sources import event, musicbrainz, youtube
from tests_support import TestDatabase

PASSWORD = "correct-horse-battery"
NEW = "11111111-1111-1111-1111-111111111111"
GROUP = "22222222-2222-2222-2222-222222222222"


def graph_of(client):
    return client.get("/api/graph").get_json()


def add_follow(mbid, name="Group", email=None, genres=None):
    db.query("""WITH stored AS (
                  INSERT INTO artists (id, name, kind, genres) VALUES (%(m)s, %(n)s, 'group', %(g)s::text[])
                  ON CONFLICT (id) DO NOTHING
                )
                INSERT INTO user_follows (user_id, mbid)
                SELECT id, %(m)s FROM users WHERE %(e)s::text IS NULL OR email = %(e)s RETURNING mbid""",
             {"m": mbid, "n": name, "e": email, "g": genres})


def add_follow(mbid, name="Group", email=None, genres=None):
    db.query("""WITH stored AS (
                  INSERT INTO artists (id, name, kind, genres) VALUES (%(m)s, %(n)s, 'group', %(g)s::text[])
                  ON CONFLICT (id) DO NOTHING
                )
                INSERT INTO user_follows (user_id, mbid)
                SELECT id, %(m)s FROM users WHERE %(e)s::text IS NULL OR email = %(e)s RETURNING mbid""",
             {"m": mbid, "n": name, "e": email, "g": genres})


def follow_columns():
    return {r["column_name"] for r in db.query(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'user_follows'")}


class Database(TestDatabase):
    def setUp(self):
        super().setUp()
        web._cache.clear()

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
        self.assertEqual(titles, {"youtube": "changed", "ticketmaster": "New title"})
        db.insert_events([video])

        db.record_run(run_id="1", source="youtube", mode="live", started_at=now, finished_at=now,
                      status="ok", rows_fetched=1, rows_new=1, watermark=now, error=None)
        self.assertEqual(db.last_watermark("youtube"), now)
        self.assertIsNone(db.last_watermark("setlistfm"))

        client = web.app.test_client()
        web._cache.clear()
        self.assertEqual(client.get("/api/graph").status_code, 401)
        register(client, "viewer@example.com")
        self.assertEqual(client.get("/api/graph").get_json(), {"seeds": [], "artists": {}, "groups": graph_of(client)["groups"]})
        self.assertEqual([(g["name"], g["favorite"], g["members"]) for g in graph_of(client)["groups"]],
                         [("Favorites", True, [])])
        self.assertEqual(client.post("/api/events", json={}).get_json(), [])
        add_follow("g", email="viewer@example.com")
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
        for view in ("events_enriched", "upcoming_concerts", "feed_last_7d", "monthly_release_counts",
                     "monthly_vs_10yr", "daily_growth"):
            db.query(f"SELECT * FROM {view}")

        self.assertEqual(db.purge(["youtube"]), 1)

    def test_follows(self):
        db.load_rows("artists", [{"id": GROUP, "name": "Known", "kind": "group"}], db.ARTIST_FIELDS, truncate=False)
        db.insert_events([event("youtube", "known1", GROUP, "video", "Known video", "u", published_at=db.now())])
        web._cache.clear()
        first, second = web.app.test_client(), web.app.test_client()
        register(first, "first@example.com")
        register(second, "second@example.com")

        def post(client, path, mbid, token=True):
            headers = {"X-CSRF-Token": client.get("/api/me").get_json()["csrf"]} if token else {}
            return client.post(path, json={"mbid": mbid}, headers=headers)

        self.assertEqual(post(first, "/api/follow", GROUP, token=False).status_code, 400)
        self.assertEqual(post(first, "/api/follow", "not-an-id").status_code, 400)
        with mock.patch.object(musicbrainz, "find", return_value=None):
            self.assertEqual(post(first, "/api/follow", NEW).status_code, 404)
        self.assertEqual(post(first, "/api/follow", GROUP).status_code, 200)
        self.assertEqual(post(first, "/api/follow", GROUP).status_code, 200)
        found = {"mbid": NEW, "name": "Fresh", "kind": "person", "detail": ""}
        with mock.patch.object(musicbrainz, "find", return_value=found):
            self.assertEqual(post(second, "/api/follow", NEW).status_code, 200)

        self.assertEqual(first.get("/api/graph").get_json()["seeds"], [GROUP])
        self.assertEqual(list(second.get("/api/graph").get_json()["artists"]), [NEW])
        self.assertEqual([e["source_id"] for e in first.post("/api/events", json={}).get_json()], ["known1"])
        self.assertEqual(second.post("/api/events", json={"ids": [GROUP]}).get_json(), [])

        with mock.patch.object(musicbrainz, "search", return_value=(found,)):
            self.assertTrue(second.get("/api/search?q=fresh").get_json()[0]["followed"])
            self.assertFalse(first.get("/api/search?q=fresh").get_json()[0]["followed"])
        self.assertEqual(web.app.test_client().get("/api/search?q=fresh").status_code, 401)

        with mock.patch.object(web, "MAX_FOLLOWS", 1):
            self.assertEqual(post(first, "/api/follow", NEW).status_code, 409)

        with mock.patch.object(config, "load_follows", return_value={"follow": [], "overrides": {}}), \
                mock.patch.object(musicbrainz, "crawl", return_value=({}, [], {})) as crawl, \
                mock.patch.object(db, "load_rows"), mock.patch.object(artists, "write_cache", return_value=[]):
            pipeline.refresh_artist_tree(False)
        self.assertLessEqual({GROUP, NEW}, set(crawl.call_args.args[0]))

        self.assertEqual(post(first, "/api/unfollow", GROUP).status_code, 200)
        self.assertEqual(first.get("/api/graph").get_json()["artists"], {})
        self.assertEqual(second.get("/api/graph").get_json()["seeds"], [NEW])

    def test_release_dates_follow_musicbrainz(self):
        first = event("musicbrainz", "rg", "g", "release", "Album", "u")
        db.insert_events([first])
        later = db.now() + timedelta(days=30)
        db.insert_events([event("musicbrainz", "rg", "g", "announcement", "Album", "u", published_at=later,
                                event_time=later)])
        row = db.query("SELECT type, published_at, event_time, ingested_at FROM events")[0]
        self.assertEqual((row["type"], row["published_at"], row["event_time"]), ("announcement", later, later))
        self.assertEqual(row["ingested_at"], first["ingested_at"])

    def test_upcoming_pages(self):
        now = db.now()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)

        def add(source, sid, type_, days, artist="g"):
            when = today + timedelta(days=days)
            return event(source, sid, artist, type_, sid, "u", published_at=when,
                         event_time=None if source == "youtube" else when)

        db.insert_events([
            add("jambase", "later-show", "concert", 40), add("jambase", "show-today", "concert", 0),
            add("setlistfm", "old-show", "concert", -1), add("musicbrainz", "album-soon", "announcement", 5),
            add("musicbrainz", "out-today", "release", 0), add("musicbrainz", "old-album", "release", -3),
            add("youtube", "teaser-old", "announcement", -40), add("youtube", "teaser-week", "announcement", -7),
            add("youtube", "teaser-new", "announcement", -1), add("youtube", "video-new", "video", -1),
            add("jambase", "not-mine", "concert", 3, artist="other"),
        ])
        client = web.app.test_client()
        self.assertEqual(client.get("/api/upcoming").status_code, 401)
        register(client, "ahead@example.com")
        add_follow("g")
        found = {k: [e["source_id"] for e in v] for k, v in client.get("/api/upcoming").get_json().items()}
        self.assertEqual(found, {"concerts": ["show-today", "later-show"], "releases": ["out-today", "album-soon"],
                                 "teasers": ["teaser-new", "teaser-week"], "played": []})

    def test_recently_played_shows_with_a_place_are_listed_for_the_tour_map(self):
        now = db.now()

        def show(sid, days, payload=None):
            when = now + timedelta(days=days)
            return event("jambase", sid, "g", "concert", sid, "u", published_at=when, event_time=when, payload=payload)

        place = {"lat": 40.2, "lon": -111.6}
        db.insert_events([show("last-week", -7, place), show("yesterday", -2, place), show("no-place", -3),
                          show("long-ago", -90, place), show("ahead", 9, place)])
        client = web.app.test_client()
        register(client, "played@example.com")
        add_follow("g")
        found = client.get("/api/upcoming").get_json()
        self.assertEqual([e["source_id"] for e in found["played"]], ["last-week", "yesterday"])
        self.assertEqual([e["source_id"] for e in found["concerts"]], ["ahead"])

    def test_the_shelf_knows_new_releases(self):
        now = db.now()

        def release(artist, days):
            when = now + timedelta(days=days)
            return event("musicbrainz", f"{artist}{days}", artist, "release", "Album", "u",
                         published_at=when, event_time=when)

        client = web.app.test_client()
        register(client, "fresh@example.com")
        for aid in ("new", "old", "soon"):
            add_follow(aid, aid)
        db.insert_events([release("new", -2), release("old", -20), release("soon", 20)])
        web._cache.clear()
        found = graph_of(client)["artists"]
        self.assertEqual({i: a["new_release"] for i, a in found.items()}, {"new": True, "old": False, "soon": False})

    def test_registration_asks_for_a_name_and_agreement(self):
        client = web.app.test_client()
        base = {"email": "mk@example.com", "password": PASSWORD, "confirm": PASSWORD, "name": "Morgan Kay",
                "agree": "on"}
        for missing in ("name", "agree"):
            r = submit(client, "/register", **{**base, missing: "  " if missing == "name" else ""})
            self.assertEqual(r.status_code, 400, missing)
        self.assertEqual(submit(client, "/register", **{**base, "name": "x" * 61}).status_code, 400)
        self.assertEqual(db.query("SELECT 1 FROM users"), [])
        self.assertEqual(submit(client, "/register", **{**base, "name": "  Morgan   Kay "}).status_code, 302)
        me = client.get("/api/me").get_json()
        self.assertEqual((me["name"], me["home_at"]), ("Morgan Kay", None))
        client.post("/api/home", json={"lat": 40.23, "lon": -111.66}, headers={"X-CSRF-Token": me["csrf"]})
        self.assertEqual(client.get("/api/me").get_json()["home_at"], [40.2, -111.7])

    def test_public_pages_follow_the_design(self):
        client = web.app.test_client()
        landing = client.get("/").get_data(as_text=True)
        self.assertIn("Every artist you follow, in one place.", landing)
        for section in ("shelf", "concerts", "tours", "releases", "groups"):
            self.assertIn(f'<section id="{section}"', landing)
        for view in ("", "concerts", "tours", "releases", "groups"):
            self.assertIn(f'src="/demo#/{view}"', landing)
        demo = client.get("/demo")
        self.assertEqual(demo.status_code, 200)
        self.assertIn(b"Create a free account to make changes.", demo.data)
        self.assertIn(b'id="view"', demo.data)
        self.assertEqual(demo.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(client.get("/login").headers["X-Frame-Options"], "DENY")
        login_page = client.get("/login").get_data(as_text=True)
        for text in ("Admit one", 'name="remember"', 'id="account"', 'href="/register"'):
            self.assertIn(text, login_page)
        register_page = client.get("/register").get_data(as_text=True)
        for text in ("All access", "Member pass", 'name="name"', 'name="agree"', 'id="meter"', 'href="/privacy"'):
            self.assertIn(text, register_page)
        again = submit(client, "/register", email="kept@example.com", password="short", confirm="short",
                       name='Kay "K"', agree="on").get_data(as_text=True)
        self.assertIn('value="Kay &#34;K&#34;"', again)
        self.assertIn('value="kept@example.com"', again)
        policy = client.get("/privacy").get_data(as_text=True)
        for text in ("display name", "Google Fonts", "OpenStreetMap", "unpkg"):
            self.assertIn(text, policy)

    def test_staying_logged_in_is_a_choice(self):
        register(web.app.test_client(), "stay@example.com")
        for remember, lasting in (("on", True), ("", False)):
            client = web.app.test_client()
            r = submit(client, "/login", email="stay@example.com", password=PASSWORD, remember=remember)
            self.assertEqual("Expires=" in r.headers["Set-Cookie"], lasting, remember)

    def test_today_is_the_viewers_day(self):
        def utc(*args):
            return datetime(*args, tzinfo=timezone.utc)

        def add(sid, when):
            return event("jambase", sid, "g", "concert", sid, "u", published_at=when, event_time=when)

        db.insert_events([
            add("dated-today", utc(2026, 11, 30)), add("dated-yesterday", utc(2026, 11, 29)),
            add("this-morning", utc(2026, 11, 30, 15)), add("last-night", utc(2026, 11, 30, 6)),
        ])
        client = web.app.test_client()
        register(client, "zones@example.com")
        add_follow("g")
        with mock.patch.object(db, "now", return_value=utc(2026, 12, 1, 2)):
            def ahead(tz):
                found = client.get("/api/upcoming", query_string={"tz": tz}).get_json()["concerts"]
                listed = client.post("/api/events", json={"upcoming": True, "tz": tz}).get_json()
                self.assertEqual([e["source_id"] for e in listed], [e["source_id"] for e in found])
                return [e["source_id"] for e in found]

            self.assertEqual(ahead("America/Denver"), ["dated-today", "this-morning"])
            self.assertEqual(ahead("UTC"), [])
            self.assertEqual(ahead("Not/AZone'; --"), [])

    def test_account_deletion_removes_the_user_and_follows(self):
        client, other = web.app.test_client(), web.app.test_client()
        register(client, "leaving@example.com")
        register(other, "staying@example.com")
        add_follow("g")
        token = client.get("/api/me").get_json()["csrf"]

        def delete(**form):
            return client.post("/profile/delete", data=form).status_code

        self.assertEqual(client.get("/privacy").status_code, 200)
        self.assertEqual(client.get("/profile").status_code, 200)
        self.assertEqual(delete(password=PASSWORD), 400)
        self.assertEqual(delete(csrf=token, password="wrong-password"), 401)
        self.assertEqual(delete(csrf=token, password=PASSWORD), 302)
        self.assertEqual(client.get("/api/me").status_code, 401)
        self.assertEqual([r["email"] for r in db.query("SELECT email FROM users")], ["staying@example.com"])
        self.assertEqual(db.query("SELECT COUNT(*) AS n FROM user_follows")[0]["n"], 1)

    def test_artists_can_be_removed_from_the_account_page(self):
        client, other = web.app.test_client(), web.app.test_client()
        register(client, "mine@example.com")
        register(other, "theirs@example.com")
        add_follow(GROUP, "<b>Group</b>")
        page = client.get("/profile").get_data(as_text=True)
        self.assertIn("&lt;b&gt;Group&lt;/b&gt;", page)
        token = client.get("/api/me").get_json()["csrf"]
        self.assertEqual(client.post("/profile/unfollow", data={"mbid": GROUP}).status_code, 400)
        self.assertEqual(client.post("/profile/unfollow", data={"mbid": GROUP, "csrf": token}).status_code, 302)
        self.assertIn("Artists you follow (0)", client.get("/profile").get_data(as_text=True))
        left = db.query("SELECT u.email FROM user_follows f JOIN users u ON u.id = f.user_id")
        self.assertEqual([r["email"] for r in left], ["theirs@example.com"])

    def test_groups_belong_to_one_user(self):
        client, other = web.app.test_client(), web.app.test_client()
        register(client, "grouper@example.com")
        register(other, "stranger@example.com")
        add_follow(GROUP, email="grouper@example.com", genres=["k-pop"])

        def post(who, path, body, token=True):
            headers = {"X-CSRF-Token": who.get("/api/me").get_json()["csrf"]} if token else {}
            return who.post(path, json=body, headers=headers)

        self.assertEqual(post(client, "/api/groups", {"name": "Road trip"}, token=False).status_code, 400)
        for bad in ("   ", "x" * 41, 7):
            self.assertEqual(post(client, "/api/groups", {"name": bad}).status_code, 400)
        gid = post(client, "/api/groups", {"name": "  Road   trip "}).get_json()["id"]
        self.assertEqual(post(client, "/api/groups", {"name": "Road trip"}).status_code, 409)

        add = {"id": gid, "mbid": GROUP, "member": True}
        self.assertEqual(post(other, "/api/groups/member", add).status_code, 404)
        self.assertEqual(post(other, "/api/groups/delete", {"id": gid}).status_code, 404)
        self.assertEqual(post(client, "/api/groups/member", {**add, "mbid": NEW}).status_code, 404)
        self.assertEqual(post(client, "/api/groups/member", add).status_code, 200)
        self.assertEqual(post(client, "/api/groups/member", add).status_code, 200)
        graph = client.get("/api/graph").get_json()
        favorites, made = graph["groups"]
        self.assertEqual(made, {"id": gid, "name": "Road trip", "favorite": False, "members": [GROUP]})
        self.assertEqual(post(client, "/api/groups/delete", {"id": favorites["id"]}).status_code, 400)
        self.assertEqual(post(client, "/api/groups", {"name": "Favorites"}).status_code, 409)
        self.assertEqual(post(other, "/api/groups/member", {**add, "id": favorites["id"]}).status_code, 404)
        self.assertEqual(post(client, "/api/groups/member", {**add, "id": favorites["id"]}).status_code, 200)
        self.assertEqual(graph["artists"][GROUP]["genres"], ["k-pop"])
        self.assertEqual([g["members"] for g in graph_of(other)["groups"]], [[]])

        self.assertEqual(post(client, "/api/unfollow", {"mbid": GROUP}).status_code, 200)
        self.assertEqual([g["members"] for g in graph_of(client)["groups"]], [[], []])
        self.assertEqual(post(client, "/api/groups/delete", {"id": gid}).status_code, 200)
        self.assertEqual([g["favorite"] for g in graph_of(client)["groups"]], [True])
        with db.connect() as c:
            c.execute("DELETE FROM user_groups")
            c.execute("INSERT INTO user_groups (user_id, name) SELECT id, 'Favorites' FROM users "
                      "WHERE email = 'grouper@example.com'")
        db.setup()
        db.setup()
        for who in (client, other):
            self.assertEqual([(g["name"], g["favorite"]) for g in graph_of(who)["groups"]], [("Favorites", True)])

    def test_profile_preferences_and_password(self):
        client, laptop = web.app.test_client(), web.app.test_client()
        register(client, "prefs@example.com")
        token = client.get("/api/me").get_json()["csrf"]
        laptop.get("/login")
        with laptop.session_transaction() as s:
            laptop_token = s["csrf"]
        laptop.post("/login", data={"csrf": laptop_token, "email": "prefs@example.com", "password": PASSWORD})
        self.assertEqual(laptop.get("/api/me").status_code, 200)

        def post(path, **form):
            return client.post(path, data={"csrf": token, **form}).status_code

        self.assertEqual(client.post("/profile/preferences", data={"units": "mi"}).status_code, 400)
        self.assertEqual(post("/profile/preferences", units="furlongs", concert_order="best"), 400)
        self.assertEqual(post("/profile/preferences", units="mi", concert_order="best"), 302)
        me = client.get("/api/me").get_json()
        self.assertEqual((me["units"], me["order"]), ("mi", "best"))

        db.query("UPDATE users SET home_lat = 40.2, home_lon = -111.7 RETURNING id")
        for path in ("/", "/privacy", "/profile", "/app", "/demo"):
            self.assertIn("<title>Stanner</title>", client.get(path).get_data(as_text=True), path)
        for path in ("/login", "/register"):
            self.assertIn("<title>Stanner</title>", web.app.test_client().get(path).get_data(as_text=True), path)
        self.assertIn("rounded to about 6 miles", client.get("/profile").get_data(as_text=True))
        post("/profile/preferences", units="km", concert_order="best")
        self.assertIn("rounded to about 10 km", client.get("/profile").get_data(as_text=True))
        self.assertEqual(post("/profile/location/remove"), 302)
        self.assertFalse(client.get("/api/me").get_json()["home"])

        new = "another-long-password"
        self.assertEqual(post("/profile/password", password=PASSWORD, new="short", confirm="short"), 400)
        self.assertEqual(post("/profile/password", password=PASSWORD, new=new, confirm=new + "x"), 400)
        self.assertEqual(post("/profile/password", password="wrong-password", new=new, confirm=new), 401)
        self.assertEqual(post("/profile/password", password=PASSWORD, new=new, confirm=new), 302)
        self.assertEqual(client.get("/api/me").status_code, 200)
        self.assertEqual(laptop.get("/api/me").status_code, 401)
        self.assertNotIn(new, db.query("SELECT password_hash FROM users")[0]["password_hash"])

        fresh = web.app.test_client()
        fresh.get("/login")
        with fresh.session_transaction() as s:
            fresh_token = s["csrf"]
        form = {"csrf": fresh_token, "email": "prefs@example.com", "password": new}
        self.assertEqual(fresh.post("/login", data=form).status_code, 302)
        self.assertEqual(fresh.get("/api/me").status_code, 200)

    def test_every_page_has_the_same_footer(self):
        client = web.app.test_client()
        public = [client.get(path).get_data(as_text=True) for path in ("/", "/login", "/register", "/privacy")]
        register(client, "footer@example.com")
        for page in public + [client.get(path).get_data(as_text=True) for path in ("/app", "/profile")]:
            self.assertEqual(page.count('<footer class="site-footer">'), 1)
            self.assertNotIn('<footer class="site-footer"></footer>', page)
            for text in ("Concert data by JamBase", 'rel="nofollow noopener"', "YouTube Terms of Service",
                         'href="/privacy"'):
                self.assertIn(text, page)

    def test_dashboard_footer_scrolls_with_the_content(self):
        client = web.app.test_client()
        register(client, "scroll@example.com")
        page = client.get("/app").get_data(as_text=True)
        self.assertLess(page.index("<main>"), page.index('<footer class="site-footer">'))
        self.assertLess(page.index('<footer class="site-footer">'), page.index("</main>"))

    def test_a_custom_genre_changes_only_that_users_view(self):
        db.load_rows("artists", [{"id": GROUP, "name": "Group", "kind": "group", "genres": ["pop"]}],
                     db.ARTIST_FIELDS, truncate=False)
        mine, theirs = web.app.test_client(), web.app.test_client()
        register(mine, "editor@example.com")
        register(theirs, "reader@example.com")

        def post(who, path, body, token=True):
            headers = {"X-CSRF-Token": who.get("/api/me").get_json()["csrf"]} if token else {}
            return who.post(path, json=body, headers=headers).status_code

        def seen(who):
            a = graph_of(who)["artists"][GROUP]
            return a["genres"], a["custom_genres"], a["default_genres"]

        change = {"mbid": GROUP, "genres": ["  Country ", "COUNTRY", "Folk   rock"]}
        self.assertEqual(post(mine, "/api/genres", change), 404)
        for who in (mine, theirs):
            self.assertEqual(post(who, "/api/follow", {"mbid": GROUP}), 200)
        self.assertEqual(post(mine, "/api/genres", change, token=False), 400)
        for bad in (["a", "b", "c"], "country", [7], ["x" * 31]):
            self.assertEqual(post(mine, "/api/genres", {"mbid": GROUP, "genres": bad}), 400)
        self.assertEqual(post(mine, "/api/genres", change), 200)

        self.assertEqual(seen(mine), (["country", "folk rock"], True, ["pop"]))
        self.assertEqual(seen(theirs), (["pop"], False, ["pop"]))
        self.assertEqual(db.query("SELECT genres FROM artists")[0]["genres"], ["pop"])
        found = {"mbid": GROUP, "name": "Group", "kind": "group", "detail": "", "genres": ["pop"]}
        with mock.patch.object(musicbrainz, "search", return_value=(found,)):
            self.assertEqual(mine.get("/api/search?q=group").get_json()[0]["genres"], ["country", "folk rock"])
            self.assertEqual(theirs.get("/api/search?q=group").get_json()[0]["genres"], ["pop"])

        db.query("UPDATE artists SET genres = ARRAY['dance-pop'] RETURNING id")
        web._cache.clear()
        self.assertEqual(seen(mine)[0], ["country", "folk rock"])
        self.assertEqual(seen(theirs)[0], ["dance-pop"])
        self.assertEqual(post(mine, "/api/genres", {"mbid": GROUP, "genres": None}), 200)
        self.assertEqual(seen(mine), (["dance-pop"], False, ["dance-pop"]))

        self.assertEqual(post(mine, "/api/genres", change), 200)
        self.assertEqual(post(mine, "/api/genres", {"mbid": GROUP, "genres": ["  "]}), 200)
        self.assertFalse(seen(mine)[1])
        self.assertEqual(post(mine, "/api/genres", change), 200)
        self.assertEqual(post(mine, "/api/unfollow", {"mbid": GROUP}), 200)
        self.assertEqual(post(mine, "/api/follow", {"mbid": GROUP}), 200)
        self.assertEqual(seen(mine), (["dance-pop"], False, ["dance-pop"]))

    def test_a_followed_artist_is_stored_once_for_everyone(self):
        one, two = web.app.test_client(), web.app.test_client()
        register(one, "one@example.com")
        register(two, "two@example.com")

        def post(who, path):
            headers = {"X-CSRF-Token": who.get("/api/me").get_json()["csrf"]}
            return who.post(path, json={"mbid": NEW}, headers=headers).status_code

        found = {"mbid": NEW, "name": "Fresh", "kind": "person", "detail": "", "genres": ["pop"]}
        with mock.patch.object(musicbrainz, "find", return_value=found) as find:
            for who in (one, two):
                self.assertEqual(post(who, "/api/follow"), 200)
        self.assertEqual(find.call_count, 1)
        self.assertEqual(db.query("SELECT id, name, kind, genres FROM artists"),
                         [{"id": NEW, "name": "Fresh", "kind": "person", "genres": ["pop"]}])
        self.assertEqual(follow_columns(), {"user_id", "mbid", "created_at", "custom_genres"})
        self.assertIn("Fresh", one.get("/profile").get_data(as_text=True))

        def ingest(*found_ids):
            arts = {i: {"id": i, "mbid": i, "name": "Walked", "mb_name": "Walked", "kind": "group"}
                    for i in found_ids}
            with mock.patch.object(config, "load_follows", return_value={"follow": [GROUP], "overrides": {}}), \
                    mock.patch.object(musicbrainz, "crawl", return_value=(arts, [], {})), \
                    mock.patch.object(artists, "write_cache", return_value=[]):
                pipeline.refresh_artist_tree(False)
            return {r["id"]: r["name"] for r in db.query("SELECT id, name FROM artists")}

        self.assertEqual(ingest(GROUP), {GROUP: "Walked", NEW: "Fresh"})
        self.assertEqual(ingest(GROUP, NEW), {GROUP: "Walked", NEW: "Walked"})
        for who in (one, two):
            self.assertEqual(post(who, "/api/unfollow"), 200)
        self.assertEqual(ingest(GROUP), {GROUP: "Walked"})

    def test_copied_follow_columns_move_into_artists(self):
        register(web.app.test_client(), "old@example.com")
        db.load_rows("artists", [{"id": GROUP, "name": "Kept", "kind": "group"}], db.ARTIST_FIELDS, truncate=False)
        with db.connect() as c:
            c.execute("""ALTER TABLE user_follows DROP CONSTRAINT IF EXISTS user_follows_mbid_fkey,
                           ADD COLUMN IF NOT EXISTS name text, ADD COLUMN IF NOT EXISTS kind text,
                           ADD COLUMN IF NOT EXISTS genres text[]""")
            c.execute("""INSERT INTO user_follows (user_id, mbid, name, kind, genres)
                         SELECT id, m, 'Copied', 'person', ARRAY['folk'] FROM users, unnest(%s::text[]) AS m""",
                      [[GROUP, NEW]])
        db.setup()
        db.setup()
        rows = db.query("SELECT id, name, kind, genres FROM artists ORDER BY id")
        self.assertEqual(rows, [{"id": NEW, "name": "Copied", "kind": "person", "genres": ["folk"]},
                                {"id": GROUP, "name": "Kept", "kind": "group", "genres": ["folk"]}])
        self.assertEqual(follow_columns(), {"user_id", "mbid", "created_at", "custom_genres"})
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            db.query("INSERT INTO user_follows (user_id, mbid) SELECT id, 'unknown' FROM users RETURNING mbid")

    def test_only_an_admin_sees_pipeline_status(self):
        now = db.now()
        db.record_run(run_id="r1", source="youtube", mode="live", started_at=now, finished_at=now,
                      status="error", rows_fetched=0, rows_new=0, watermark=None, error="quota <b>gone</b>")
        boss, other = web.app.test_client(), web.app.test_client()
        register(boss, "boss@example.com")
        register(other, "member@example.com")
        self.assertEqual(web.app.test_client().get("/admin").headers["Location"], "/login")
        for who in (boss, other):
            self.assertEqual(who.get("/admin").status_code, 404)
            self.assertEqual(who.get("/api/status").status_code, 404)
            self.assertFalse(who.get("/api/me").get_json()["admin"])

        def command(*args):
            with mock.patch.object(sys, "argv", ["stanner", "admin", *args]), mock.patch.object(log, "setup"):
                cli.main()

        command(" BOSS@Example.com ")
        self.assertTrue(boss.get("/api/me").get_json()["admin"])
        page = boss.get("/admin")
        self.assertEqual(page.status_code, 200)
        text = page.get_data(as_text=True)
        self.assertIn("YouTube", text)
        self.assertIn("quota &lt;b&gt;gone&lt;/b&gt;", text)
        self.assertNotIn("<b>gone</b>", text)
        self.assertEqual(other.get("/admin").status_code, 404)

        command("boss@example.com", "--remove")
        self.assertEqual(boss.get("/admin").status_code, 404)
        with self.assertRaises(SystemExit) as stopped:
            command("nobody@example.com")
        self.assertIn("No account", str(stopped.exception))

    def test_home_location_and_calendar(self):
        client = web.app.test_client()
        self.assertEqual(client.get("/calendar.ics").status_code, 302)
        register(client, "home@example.com")
        add_follow("g")
        soon = db.now() + timedelta(days=5)
        place = {"venue": "Hall", "city": "Provo", "lat": 40.2, "lon": -111.7}
        db.insert_events([
            event("jambase", "mine", "g", "concert", "Mine", "u", published_at=db.now(), event_time=soon,
                  payload=place),
            event("ticketmaster", "twin", "g", "concert", "Mine", "u", published_at=db.now(), event_time=soon,
                  payload=place),
            event("jambase", "theirs", "other", "concert", "Theirs", "u", published_at=db.now(), event_time=soon),
        ])
        token = client.get("/api/me").get_json()["csrf"]

        def home(body, headers={"X-CSRF-Token": token}):
            return client.post("/api/home", json=body, headers=headers).status_code

        self.assertEqual(home({"lat": 40.23456, "lon": -111.65}, {}), 400)
        for bad in ({"lat": 91, "lon": 0}, {"lat": "40", "lon": 0}, {"lat": True, "lon": 0}, {}):
            self.assertEqual(home(bad), 400)
        self.assertEqual(home({"lat": 40.23456, "lon": -111.65}), 200)
        self.assertEqual(db.query("SELECT home_lat FROM users")[0]["home_lat"], 40.2)
        found = client.get("/api/upcoming").get_json()["concerts"]
        self.assertEqual([(c["source_id"], c["km"], c["best"]) for c in found], [("twin", 0, 0)])

        whole = client.get("/calendar.ics")
        self.assertEqual((whole.status_code, whole.mimetype), (200, "text/calendar"))
        self.assertEqual(whole.get_data(as_text=True).count("BEGIN:VEVENT"), 1)
        self.assertEqual(client.get("/calendar.ics?source=ticketmaster&id=twin").status_code, 200)
        self.assertEqual(client.get("/calendar.ics?source=jambase&id=theirs").status_code, 404)

        self.assertEqual(home({"clear": True}), 200)
        self.assertFalse(client.get("/api/me").get_json()["home"])

    def test_youtube_rows_are_refreshed_or_deleted(self):
        old = db.now() - timedelta(days=40)

        def video(sid, when):
            return {**event("youtube", sid, "g", "video", sid, "u", published_at=old),
                    "ingested_at": when, "payload": '{"channel_id": "UCabc", "views": 5}'}

        db.insert_events([video("alive", old), video("gone", old), video("recent", db.now())])
        reply = mock.Mock(json=lambda: {"items": [{"id": "alive", "snippet": {"title": "Renamed"}}]})
        with mock.patch.object(config, "YOUTUBE_API_KEY", "test-key"):
            with mock.patch.object(youtube, "get", side_effect=RuntimeError("quota")):
                self.assertFalse(pipeline.refresh_youtube())
            self.assertEqual(len(db.youtube_due(30)), 2)
            with mock.patch.object(youtube, "get", return_value=reply):
                self.assertTrue(pipeline.refresh_youtube())
        rows = {r["source_id"]: r for r in db.query("SELECT * FROM events")}
        self.assertEqual(sorted(rows), ["alive", "recent"])
        self.assertEqual((rows["alive"]["title"], rows["alive"]["published_at"], rows["alive"]["ingested_at"]),
                         ("Renamed", old, old))
        self.assertNotIn("views", rows["alive"]["payload"])
        self.assertIn("views", rows["recent"]["payload"])
        self.assertEqual(db.youtube_due(20), [])

    def test_activities_are_stored_listed_for_followed_artists_and_purged(self):
        register(client := web.app.test_client(), "acts@example.com")
        add_follow(GROUP, email="acts@example.com")
        row = {"source": "mbevents", "source_id": "e1", "artist_id": GROUP, "kind": "award show", "title": "Awards",
               "url": "https://musicbrainz.org/event/e1", "happened_on": date(2024, 11, 16)}
        undated = {**row, "source": "wikidata", "source_id": "Q1:", "kind": "award", "title": "Prize", "happened_on": None}
        elsewhere = {**row, "source_id": "e2", "artist_id": NEW, "title": "Not followed"}

        def shown():
            reply = client.post("/api/activities", json={"ids": [GROUP, NEW]})
            self.assertEqual(reply.status_code, 200)
            return [(r["title"], r["happened_on"], r["kind"], r["source"]) for r in reply.get_json()]

        self.assertEqual(shown(), [])
        db.store_activities("mbevents", [row, elsewhere])
        db.store_activities("wikidata", [undated])
        db.store_activities("mbevents", [{**row, "title": "Awards 2024"}, elsewhere])
        self.assertEqual(shown(), [("Awards 2024", "2024-11-16", "award show", "mbevents"),
                                   ("Prize", None, "award", "wikidata")])
        db.purge(["wikidata"])
        self.assertEqual([r[0] for r in shown()], ["Awards 2024"])
        db.purge(["mbevents"])
        self.assertEqual(shown(), [])

    def test_activities_need_a_login(self):
        self.assertEqual(web.app.test_client().post("/api/activities", json={"ids": [GROUP]}).status_code, 401)

    def test_commons_photos_are_stored_shown_and_purged(self):
        register(client := web.app.test_client(), "photos@example.com")
        add_follow(GROUP, email="photos@example.com")
        photo = {"url": "https://upload.wikimedia.org/a.jpg", "page": "https://commons.wikimedia.org/a",
                 "author": "Pat", "license": "CC BY 4.0", "license_url": None}

        def shown():
            web._cache.clear()
            return graph_of(client)["artists"][GROUP]["photo"]

        self.assertIsNone(shown())
        self.assertEqual(db.photos_due(30), [GROUP])
        db.store_photos({GROUP: None})
        self.assertIsNone(shown())
        self.assertEqual(db.photos_due(30), [])
        db.store_photos({GROUP: photo})
        self.assertEqual(shown(), photo)
        db.query("UPDATE commons_photos SET fetched_at = %(t)s RETURNING artist_id",
                 {"t": db.now() - timedelta(days=31)})
        self.assertEqual(db.photos_due(30), [GROUP])
        db.purge(["wikimedia"])
        self.assertIsNone(shown())

    def test_youtube_channel_pictures_are_stored_shown_and_expired(self):
        register(client := web.app.test_client(), "pics@example.com")
        add_follow(GROUP, email="pics@example.com")
        db.query("UPDATE artists SET youtube_channel_id = 'UCpic' RETURNING id")
        db.query("""INSERT INTO artists (id, name, youtube_channel_id) VALUES ('other', 'Other', 'UCnone')
                    RETURNING id""")
        reply = mock.Mock(json=lambda: {"items": [{"id": "UCpic", "snippet": {"thumbnails": {
            "default": {"url": "https://yt3.ggpht.com/small"}, "medium": {"url": "https://yt3.ggpht.com/medium"}}}}]})

        def shown():
            web._cache.clear()
            return graph_of(client)["artists"][GROUP]["picture"]

        def age(days):
            db.query("UPDATE channel_pictures SET fetched_at = %(t)s RETURNING channel_id",
                     {"t": db.now() - timedelta(days=days)})

        self.assertIsNone(shown())
        with mock.patch.object(config, "YOUTUBE_API_KEY", "test-key"):
            with mock.patch.object(youtube, "get", return_value=reply) as get:
                self.assertTrue(pipeline.refresh_youtube())
                self.assertTrue(pipeline.refresh_youtube())
            self.assertEqual(get.call_count, 1)
            self.assertEqual(get.call_args.kwargs["params"]["id"], "UCnone,UCpic")
            self.assertEqual(shown(), "https://yt3.ggpht.com/medium")
            age(25)
            with mock.patch.object(youtube, "get", side_effect=RuntimeError("quota")):
                self.assertFalse(pipeline.refresh_youtube())
            self.assertEqual(shown(), "https://yt3.ggpht.com/medium")
            age(31)
            self.assertIsNone(shown())
            with mock.patch.object(youtube, "get", side_effect=RuntimeError("quota")):
                self.assertFalse(pipeline.refresh_youtube())
            self.assertEqual(db.query("SELECT * FROM channel_pictures"), [])
            with mock.patch.object(youtube, "get", return_value=reply):
                youtube.settle()
            self.assertEqual(shown(), "https://yt3.ggpht.com/medium")
            age(25)
            with mock.patch.object(youtube, "get", side_effect=RuntimeError("quota")),                     self.assertLogs("stanner", "WARNING"):
                youtube.settle()
            self.assertIn("channel pictures", youtube.warnings.pop())
        db.purge(["youtube"])
        self.assertIsNone(shown())

    def test_web_failures_are_logged_with_the_reason(self):
        client = web.app.test_client()
        register(client, "logs@example.com")
        down = requests.ConnectionError("too many 503 error responses")
        with mock.patch.object(musicbrainz, "search", side_effect=down), self.assertLogs("stanner.web") as seen:
            self.assertEqual(client.get("/api/search?q=BIGBANG").status_code, 502)
        self.assertIn("search for 'BIGBANG' failed: ConnectionError: too many 503", seen.output[0])
        with mock.patch.object(web, "my_follows", side_effect=RuntimeError("database gone")), \
                self.assertLogs("stanner.web") as seen, self.assertLogs(web.app.logger):
            self.assertEqual(client.get("/api/graph").status_code, 500)
        self.assertIn("unhandled error on GET /api/graph: RuntimeError: database gone", seen.output[0])

    def test_new_artists_get_their_history(self):
        db.insert_events([event("youtube", "old1", "old", "video", "t", "u", published_at=db.now())])
        arts = [{"id": "old", "youtube_channel_id": "UCold"}, {"id": "fresh", "youtube_channel_id": "UCfresh"}]
        pipeline.mark_new("youtube", arts)
        long_ago = {"snippet": {"publishedAt": "2001-01-01T00:00:00Z", "title": "t",
                                "resourceId": {"videoId": "x"}}}
        with mock.patch.object(youtube, "_uploads", return_value=[[long_ago]]):
            rows = youtube.fetch(arts, db.now())
        self.assertEqual([r["artist_id"] for r in rows], ["fresh"])

    def test_accounts(self):
        client = web.app.test_client()
        self.assertIn(b"Create a free account", client.get("/").data)
        self.assertEqual(client.get("/app").headers["Location"], "/login")
        for path, method in (("/api/graph", "get"), ("/api/me", "get"), ("/api/events", "post")):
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
        with client.get("/app") as page:
            self.assertIn(b'<a class="logo" href="/"', page.data)
        home = client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn(b"Open your shelf", home.data)
        self.assertNotIn(b"Create a free account", home.data)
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
    return submit(client, "/register", email=email, password=password, confirm=confirm or password,
                  name="Test Fan", agree="on")


def login(client, email, password=PASSWORD):
    return submit(client, "/login", email=email, password=password)


if __name__ == "__main__":
    unittest.main()
