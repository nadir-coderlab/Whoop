"""python3 -m unittest discover tests        (fake WHOOP answers; no network)"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import whoop_auth as wa

LOGIN = json.dumps({"refresh_token": "seed-1", "client_id": "web"})


class Reply:
    def __init__(self, status, body):
        self.status_code, self.body, self.ok = status, body, status < 400

    def json(self):
        return self.body


class FakeWhoop:
    """Rotates like WHOOP: every refresh token works once."""
    def __init__(self, *valid):
        self.valid, self.n, self.seen = set(valid), 0, []

    def post(self, url, json=None, **_):
        t = json["AuthParameters"]["REFRESH_TOKEN"]
        self.seen.append((t, json["ClientId"]))
        if t not in self.valid:
            return Reply(400, {"__type": "NotAuthorizedException", "message": "Refresh Token has expired"})
        self.valid.remove(t)
        self.n += 1
        self.valid.add(f"rt-{self.n}")
        return Reply(200, {"AuthenticationResult": {"AccessToken": f"at-{self.n}", "RefreshToken": f"rt-{self.n}"}})


class Auth(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = Path(self.dir.name) / "raw" / "auth.json"

    def run_with(self, whoop, secret=LOGIN):
        with mock.patch.dict(os.environ, {"WHOOP_LOGIN": secret, "GITHUB_ACTIONS": ""}), \
             mock.patch.object(wa.requests, "post", whoop.post):
            return wa.get_access_token(self.store)

    def test_login_then_daily_renewals(self):
        w = FakeWhoop("seed-1")
        self.assertEqual([self.run_with(w) for _ in range(3)], ["at-1", "at-2", "at-3"])
        self.assertEqual(w.seen, [("seed-1", "web"), ("rt-1", "web"), ("rt-2", "web")])
        self.assertEqual(json.loads(self.store.read_text())["refresh_token"], "rt-3")

    def test_new_login_replaces_an_expired_one(self):
        self.run_with(FakeWhoop("seed-1"))
        w = FakeWhoop("seed-2")
        new = json.dumps({"refresh_token": "seed-2", "client_id": "web"})
        self.assertEqual(self.run_with(w, new), "at-1")
        self.assertEqual(w.seen, [("seed-2", "web")])

    def test_bad_new_login_falls_back_to_the_saved_one(self):
        w = FakeWhoop("seed-1")
        self.run_with(w)
        self.assertEqual(self.run_with(w, json.dumps({"refresh_token": "dead", "client_id": "web"})), "at-2")

    def test_old_password_era_file_is_ignored(self):
        self.store.parent.mkdir()
        self.store.write_text(json.dumps({"email": "x", "refresh_token": "old"}))
        w = FakeWhoop("seed-1")
        self.run_with(w)
        self.assertEqual(w.seen, [("seed-1", "web")])

    def test_expired_asks_once_and_outage_does_not_ask(self):
        calls = []
        open_issues = []

        def gh(method, url, **kw):
            calls.append((method, url.rsplit("Whoop", 1)[1]))
            if method == "GET":
                return Reply(200, list(open_issues))
            if url.endswith("/issues"):
                open_issues.append({"number": 7})
            return Reply(201, {})

        env = {"WHOOP_LOGIN": LOGIN, "GITHUB_ACTIONS": "true", "GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/Whoop"}
        with mock.patch.dict(os.environ, env), mock.patch.object(wa.requests, "request", gh):
            with mock.patch.object(wa.requests, "post", FakeWhoop().post):
                for _ in range(2):
                    self.assertRaises(wa.LoginExpired, wa.get_access_token, self.store)
            self.assertEqual(calls.count(("POST", "/issues")), 1)
            self.assertFalse(self.store.exists())

            calls.clear()
            with mock.patch.object(wa.requests, "post", lambda *a, **k: Reply(503, {})):
                with self.assertRaises(wa.LoginError) as e:
                    wa.get_access_token(self.store)
            self.assertNotIsInstance(e.exception, wa.LoginExpired)
            self.assertEqual(calls, [])

            with mock.patch.object(wa.requests, "post", FakeWhoop("seed-1").post):
                wa.get_access_token(self.store)
            self.assertIn(("PATCH", "/issues/7"), calls)


if __name__ == "__main__":
    unittest.main()
