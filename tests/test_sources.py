import json
import logging
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stanner import config, db
from stanner.sources import jambase, mbevents, musicbrainz, setlistfm, ticketmaster, wikidata, wikimedia, youtube

CHANNEL = "UC" + "a" * 22


def reply(data=None, text=""):
    return mock.Mock(json=lambda: data, text=text)


def http_error(status, body=None):
    r = requests.Response()
    r.status_code = status
    r._content = body if body is not None else b"{}"
    return requests.HTTPError(str(status), response=r)


def patched(case, target, name, value):
    p = mock.patch.object(target, name, value)
    p.start()
    case.addCleanup(p.stop)


class Activities(unittest.TestCase):
    def test_musicbrainz_award_shows_and_festivals_are_kept(self):
        events = [
            {"id": "e1", "name": "Asia Artist Awards 2024", "type": "Award ceremony", "life-span": {"begin": "2024-11-16"}},
            {"id": "e2", "name": "Summer Fest", "type": "Festival", "life-span": {"begin": "2019"}},
            {"id": "e3", "name": "World Tour", "type": "Concert", "life-span": {"begin": "2023-09-07"}},
            {"id": "e4", "name": "Untyped", "type": None, "life-span": {}}]
        pages = [reply({"event-count": 4, "events": events[:2]}), reply({"event-count": 4, "events": events[2:]})]
        patched(self, mbevents.db, "query", mock.Mock(return_value=[{"id": "a", "name": "Ann"}]))
        patched(self, mbevents.db, "store_activities", store := mock.Mock())
        patched(self, mbevents, "_get", get := mock.Mock(side_effect=pages))
        patched(self, sys, "stdout", mock.Mock())
        self.assertEqual(mbevents.fetch([], None), [])
        get.assert_not_called()
        mbevents.settle()
        self.assertEqual(get.call_args_list[1].args[1]["offset"], 2)
        self.assertEqual(store.call_args.args[0], "mbevents")
        self.assertEqual(store.call_args.args[1], [
            {"source": "mbevents", "source_id": "e1", "artist_id": "a", "kind": "award show",
             "title": "Asia Artist Awards 2024", "url": "https://musicbrainz.org/event/e1",
             "happened_on": date(2024, 11, 16)},
            {"source": "mbevents", "source_id": "e2", "artist_id": "a", "kind": "festival",
             "title": "Summer Fest", "url": "https://musicbrainz.org/event/e2", "happened_on": date(2019, 1, 1)}])

    def test_wikidata_awards_are_kept_by_musicbrainz_id(self):
        prize = "http://www.wikidata.org/entity/"
        bindings = [
            {"mbid": {"value": "a"}, "item": {"value": prize + "Q1"}, "itemLabel": {"value": "Golden Disc Awards"},
             "time": {"value": "2019-01-01T00:00:00Z"}},
            {"mbid": {"value": "a"}, "item": {"value": prize + "Q1"}, "itemLabel": {"value": "Golden Disc Awards"},
             "time": {"value": "2019-01-01T00:00:00Z"}},
            {"mbid": {"value": "a"}, "item": {"value": prize + "Q2"}, "itemLabel": {"value": "Asia Artist Awards"}},
            {"mbid": {"value": "a"}, "item": {"value": prize + "Q3"}, "itemLabel": {"value": "Q3"}}]
        patched(self, wikidata.db, "query", mock.Mock(return_value=[{"id": "a", "name": "Ann"}]))
        patched(self, wikidata.db, "store_activities", store := mock.Mock())
        patched(self, wikidata, "get", get := mock.Mock(return_value=reply({"results": {"bindings": bindings}})))
        patched(self, wikidata._limit, "wait", mock.Mock())
        patched(self, sys, "stdout", mock.Mock())
        self.assertEqual(wikidata.fetch([], None), [])
        get.assert_not_called()
        wikidata.settle()
        self.assertIn('"a"', get.call_args.kwargs["params"]["query"])
        self.assertEqual(store.call_args.args[0], "wikidata")
        self.assertEqual(store.call_args.args[1], [
            {"source": "wikidata", "source_id": "Q1:2019-01-01", "artist_id": "a", "kind": "award",
             "title": "Golden Disc Awards", "url": "https://www.wikidata.org/wiki/Q1",
             "happened_on": date(2019, 1, 1)},
            {"source": "wikidata", "source_id": "Q2:", "artist_id": "a", "kind": "award",
             "title": "Asia Artist Awards", "url": "https://www.wikidata.org/wiki/Q2", "happened_on": None}])


