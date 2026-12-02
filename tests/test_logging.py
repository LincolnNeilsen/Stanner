import logging
import sys
import unittest
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stanner import log
from stanner.sources import each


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


if __name__ == "__main__":
    unittest.main()
