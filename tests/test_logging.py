import logging
import sys
import unittest
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stanner import log
from stanner.sources import each, musicbrainz


def refused(*args):
    response = requests.Response()
    response.status_code = 403
    response._content = b'{"error": "quotaExceeded",\n "link": "https://x.test/?key=SECRET123"}'
    raise requests.HTTPError("403 for https://x.test/?apikey=SECRET123", response=response)


class Logging(unittest.TestCase):
    def test_failures_log_the_reason_without_keys(self):
        with self.assertLogs("stanner", logging.WARNING) as seen, self.assertRaises(RuntimeError):
            each([{"id": "1", "name": "Artist"}], refused, [])
        text = log.Redacting().format(seen.records[0])
        self.assertIn("failed for Artist (1)", text)
        self.assertIn("quotaExceeded", text)
        self.assertNotIn("SECRET123", text)
        self.assertNotIn("\n", text)

    def test_bugs_keep_their_traceback(self):
        with self.assertLogs("stanner", logging.WARNING) as seen, self.assertRaises(RuntimeError):
            each([{"id": "1"}], lambda a: a["missing"], [])
        text = log.Redacting().format(seen.records[0])
        self.assertIn("Traceback", text)
        self.assertIn("KeyError", text)


class SearchRetries(unittest.TestCase):
    def attempt(self, *replies):
        with mock.patch.object(musicbrainz, "get", side_effect=replies) as get, \
                mock.patch.object(musicbrainz.time, "sleep") as sleep:
            try:
                result = musicbrainz._quick("https://mb.test", {})
            except requests.RequestException as e:
                result = e
        return result, get.call_count, [c.args[0] for c in sleep.call_args_list]

    def test_busy_service_is_retried_with_pauses(self):
        busy = requests.exceptions.RetryError("too many 503 error responses")
        with self.assertLogs("stanner", logging.WARNING):
            self.assertEqual(self.attempt(busy, busy, "ok"), ("ok", 3, [1.0, 2.0]))
            self.assertEqual(self.attempt(*[busy] * 4), (busy, 4, [1.0, 2.0, 3.0]))

    def test_a_bad_request_is_not_retried(self):
        response = requests.Response()
        response.status_code = 400
        bad = requests.HTTPError("400", response=response)
        self.assertEqual(self.attempt(bad), (bad, 1, []))


class SearchGenres(unittest.TestCase):
    def setUp(self):
        for cached in (musicbrainz._matches, musicbrainz.genre_names):
            cached.cache_clear()
            self.addCleanup(cached.cache_clear)
        tags = [{"count": 4, "name": "k-pop"}, {"count": 3, "name": "kpop"}, {"count": 2, "name": "yg family"},
                {"count": 1, "name": "pop"}, {"count": 1, "name": "hip hop"}, {"count": 0, "name": "rock"}]
        artists = {"artists": [{"id": "1", "name": "BIGBANG", "type": "Group", "tags": tags},
                               {"id": "2", "name": "Untagged"}]}
        self.found = mock.Mock(json=lambda: artists)
        self.genres = mock.Mock(text="hip hop\nk-pop\npop\nrock\n")

    def test_only_real_genres_most_voted_first(self):
        with mock.patch.object(musicbrainz, "get", side_effect=[self.found, self.genres]):
            results = musicbrainz.search("bigbang")
        self.assertEqual([r["genres"] for r in results], [["k-pop", "hip hop"], []])
        self.assertNotIn("tags", results[0])

    def test_search_still_works_without_the_genre_list(self):
        down = requests.ConnectionError("down")
        with mock.patch.object(musicbrainz, "get", side_effect=[self.found, *[down] * 4]), \
                mock.patch.object(musicbrainz.time, "sleep"), self.assertLogs("stanner", logging.WARNING):
            self.assertEqual(musicbrainz.search("bigbang")[0]["genres"], [])
        with mock.patch.object(musicbrainz, "get", side_effect=[self.genres]):
            self.assertEqual(musicbrainz.search("bigbang")[0]["genres"], ["k-pop", "hip hop"])


if __name__ == "__main__":
    unittest.main()
