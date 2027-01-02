"""The owner gets one email per stop. Comments, new issues and closing send mail; labels don't."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import stop_notice as sn

HOUR = 3600


class FakeGitHub:
    def __init__(self):
        self.issue, self.mails = None, []

    def request(self, method, url, headers=None, timeout=None, params=None, json=None):
        path = url.split("/repos/me/Whoop")[1]
        reply = None
        if (method, path) == ("GET", "/issues"):
            assert params == {"labels": "whoop-stop", "state": "all"}
            reply = [self.issue] if self.issue else []
        elif (method, path) == ("POST", "/issues"):
            self.issue = reply = {"number": 7, "labels": [{"name": n} for n in json["labels"]]}
            self.mails.append(json["body"])
        elif (method, path) == ("POST", "/issues/7/comments"):
            self.mails.append(json["body"])
        elif (method, path) == ("POST", "/issues/7/labels"):
            self.issue["labels"] += [{"name": n} for n in json["labels"]]
        elif method == "DELETE" and path.startswith("/issues/7/labels/"):
            gone = unquote(path.rsplit("/", 1)[1])
            self.issue["labels"] = [x for x in self.issue["labels"] if x["name"] != gone]
        else:
            raise AssertionError((method, path))
        return mock.Mock(content=b"x", json=lambda: reply, raise_for_status=lambda: None)


class StopNotice(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.data, self.gh, self.now = Path(d.name), FakeGitHub(), 1_000_000.0
        (self.data / "raw").mkdir()

    def run_day(self, status, days=1):
        """Two runs a day, like the schedule."""
        for _ in range(days):
            for gap in (21.5, 2.5):
                self.now += gap * HOUR
                if status:
                    (self.data / "whoop.status").write_text(status)
                else:
                    (self.data / "whoop.status").unlink(missing_ok=True)
                    (self.data / "raw" / "last_ok").write_text(str(self.now))
                with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "me/Whoop", "GITHUB_TOKEN": "t"}), \
                     mock.patch.object(sn.requests, "request", self.gh.request), \
                     mock.patch.object(sn.time, "time", lambda: self.now), mock.patch("builtins.print"):
                    sn.main(["--data", str(self.data)])
        return len(self.gh.mails)

    def test_expired_login_mails_once_per_stop(self):
        self.assertEqual(self.run_day("", 30), 0)
        self.assertEqual(self.run_day("expired", 10), 1)
        self.assertIn("@me", self.gh.mails[0])
        self.assertIn("WHOOP Login.command", self.gh.mails[0])
        self.assertEqual(self.run_day("", 30), 1)          # working again: no mail
        self.assertEqual(self.run_day("expired", 10), 2)

    def test_short_outage_is_silent_and_a_long_one_mails_once(self):
        self.run_day("")
        self.assertEqual(self.run_day("unreachable"), 0)
        self.assertEqual(self.run_day(""), 0)
        self.assertEqual(self.run_day("unreachable", 10), 1)
        self.assertEqual(self.run_day("expired", 5), 2)    # now there is something to do
        self.assertEqual(self.run_day("unreachable", 5), 2)

    def test_a_notice_that_cannot_be_sent_fails_the_run(self):
        bad = mock.Mock(raise_for_status=mock.Mock(side_effect=sn.requests.HTTPError("403")))
        (self.data / "whoop.status").write_text("expired")
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "me/Whoop", "GITHUB_TOKEN": "t"}), \
             mock.patch.object(sn.requests, "request", return_value=bad):
            self.assertRaises(sn.requests.HTTPError, sn.main, ["--data", str(self.data)])


if __name__ == "__main__":
    unittest.main()
