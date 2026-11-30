"""Run: python -m unittest discover tests"""

import sys
import traceback
import unittest
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stanner import http  # noqa: E402

URL = "https://example.test/events.json?apikey=SECRET123&size=1"


class RedactKeys(unittest.TestCase):
    def check(self, **fake):
        with mock.patch.object(requests.Session, "get", **fake):
            try:
                http.get(URL)
            except requests.RequestException:
                text = traceback.format_exc()
            else:
                self.fail("expected an error")
        self.assertNotIn("SECRET123", text)
        self.assertIn("apikey=***&size=1", text)

    def test_http_error(self):
        r = requests.Response()
        r.status_code, r.url, r.reason = 401, URL, "Unauthorized"
        self.check(return_value=r)

    def test_connection_error_with_chained_cause(self):
        def boom(*a, **k):
            try:
                raise OSError(f"Max retries exceeded with url: {URL}")
            except OSError as e:
                raise requests.ConnectionError(str(e))

        self.check(side_effect=boom)


if __name__ == "__main__":
    unittest.main()
