import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stanner import config, db, pipeline
from stanner.sources import jambase
from tests_support import TestDatabase

ARTISTS = [{"id": "a", "depth": 0}, {"id": "b", "depth": 0}, {"id": "child", "depth": 1}]


def concert(number: int, **extra) -> dict:
    return {"identifier": f"jambase:{number}", "name": f"Show {number}", "url": f"https://jambase.test/{number}",
            "startDate": (db.now() + timedelta(days=number)).isoformat(), "eventStatus": "scheduled",
            "location": {"name": "Hall", "address": {"addressLocality": "Provo",
                                                     "addressCountry": {"identifier": "US", "name": "United States",
                                                                        "alternateName": "USA"}}}, **extra}


def reply(*events):
    r = requests.Response()
    r.status_code = 200
    r.json = lambda: {"success": True, "artist": {"events": list(events)}}
    return r


def failure(status: int, code: str):
    r = requests.Response()
    r.status_code = status
    r.json = lambda: {"success": False, "errors": [{"code": code}]}
    return requests.HTTPError(code, response=r)


class JamBase(TestDatabase):
    def setUp(self):
        super().setUp()
        patches = [mock.patch.object(config, "JAMBASE_API_KEY", "test-key"),
                   mock.patch.object(config, "JAMBASE_MONTHLY_CAP", 10),
                   mock.patch.object(pipeline.artists_mod, "followed", return_value=ARTISTS)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_with(self, *replies):
        with mock.patch.object(jambase, "get", side_effect=replies) as get:
            ok = pipeline.run_source("jambase")
        return ok, get

    def stored(self):
        return [r["title"] for r in db.query("SELECT title FROM events ORDER BY title")]

    def make_due(self):
        db.query("UPDATE api_calls SET called_at = called_at - interval '8 days' RETURNING ok")

    def test_direct_follows_weekly_with_updates_and_removals(self):
        ticket = "https://tickets.test/1?ref=keep"
        ok, get = self.run_with(reply(concert(1, offers=[{"url": ticket}]), concert(2)), reply())
        self.assertTrue(ok)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer test-key")
        self.assertNotIn("test-key", get.call_args.args[0])
        row = db.query("SELECT url, payload FROM events WHERE title = 'Show 1'")[0]
        self.assertEqual((row["url"], row["payload"]["country"]), (ticket, "US"))

        self.assertEqual(self.run_with()[1].call_count, 0)

        self.make_due()
        self.run_with(reply(concert(1, name="Show 1", eventStatus="cancelled")), reply())
        self.assertEqual(self.stored(), ["Show 1"])
        self.assertEqual(db.query("SELECT payload->>'status' AS s FROM events")[0]["s"], "cancelled")

    def test_cap_counts_every_attempt(self):
        with mock.patch.object(config, "JAMBASE_MONTHLY_CAP", 1):
            self.assertEqual(self.run_with(reply(concert(1)))[1].call_count, 1)
            self.make_due()
            self.assertEqual(self.run_with()[1].call_count, 0)
        note = db.query("SELECT error FROM ingest_runs ORDER BY started_at DESC LIMIT 1")[0]["error"]
        self.assertIn("call cap", note)

    def test_unknown_artist_is_not_an_error(self):
        ok, _ = self.run_with(failure(400, "identifier_invalid"), reply(concert(3)))
        self.assertTrue(ok)
        self.assertEqual(self.stored(), ["Show 3"])
        self.assertEqual(self.run_with()[1].call_count, 0)

    def test_bad_key_fails_once_and_retries_later(self):
        ok, get = self.run_with(failure(401, "unauthorized"))
        self.assertFalse(ok)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(self.run_with(reply(), reply())[1].call_count, 2)

    def test_start_times_are_local_to_the_venue(self):
        def start(text, zone="America/New_York"):
            show = concert(1, startDate=text)
            show["location"]["address"]["x-timezone"] = zone
            return jambase.to_event(show, "a")["event_time"].isoformat()

        self.assertEqual(start("2026-12-08T19:00:00"), "2026-12-08T19:00:00-05:00")
        self.assertEqual(start("2026-12-08"), "2026-12-08T00:00:00+00:00")
        self.assertEqual(start("2026-12-08T19:00:00", "Not/AZone"), "2026-12-08T19:00:00+00:00")

    def test_dry_run_spends_nothing(self):
        with mock.patch.object(jambase, "get") as get:
            self.assertTrue(pipeline.run_source("jambase", dry_run=True))
        get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
