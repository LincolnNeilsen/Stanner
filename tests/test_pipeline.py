import json
import logging
import runpy
import sys
import tempfile
import types
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from stanner import artists, config, db, pipeline, seed
from stanner.sources import event, musicbrainz, setlistfm, youtube
from tests_support import TestDatabase

ARTS = {i: {"id": i, "mbid": i, "name": i.title(), "mb_name": i, "kind": "group", "youtube_channel_id": f"UC{i}",
            "genres": []} for i in ("g", "m")}
LINKS = [{"parent_id": "g", "child_id": "m", "relation": "member", "ended": False},
         {"parent_id": "m", "child_id": "g", "relation": "member", "ended": False},
         {"parent_id": "g", "child_id": "missing", "relation": "member", "ended": False}]


class Files(TestDatabase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for target, name, value in (
                (artists, "CACHE", self.folder / "cache" / "followed.json"),
                (config, "CACHE_DIR", self.folder / "cache"),
                (seed, "RAW", self.folder / "raw"),
                (seed, "MANIFEST", self.folder / "raw" / "manifest.json"),
                (config, "load_follows", lambda: {"follow": ["g"], "overrides": {}}),
                (sys, "stdout", mock.Mock())):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def crawl(self, **options):
        return mock.patch.object(musicbrainz, "crawl", return_value=(ARTS, LINKS, {"g": {}}), **options)


class ArtistCache(Files):
    def test_cache_holds_the_tree_for_offline_runs(self):
        with self.assertRaisesRegex(RuntimeError, "No local artist cache"):
            artists.followed(offline=True)
        tree = artists.write_cache(ARTS, LINKS, ["g"])
        self.assertEqual([(a["id"], a["depth"], a["parent_name"]) for a in tree], [("g", 0, None), ("m", 1, "G")])
        self.assertEqual(artists.followed(offline=True), tree)


class Pipeline(Files):
    def runs(self):
        return db.query("SELECT status, error FROM ingest_runs ORDER BY started_at DESC")

    def test_nobody_to_follow(self):
        with mock.patch.object(config, "load_follows", return_value={"follow": [], "overrides": {}}), \
                self.assertRaisesRegex(RuntimeError, "no followed artists"):
            pipeline.refresh_artist_tree(False)

    def test_dry_run_writes_nothing(self):
        found = [event("musicbrainz", "rg", "g", "release", "Album", "u")]
        with self.crawl(), mock.patch.object(musicbrainz, "fetch", return_value=found):
            self.assertTrue(pipeline.run_source("musicbrainz", dry_run=True))
        self.assertEqual(db.query("SELECT * FROM events"), [])
        self.assertEqual(self.runs(), [])
        saved = json.loads((self.folder / "cache" / "dryrun_musicbrainz.json").read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["source_id"], "rg")

    def test_dry_run_does_not_hide_a_crawl_failure(self):
        with mock.patch.object(musicbrainz, "crawl", side_effect=RuntimeError("down")), \
                self.assertRaises(RuntimeError):
            pipeline.refresh_artist_tree(True)

    def test_failed_crawl_keeps_the_stored_list(self):
        self.addCleanup(musicbrainz.warnings.clear)
        db.load_rows("seed_follows", [{"mbid": "kept"}], db.FOLLOW_FIELDS, truncate=True)
        db.load_rows("artists", [{"id": "kept", "name": "Kept"}], db.ARTIST_FIELDS, truncate=False)
        with mock.patch.object(musicbrainz, "crawl", side_effect=RuntimeError("down")), \
                mock.patch.object(musicbrainz, "fetch", return_value=[]) as fetch, \
                self.assertLogs("stanner", logging.WARNING):
            self.assertFalse(pipeline.run_source("musicbrainz"))
        self.assertEqual([a["id"] for a in fetch.call_args.args[0]], ["kept"])
        self.assertEqual(self.runs()[0]["status"], "partial")
        self.assertIn("kept the existing one", self.runs()[0]["error"])

    def test_second_run_fetches_since_the_watermark(self):
        with self.crawl(), mock.patch.object(musicbrainz, "fetch", return_value=[]) as fetch:
            self.assertTrue(pipeline.run_source("musicbrainz"))
            self.assertIsNone(fetch.call_args.args[1])
            first = db.last_watermark("musicbrainz")
            self.assertTrue(pipeline.run_source("musicbrainz"))
            self.assertEqual(fetch.call_args.args[1], first - timedelta(days=config.OVERLAP_DAYS))
            self.assertTrue(all(a["backfill"] for a in fetch.call_args.args[0]))
            self.assertTrue(pipeline.run_source("musicbrainz", full=True))
            self.assertIsNone(fetch.call_args.args[1])

    def test_refresh_with_nothing_found_deletes_the_batch(self):
        old = db.now() - timedelta(days=40)
        db.insert_events([{**event("youtube", "gone", "g", "video", "t", "u", published_at=old), "ingested_at": old}])
        with mock.patch.object(youtube, "refresh", return_value=[]):
            self.assertTrue(pipeline.refresh_youtube())
        self.assertEqual(db.query("SELECT * FROM events"), [])


ITEM = {"snippet": {"publishedAt": "2026-01-01T00:00:00Z", "title": "Song MV", "resourceId": {"videoId": "v"}}}
SHOW = {"id": "s", "eventDate": "01-01-2026"}
GROUP = {"id": "rg", "title": "Album", "first-release-date": "2020-01-01"}


class Seed(Files):
    def test_needs_follows_and_raw_files(self):
        with mock.patch.object(config, "load_follows", return_value={"follow": [], "overrides": {}}), \
                self.assertRaises(SystemExit):
            seed.fetch()
        with self.assertRaisesRegex(SystemExit, "No raw seed data"):
            seed.load()

    def test_fetch_saves_once_then_load_stores(self):
        with self.crawl(), mock.patch.object(musicbrainz, "release_groups", return_value=[GROUP]) as groups, \
                mock.patch.object(youtube, "seed_fetch", return_value=[ITEM]) as videos, \
                mock.patch.object(setlistfm, "seed_fetch", return_value=[SHOW]) as shows:
            seed.fetch()
            first = seed.MANIFEST.read_text()
            seed.fetch()
        self.assertEqual((groups.call_count, videos.call_count, shows.call_count), (2, 2, 2))
        self.assertEqual(seed.MANIFEST.read_text(), first)
        seed.load()
        counts = {r["source"]: r["n"] for r in db.query("SELECT source, COUNT(*) AS n FROM events GROUP BY 1")}
        self.assertEqual(counts, {"musicbrainz": 1, "youtube": 1, "setlistfm": 1})
        self.assertIsNotNone(db.last_watermark("youtube"))
        self.assertEqual([r["mbid"] for r in db.query("SELECT mbid FROM seed_follows")], ["g"])

    def test_a_source_left_out_gets_no_watermark(self):
        with self.crawl(), mock.patch.object(musicbrainz, "release_groups") as groups:
            seed.fetch(())
        groups.assert_not_called()
        seed.load()
        self.assertIsNone(db.last_watermark("youtube"))
        self.assertEqual(db.query("SELECT SUM(rows_fetched) AS n FROM ingest_runs")[0]["n"], 0)


class CopyFromBigQuery(Files):
    def run_script(self, tables):
        def client(**options):
            def run(sql):
                name = sql.split("`")[1].rsplit(".", 1)[1]
                return mock.Mock(result=lambda: tables.get(name, []))

            return mock.Mock(query=run)

        bigquery = types.SimpleNamespace(Client=client)
        cloud = types.SimpleNamespace(bigquery=bigquery)
        modules = {"google": types.SimpleNamespace(cloud=cloud), "google.cloud": cloud,
                   "google.cloud.bigquery": bigquery}
        with mock.patch.dict(sys.modules, modules), mock.patch.dict("os.environ", {"GCP_PROJECT": "test"}), \
                mock.patch.object(sys, "path", list(sys.path)), self.assertRaises(SystemExit) as stop:
            runpy.run_path(str(ROOT / "scripts" / "copy_from_bigquery.py"), run_name="__main__")
        return stop.exception.code

    def test_copies_and_checks_counts(self):
        video = {**event("youtube", "v", "g", "video", "t", "u", published_at=db.now()), "payload": "{}"}
        tables = {"artists": [{"id": "g", "name": "G"}], "events": [video, video],
                  "artist_links": [LINKS[0]], "seed_follows": [{"mbid": "g"}]}
        self.assertEqual(self.run_script(tables), 0)
        self.assertEqual(self.run_script(tables), 0)
        self.assertEqual(len(db.query("SELECT * FROM events")), 1)

    def test_a_short_count_fails(self):
        with mock.patch.object(db, "replace_artists"):
            self.assertEqual(self.run_script({"artists": [{"id": "g"}]}), 1)


if __name__ == "__main__":
    unittest.main()
