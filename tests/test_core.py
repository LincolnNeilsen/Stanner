import importlib
import logging
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from stanner import __main__ as cli
from stanner import config, db, http, log, pipeline, seed
from stanner.classify import classify_video
from stanner.sources import number, parse_date


def temp_dir(case) -> Path:
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    return Path(folder.name)


class Classify(unittest.TestCase):
    def test_titles(self):
        for title, kind in (("Song Official MV", "release"), ("Song M/V", "release"),
                            ("Album Teaser", "announcement"), ("MV Teaser Reaction", "video"),
                            ("Behind the scenes", "video"), ("Just chatting", "video"), (None, "video")):
            self.assertEqual(classify_video(title), kind, title)


class Values(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(number("2.5"), 2.5)
        self.assertIsNone(number(None))
        self.assertIsNone(number("free"))

    def test_partial_dates(self):
        self.assertEqual(parse_date("2026").isoformat(), "2026-01-01T00:00:00+00:00")
        self.assertEqual(parse_date("2026-03").isoformat(), "2026-03-01T00:00:00+00:00")
        self.assertEqual(parse_date("2026-03-04").isoformat(), "2026-03-04T00:00:00+00:00")
        for bad in ("", None, "soon", "2026-13-01"):
            self.assertIsNone(parse_date(bad), bad)


class Follows(unittest.TestCase):
    def test_missing_file_means_nobody(self):
        with mock.patch.object(config, "FOLLOWS_FILE", temp_dir(self) / "none.toml"):
            self.assertEqual(config.load_follows(), {"follow": [], "overrides": {}})

    def test_follow_flag_and_overrides(self):
        path = temp_dir(self) / "follows.toml"
        path.write_text('[[artist]]\nmbid = " a "\nname = "Alias"\n\n[[artist]]\nmbid = "b"\nfollow = false\n',
                        encoding="utf-8")
        with mock.patch.object(config, "FOLLOWS_FILE", path):
            self.assertEqual(config.load_follows(), {"follow": ["a"], "overrides": {"a": {"name": "Alias"}, "b": {}}})


class UserAgent(unittest.TestCase):
    def test_an_empty_setting_falls_back_to_the_default(self):
        self.addCleanup(importlib.reload, config)
        for value in ("", "  "):
            with mock.patch.dict("os.environ", {"MUSICBRAINZ_USER_AGENT": value}):
                importlib.reload(config)
            self.assertTrue(config.USER_AGENT.startswith("Stanner/"))
        with mock.patch.dict("os.environ", {"MUSICBRAINZ_USER_AGENT": "Mine/1 (me.test)"}):
            importlib.reload(config)
        self.assertEqual(config.USER_AGENT, "Mine/1 (me.test)")


class Http(unittest.TestCase):
    def test_sessions_are_shared_per_retry_setting(self):
        self.assertIs(http.session(1, 1), http.session(1, 1))
        self.assertIsNot(http.session(1, 1), http.session(2, 1))
        self.assertEqual(http.session(1, 1).headers["User-Agent"], config.USER_AGENT)

    def test_limiter_waits_only_when_called_too_soon(self):
        limit = http.RateLimiter(5)
        with mock.patch.object(http.time, "monotonic", side_effect=[100, 100, 102, 105, 200, 200]), \
                mock.patch.object(http.time, "sleep") as sleep:
            limit.wait()
            limit.wait()
            limit.wait()
        sleep.assert_called_once_with(3)

    def test_get_returns_the_reply_and_can_allow_404(self):
        ok, missing = requests.Response(), requests.Response()
        ok.status_code, missing.status_code = 200, 404
        limiter = mock.Mock()
        with mock.patch.object(requests.Session, "get", side_effect=[ok, missing, missing]):
            self.assertIs(http.get("https://x.test", limiter=limiter), ok)
            self.assertIsNone(http.get("https://x.test", ok404=True))
            with self.assertRaises(requests.HTTPError):
                http.get("https://x.test")
        limiter.wait.assert_called_once_with()


class LogSetup(unittest.TestCase):
    def setUp(self):
        logger = logging.getLogger("stanner")
        saved = logger.handlers[:], logger.level, sys.excepthook
        logger.handlers.clear()

        def restore():
            for handler in logger.handlers:
                handler.close()
            logger.handlers[:], sys.excepthook = saved[0], saved[2]
            logger.setLevel(saved[1])

        self.addCleanup(restore)
        self.logger = logger

    def test_writes_a_redacted_file_and_sets_up_once(self):
        folder = temp_dir(self)
        with mock.patch.object(config, "DATA_DIR", folder), mock.patch("sys.stderr"):
            log.setup("t")
            log.setup("t")
            self.assertEqual(len(self.logger.handlers), 2)
            self.logger.error("failed https://x.test/?key=SECRET123")
        text = (folder / "logs" / "t.log").read_text(encoding="utf-8")
        self.assertIn("key=***", text)
        self.assertNotIn("SECRET123", text)

    def test_falls_back_to_the_console(self):
        blocker = temp_dir(self) / "file"
        blocker.write_text("x")
        with mock.patch.object(config, "DATA_DIR", blocker), mock.patch("sys.stderr"):
            log.setup("t")
        self.assertEqual(len(self.logger.handlers), 1)

    def test_unhandled_errors_are_logged_but_interrupts_are_not(self):
        with self.assertLogs("stanner", logging.CRITICAL) as seen:
            log._crash(ValueError, ValueError("broke"), None)
        self.assertIn("unhandled error: ValueError: broke", seen.output[0])
        with mock.patch.object(sys, "__excepthook__") as default, self.assertNoLogs("stanner"):
            log._crash(KeyboardInterrupt, KeyboardInterrupt(), None)
        default.assert_called_once()


class CommandLine(unittest.TestCase):
    def run_cli(self, *args):
        with mock.patch.object(sys, "argv", ["stanner", *args]), mock.patch.object(log, "setup"), \
                mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            cli.main()

    def exit_code(self, *args):
        with self.assertRaises(SystemExit) as stop:
            self.run_cli(*args)
        return stop.exception.code

    def test_setup(self):
        with mock.patch.object(db, "setup") as setup:
            self.run_cli("setup")
        setup.assert_called_once_with()

    def test_run(self):
        with mock.patch.object(pipeline, "run_source", side_effect=[True, True]) as run:
            self.assertEqual(self.exit_code("run", "youtube", "jambase", "--dry-run", "--full"), 0)
        run.assert_called_with("jambase", dry_run=True, full=True)
        with mock.patch.object(pipeline, "run_source", side_effect=[True, False]):
            self.assertEqual(self.exit_code("run", "youtube", "jambase"), 1)
        self.assertEqual(self.exit_code("run", "nowhere"), 2)

    def test_refresh_youtube(self):
        for ok, code in ((True, 0), (False, 1)):
            with mock.patch.object(pipeline, "refresh_youtube", return_value=ok):
                self.assertEqual(self.exit_code("refresh-youtube"), code)

    def test_purge_asks_first(self):
        with mock.patch.object(db, "purge", return_value=3) as purge:
            with mock.patch("builtins.input", return_value="n"):
                self.assertEqual(self.exit_code("purge", "youtube"), "aborted")
            purge.assert_not_called()
            with mock.patch("builtins.input", return_value=" Y "):
                self.run_cli("purge", "youtube")
            self.run_cli("purge", "jambase", "--yes")
        self.assertEqual([c.args[0] for c in purge.call_args_list], [["youtube"], ["jambase"]])

    def test_seed(self):
        with mock.patch.object(seed, "fetch") as fetch, mock.patch.object(seed, "load") as load:
            self.run_cli("seed", "fetch", "--sources", "youtube")
            self.run_cli("seed", "load")
        fetch.assert_called_once_with(("youtube",))
        load.assert_called_once_with()

    def test_runs_as_a_module(self):
        with mock.patch.object(sys, "argv", ["stanner"]), mock.patch("sys.stderr"), \
                mock.patch.dict(sys.modules), self.assertRaises(SystemExit):
            sys.modules.pop("stanner.__main__")
            runpy.run_module("stanner", run_name="__main__")


if __name__ == "__main__":
    unittest.main()