class Wikimedia(unittest.TestCase):
    def test_photos_are_found_by_musicbrainz_id_with_their_credit(self):
        file = "http://commons.wikimedia.org/wiki/Special:FilePath/"
        bindings = [{"mbid": {"value": "ann"}, "image": {"value": file + "Ann%20Live.jpg"}},
                    {"mbid": {"value": "bad"}, "image": {"value": file + "Unlicensed.jpg"}}]
        pages = [{"title": "File:Ann Live.jpg", "imageinfo": [{
            "thumburl": "https://upload.wikimedia.org/ann.jpg", "descriptionurl": "https://commons.wikimedia.org/ann",
            "extmetadata": {"Artist": {"value": '<a href="//x">Pat &amp; Co</a> '},
                            "LicenseShortName": {"value": "CC BY 4.0"},
                            "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/4.0"}}}]},
                 {"title": "File:Unlicensed.jpg", "imageinfo": [{"thumburl": "u", "descriptionurl": "p",
                                                                 "extmetadata": {}}]}]
        replies = [reply({"results": {"bindings": bindings}}), reply({"query": {"pages": pages}})]
        patched(self, wikimedia.db, "photos_due", mock.Mock(return_value=["ann", "bad", "none"]))
        patched(self, wikimedia.db, "store_photos", store := mock.Mock())
        patched(self, wikimedia._limit, "wait", mock.Mock())
        patched(self, sys, "stdout", mock.Mock())
        with mock.patch.object(wikimedia, "get", side_effect=replies) as get:
            self.assertEqual(wikimedia.fetch([], None), [])
            get.assert_not_called()
            wikimedia.settle()
        self.assertIn('"ann" "bad" "none"', get.call_args_list[0].kwargs["params"]["query"])
        self.assertEqual(get.call_args_list[1].kwargs["params"]["titles"], "File:Ann Live.jpg|File:Unlicensed.jpg")
        self.assertEqual(store.call_args.args[0], {"bad": None, "none": None, "ann": {
            "url": "https://upload.wikimedia.org/ann.jpg", "page": "https://commons.wikimedia.org/ann",
            "author": "Pat & Co", "license": "CC BY 4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0"}})


