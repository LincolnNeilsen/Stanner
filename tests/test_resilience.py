import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stanner import config, db, pipeline
from stanner.sources import each, event, musicbrainz, youtube
from tests_support import TestDatabase


def boom(*args, **kwargs):
    raise RuntimeError("service said no to https://x.test/?key=SECRET123")


class EachArtist(unittest.TestCase):
    artists = [{"id": str(n), "name": f"Artist {n}"} for n in range(8)]

    def test_one_failure_keeps_the_rest_and_says_so(self):
        notes = []
        rows = each(self.artists, lambda a: boom() if a["id"] == "2" else [a["id"]], notes)
        self.assertEqual(len(rows), 7)
        self.assertIn("1 of 8 artists failed (Artist 2)", notes[0])
        self.assertNotIn("SECRET123", notes[0])

    def test_total_failure_raises_after_five(self):
        calls = mock.Mock(side_effect=boom)
        with self.assertRaisesRegex(RuntimeError, "3 not tried"):
            each(self.artists, calls, [])
        self.assertEqual(calls.call_count, 5)

    def test_placeholder_keys_count_as_unset(self):
        with mock.patch.dict("os.environ", {"X_KEY": "your-x-key"}):
            self.assertEqual(config.api_key("X_KEY"), "")
        with mock.patch.dict("os.environ", {"X_KEY": "real"}):
            self.assertEqual(config.api_key("X_KEY"), "real")


def lookup(mbid):
    if mbid == "down":
        boom()
    relations = [{"type": "youtube", "url": {"resource": "https://www.youtube.com/user/someone"}}]
    genres = [{"name": "pop", "count": 1}, {"name": "k-pop", "count": 5}]
    return {"id": mbid, "name": mbid.title(), "type": "Group", "relations": relations, "genres": genres}


class ArtistList(unittest.TestCase):
    def setUp(self):
        musicbrainz.warnings.clear()
        self.addCleanup(musicbrainz.warnings.clear)

    def test_failed_lookups_keep_earlier_data(self):
        old = {i: {"id": i, "mbid": i, "name": i.title(), "mb_name": i, "kind": "group",
                   "youtube_channel_id": f"UC{i}"} for i in ("up", "down", "member")}
        links = [{"parent_id": "down", "child_id": "member", "relation": "member", "ended": False}]
        with mock.patch.object(musicbrainz, "lookup", side_effect=lambda m: lookup(m)), \
                mock.patch.object(youtube, "resolve_handle", side_effect=boom):
            arts, kept, _ = musicbrainz.crawl(["up", "down", "new"], {}, old, links)
        self.assertEqual(set(arts), {"up", "down", "member", "new"})
        self.assertEqual(arts["up"]["youtube_channel_id"], "UCup")
        self.assertIsNone(arts["new"]["youtube_channel_id"])
        self.assertEqual(arts["new"]["genres"], ["k-pop", "pop"])
        self.assertEqual(kept, links)
        text = " ".join(musicbrainz.warnings)
        self.assertIn("lookup failed for 1 artists", text)
        self.assertIn("YouTube channel lookup failed", text)
        self.assertNotIn("SECRET123", text)

    def test_everything_down_raises(self):
        with mock.patch.object(musicbrainz, "lookup", side_effect=boom), self.assertRaises(RuntimeError):
            musicbrainz.crawl(["a", "b"], {})


class RunStatus(TestDatabase):
    def run_youtube(self, uploads):
        arts = [{"id": i, "name": i, "youtube_channel_id": f"UC{i}"} for i in ("good", "bad")]
        with mock.patch.object(pipeline.artists_mod, "followed", return_value=arts), \
                mock.patch.object(youtube, "_uploads", side_effect=uploads):
            ok = pipeline.run_source("youtube")
        return ok, db.query("SELECT status, error, watermark FROM ingest_runs ORDER BY started_at DESC")[0]

    def test_partial_run_stores_rows_without_advancing(self):
        item = {"snippet": {"publishedAt": "2026-01-01T00:00:00Z", "title": "t", "resourceId": {"videoId": "v"}}}
        ok, run = self.run_youtube(lambda ch: boom() if ch == "UCbad" else [[item]])
        self.assertFalse(ok)
        self.assertEqual((run["status"], run["watermark"]), ("partial", None))
        self.assertIn("bad", run["error"])
        self.assertNotIn("SECRET123", run["error"])
        self.assertEqual(len(db.query("SELECT * FROM events")), 1)
        self.assertIsNone(db.last_watermark("youtube"))
        self.assertEqual(youtube.warnings, [])

    def test_total_failure_is_an_error(self):
        ok, run = self.run_youtube(boom)
        self.assertFalse(ok)
        self.assertEqual(run["status"], "error")
        self.assertNotIn("SECRET123", run["error"])

    def test_unrecorded_run_is_not_success(self):
        with mock.patch.object(db, "record_run", side_effect=boom):
            with mock.patch.object(pipeline.artists_mod, "followed", return_value=[]):
                self.assertFalse(pipeline.run_source("youtube"))


if __name__ == "__main__":
    unittest.main()