class MusicBrainz(unittest.TestCase):
    def setUp(self):
        for cached in (musicbrainz._matches, musicbrainz.genre_names):
            cached.cache_clear()
            self.addCleanup(cached.cache_clear)
        musicbrainz.warnings.clear()
        self.addCleanup(musicbrainz.warnings.clear)
        patched(self, musicbrainz.time, "sleep", mock.Mock())
        patched(self, sys, "stdout", mock.Mock())

    def test_lookup_asks_politely(self):
        with mock.patch.object(musicbrainz, "get", return_value=reply({"id": "x"})) as get:
            self.assertEqual(musicbrainz.lookup("x"), {"id": "x"})
        self.assertIs(get.call_args.kwargs["limiter"], musicbrainz._limit)
        self.assertEqual(get.call_args.kwargs["retries"], 8)

    def test_find_summarizes_an_artist(self):
        artist = {"id": "x", "name": "Native", "type": "Orchestra", "disambiguation": "band",
                  "area": {"name": "Seoul"}, "genres": [{"name": "pop", "count": 2}],
                  "aliases": [{"locale": "ko", "primary": True, "name": "no"},
                              {"locale": "en", "primary": True, "name": "English"}]}
        with mock.patch.object(musicbrainz, "get", side_effect=[reply(artist), None]):
            self.assertEqual(musicbrainz.find("x"), {"mbid": "x", "name": "English", "kind": "other",
                                                     "detail": "band, Seoul", "genres": ["pop"]})
            self.assertIsNone(musicbrainz.find("y"))

    def test_channel_comes_from_the_link_or_the_handle(self):
        def links(*urls, ended=False):
            return {"relations": [{"type": "youtube", "ended": ended, "url": {"resource": u}} for u in urls]}

        handle = "https://youtube.com/@one"
        with mock.patch.object(youtube, "resolve_handle", return_value="UCresolved") as resolve:
            self.assertEqual(musicbrainz._youtube_channel(links(handle, f"https://youtube.com/channel/{CHANNEL}")),
                             CHANNEL)
            self.assertEqual(musicbrainz._youtube_channel(links(handle, "https://youtube.com/@two")), "UCresolved")
            self.assertIsNone(musicbrainz._youtube_channel(links(handle, ended=True)))
            self.assertIsNone(musicbrainz._youtube_channel({"relations": [{"type": "official homepage"}]}))
            self.assertIsNone(musicbrainz._youtube_channel({}))
        resolve.assert_called_once_with("@one")

    def test_member_and_alias_links(self):
        def relation(type_, direction, other="o"):
            return {"type": type_, "direction": direction, "artist": {"id": other}}

        relations = [{"type": "youtube"}, relation("member of band", "backward", "m"),
                     relation("member of band", "forward"), relation("subgroup", "backward", "s"),
                     relation("is person", "forward", "p"), relation("producer", "backward")]
        person = musicbrainz._links({"relations": relations}, "x", "person")
        self.assertEqual([(l["child_id"], l["relation"]) for l in person],
                         [("m", "member"), ("s", "subgroup"), ("p", "alias")])
        self.assertEqual(len(musicbrainz._links({"relations": relations}, "x", "group")), 2)

    def crawl(self, tree, follows=("a",), **options):
        def lookup(mbid):
            if isinstance(tree.get(mbid), Exception):
                raise tree[mbid]
            return {"id": mbid, "name": mbid, "type": "Group", "relations": [
                {"type": "member of band", "direction": "backward", "artist": {"id": c}} for c in tree.get(mbid, [])]}

        with mock.patch.object(musicbrainz, "lookup", side_effect=lookup):
            return musicbrainz.crawl(list(follows), {}, **options)

    def test_crawl_walks_once_and_stops_at_the_depth_limit(self):
        arts, links, raw = self.crawl({"a": ["b", "c"], "b": ["c"], "c": ["a"]})
        self.assertEqual(set(arts), {"a", "b", "c"})
        self.assertEqual(set(raw), {"a", "b", "c"})
        self.assertEqual(len(links), 4)
        with mock.patch.object(config, "MAX_DEPTH", 0):
            self.assertEqual(self.crawl({"a": ["b"]})[1], [])

    def test_artist_limit_is_reported(self):
        with mock.patch.object(config, "MAX_ARTISTS", 1):
            arts, _, _ = self.crawl({"a": ["b"]})
        self.assertEqual(list(arts), ["a"])
        self.assertIn("artist limit of 1", musicbrainz.warnings[0])

    def test_unknown_artist_that_fails_is_skipped(self):
        with self.assertLogs("stanner", logging.WARNING):
            arts, _, _ = self.crawl({"b": requests.ConnectionError("down")}, follows=("a", "b"))
        self.assertEqual(list(arts), ["a"])

    def test_gives_up_after_failures_in_a_row(self):
        names = [str(n) for n in range(9)]
        with self.assertLogs("stanner", logging.WARNING), self.assertRaisesRegex(RuntimeError, "5 MusicBrainz"):
            self.crawl({n: KeyError("bad") for n in names}, follows=names)

    def test_release_groups_are_paged(self):
        pages = [reply({"release-groups": [1, 2], "release-group-count": 3}),
                 reply({"release-groups": [3], "release-group-count": 3})]
        with mock.patch.object(musicbrainz, "get", side_effect=pages) as get:
            self.assertEqual(musicbrainz.release_groups("a"), [1, 2, 3])
        self.assertEqual(get.call_args.kwargs["params"]["offset"], 2)
        with mock.patch.object(musicbrainz, "get",
                               return_value=reply({"release-groups": [], "release-group-count": 9})):
            self.assertEqual(musicbrainz.release_groups("a"), [])

    def test_fetch_marks_future_releases_as_announcements(self):
        groups = [{"id": "old", "title": "Old", "first-release-date": "2001", "primary-type": "Album",
                   "secondary-types": ["Live"]},
                  {"id": "new", "title": "New", "first-release-date": "2999-01-01"},
                  {"id": "undated", "title": "Undated"}]
        with mock.patch.object(musicbrainz, "release_groups", return_value=groups):
            rows = musicbrainz.fetch([{"id": "a"}], None)
        self.assertEqual([r["type"] for r in rows], ["release", "announcement", "release"])
        self.assertEqual(json.loads(rows[0]["payload"])["kinds"], ["Album", "Live"])
        self.assertIsNone(rows[2]["event_time"])


def setlist(sid, date="05-06-2026", songs=2):
    return {"id": sid, "eventDate": date, "url": "u", "tour": {"name": "Tour"},
            "venue": {"name": "Hall", "city": {"name": "Provo", "country": {"code": "US"}}},
            "sets": {"set": [{"song": [{}] * songs}]}}


class SetlistFm(unittest.TestCase):
    def setUp(self):
        patched(self, config, "SETLIST_FM_API_KEY", "test-key")
        setlistfm.warnings.clear()

    def pages(self, *found):
        replies = [None if d is None else reply({"setlist": d[0], "itemsPerPage": 1, "total": d[1]}) for d in found]
        return mock.patch.object(setlistfm, "get", side_effect=replies)

    def test_needs_a_key(self):
        with mock.patch.object(config, "SETLIST_FM_API_KEY", ""), self.assertRaisesRegex(RuntimeError, "not set"):
            setlistfm.fetch([], None)

    def test_key_goes_in_a_header(self):
        with self.pages(([setlist("1")], 1)) as get:
            setlistfm.page("a", 1)
        self.assertEqual(get.call_args.kwargs["headers"]["x-api-key"], "test-key")

    def test_event(self):
        found = setlistfm.to_event(setlist("1"), "a")
        self.assertEqual(found["title"], "Tour @ Hall, Provo")
        self.assertEqual(json.loads(found["payload"])["songs"], 2)
        bare = setlistfm.to_event({"id": "2", "eventDate": "01-01-2026"}, "a")
        self.assertEqual(bare["title"], "Concert @ ?, ?")

    def ids(self, artist, since, *found):
        with self.pages(*found) as get:
            rows = setlistfm.fetch([artist], since)
        return [r["source_id"] for r in rows], get.call_count

    def test_recent_pages_back_to_the_watermark(self):
        since = datetime(2026, 5, 1, tzinfo=timezone.utc)
        new, old = setlist("new"), setlist("old", "01-01-2020")
        self.assertEqual(self.ids({"id": "a"}, since, ([new], 3), ([old], 3)), (["new"], 2))
        self.assertEqual(self.ids({"id": "a"}, since, ([new], 1)), (["new"], 1))
        self.assertEqual(self.ids({"id": "a"}, None, ([new], 9)), (["new"], 1))
        self.assertEqual(self.ids({"id": "a"}, since, None), ([], 1))
        self.assertEqual(self.ids({"id": "a"}, since, ([], 0)), ([], 1))

    def test_new_artists_are_seeded_in_full(self):
        found = self.ids({"id": "a", "backfill": True}, None, ([setlist("1")], 2), ([setlist("2")], 2))
        self.assertEqual(found, (["1", "2"], 2))

    def test_seeding_stops(self):
        for pages, count in (((None,), 0), ((([], 0),), 0)):
            with self.pages(*pages):
                self.assertEqual(len(setlistfm.seed_fetch("a")), count)
        with mock.patch.object(setlistfm, "SEED_MAX_PAGES", 2), self.pages(([setlist("1")], 9), ([setlist("2")], 9)):
            self.assertEqual(len(setlistfm.seed_fetch("a")), 2)


class Ticketmaster(unittest.TestCase):
    def test_needs_a_key(self):
        with mock.patch.object(config, "TICKETMASTER_API_KEY", ""), self.assertRaisesRegex(RuntimeError, "not set"):
            ticketmaster.fetch([], None)

    def test_start_time(self):
        def when(start):
            found = ticketmaster._when({"dates": {"start": start}})
            return found and found.isoformat()

        self.assertEqual(when({"dateTime": "2026-12-03T19:00:00Z"}), "2026-12-03T19:00:00+00:00")
        self.assertEqual(when({"localDate": "2026-12-03"}), "2026-12-03T00:00:00+00:00")
        self.assertIsNone(when({}))

    def test_only_shows_naming_the_artist(self):
        def show(sid, *names):
            return {"id": sid, "name": sid, "_embedded": {"attractions": [{"name": n} for n in names]}}

        found = {"_embedded": {"events": [show("yes", "BAND"), show("no", "Tribute"), {"id": "bare", "name": "bare"}]}}
        with mock.patch.object(config, "TICKETMASTER_API_KEY", "test-key"), \
                mock.patch.object(ticketmaster, "get", side_effect=[reply(found), reply({})]):
            rows = ticketmaster.fetch([{"id": "a", "name": "Band"}, {"id": "b", "name": "Other"}], None)
        self.assertEqual([r["source_id"] for r in rows], ["a:yes"])
        self.assertIsNone(json.loads(rows[0]["payload"])["price_min"])


def video(sid, published, title="t"):
    return {"snippet": {"publishedAt": published, "title": title, "resourceId": {"videoId": sid}}}


class YouTube(unittest.TestCase):
    def setUp(self):
        patched(self, config, "YOUTUBE_API_KEY", "test-key")
        youtube.warnings.clear()

    def test_needs_a_key(self):
        with mock.patch.object(config, "YOUTUBE_API_KEY", ""):
            for call in (lambda: youtube.resolve_handle("@a"), lambda: youtube.seed_fetch("UCa"),
                         lambda: youtube.refresh([])):
                with self.assertRaisesRegex(RuntimeError, "not set"):
                    call()

    def test_handles(self):
        for handle, params in (("@a", {"forHandle": "@a"}), ("user/bob", {"forUsername": "bob"}),
                               ("c/name", {"forHandle": "@name"})):
            with mock.patch.object(youtube, "get", return_value=reply({"items": [{"id": "UC1"}]})) as get:
                self.assertEqual(youtube.resolve_handle(handle), "UC1")
            self.assertEqual(get.call_args.kwargs["params"], {"part": "id", **params})
            self.assertEqual(get.call_args.kwargs["headers"], {"X-Goog-Api-Key": "test-key"})
        with mock.patch.object(youtube, "get", return_value=reply({})):
            self.assertIsNone(youtube.resolve_handle("@a"))

    def test_uploads_are_paged_and_private_videos_dropped(self):
        pages = [reply({"items": [video("1", "2026-01-02T00:00:00Z")], "nextPageToken": "n"}),
                 reply({"items": [video("2", "2026-01-01T00:00:00Z", "Private video")]})]
        with mock.patch.object(youtube, "get", side_effect=pages):
            items = youtube.seed_fetch("UCabc")
        self.assertEqual([r["source_id"] for r in youtube.seed_events(items, "a", "UCabc")], ["1"])

    def test_missing_channel_is_logged(self):
        with mock.patch.object(youtube, "get", return_value=None), self.assertLogs("stanner", logging.WARNING):
            self.assertEqual(youtube.seed_fetch("UCgone"), [])

    def test_recent_stops_at_the_watermark(self):
        since = datetime(2026, 1, 1, tzinfo=timezone.utc)
        new, old = video("new", "2026-02-01T00:00:00Z"), video("old", "2025-01-01T00:00:00Z")

        def run(since, *pages):
            with mock.patch.object(youtube, "get", side_effect=[reply(p) for p in pages]) as get:
                rows = youtube.fetch([{"id": "a", "youtube_channel_id": "UCa"}, {"id": "none",
                                      "youtube_channel_id": None}], since)
            return [r["source_id"] for r in rows], get.call_count

        self.assertEqual(run(since, {"items": [new], "nextPageToken": "n"}, {"items": [old], "nextPageToken": "m"}),
                         (["new"], 2))
        self.assertEqual(run(None, {"items": [new], "nextPageToken": "n"}), (["new"], 1))


class JamBaseParsing(unittest.TestCase):
    def setUp(self):
        patched(self, config, "JAMBASE_API_KEY", "test-key")

    def test_times(self):
        self.assertIsNone(jambase._when(None, None))
        self.assertEqual(jambase._when("2026-01-01T10:00:00Z", "America/Denver").isoformat(),
                         "2026-01-01T10:00:00+00:00")

    def upcoming(self, outcome):
        with mock.patch.object(jambase, "get", side_effect=[outcome]):
            return jambase._upcoming("a")

    def test_unrecognized_errors_are_raised(self):
        self.assertEqual(self.upcoming(reply({"artist": {}})), [])
        self.assertEqual(self.upcoming(http_error(404, b'{"errors":[{"code":"no_lookup_results"}]}')), [])
        for error in (http_error(404, b"not json"), http_error(400, b'{"errors":[{"code":"other"}]}'),
                      http_error(500), requests.HTTPError("no reply")):
            with self.assertRaises(requests.HTTPError):
                self.upcoming(error)

    def test_needs_a_key(self):
        with mock.patch.object(config, "JAMBASE_API_KEY", ""), self.assertRaisesRegex(RuntimeError, "not set"):
            jambase.fetch([], None)

    def fetch(self, ids, *outcomes):
        jambase.warnings.clear()
        self.addCleanup(jambase.warnings.clear)

        def query(sql, params=None):
            return [{"n": 0}] if "COUNT" in sql else []

        with mock.patch.object(db, "query", side_effect=query), mock.patch.object(jambase, "get", side_effect=outcomes):
            return jambase.fetch([{"id": i, "depth": 0} for i in ids], None)

    def test_one_bad_artist_does_not_stop_the_rest(self):
        good = reply({"artist": {"events": [{"identifier": "1", "name": "S"}]}})
        with self.assertLogs("stanner", logging.WARNING):
            rows = self.fetch(["a", "b"], reply({}), good)
        self.assertEqual(len(rows), 1)
        self.assertIn("1 artists failed", jambase.warnings[0])
        self.assertNotIn("not tried", jambase.warnings[0])

    def test_rate_limit_stops_early(self):
        good = reply({"artist": {"events": []}})
        with self.assertLogs("stanner", logging.WARNING):
            self.fetch(["a", "b", "c"], good, http_error(429))
        self.assertIn("stopped early, 1 not tried", jambase.warnings[0])


if __name__ == "__main__":
    unittest.main()
