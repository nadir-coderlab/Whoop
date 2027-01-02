"""
WHOOP sign-in with a saved browser login.

WHOOP no longer accepts a bare email + password from a script: it also wants the
device check that only a real browser does. So the owner signs in on the Mac, in a
normal Chrome window (mac-login/whoop-login.mjs), and the script keeps that login going:

- the login arrives once as the WHOOP_LOGIN secret: {"refresh_token", "client_id"}
- WHOOP replaces the refresh token on every use, so the new one is written to
  data/raw/auth.json before anything else happens. That file only ever leaves the
  machine inside the encrypted vault (see vault.py), never in git.
- when WHOOP ends the login, one GitHub issue asks the owner to sign in again
"""

import hashlib
import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path

import requests

COGNITO_URL = "https://api.prod.whoop.com/auth-service/v3/whoop/"
COGNITO_UA = ("aws-sdk-swift/1.5.86 ua/2.1 api/cognito_identity_provider#1.5.86 "
              "os/ios#26.3.1 lang/swift#5.10 m/D,N,Z,b")
ISSUE_LABEL = "whoop-login"


class LoginError(Exception):
    """Sign-in did not work this time (network, WHOOP outage, ...)."""


class LoginExpired(LoginError):
    """WHOOP refused the saved login: the owner has to sign in again."""


def _log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


# ───────────────────────── token refresh ─────────────────────────

def _refresh(refresh_token, client_id):
    body = {"AuthFlow": "REFRESH_TOKEN_AUTH", "ClientId": client_id,
            "AuthParameters": {"REFRESH_TOKEN": refresh_token}}
    for attempt in (1, 2):
        try:
            r = requests.post(COGNITO_URL, timeout=30, json=body, headers={
                "content-type": "application/x-amz-json-1.1",
                "x-amz-target": "AWSCognitoIdentityProviderService.InitiateAuth",
                "amz-sdk-request": "attempt=1; max=1",
                "amz-sdk-invocation-id": str(uuid.uuid4()),
                "user-agent": COGNITO_UA,
                "accept": "*/*",
                "accept-language": "en-US,en;q=0.9",
            })
            break
        except requests.RequestException as e:
            if attempt == 2:
                raise LoginError(f"Could not reach WHOOP sign-in server: {type(e).__name__}")
            time.sleep(3)
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code == 200 and (j.get("AuthenticationResult") or {}).get("AccessToken"):
        return j["AuthenticationResult"]
    kind = (j.get("__type") or "").split("#")[-1]
    msg = f"HTTP {r.status_code} {kind}: {(j.get('message') or '')[:120]}"
    if kind == "NotAuthorizedException":
        raise LoginExpired(msg)
    raise LoginError(msg)


# ───────────────────────── asking for a new login ─────────────────────────

class LoginIssue:
    """One open GitHub issue while a new login is needed; closed when it works again."""

    def __init__(self):
        self.on = bool(os.getenv("GITHUB_ACTIONS") and os.getenv("GITHUB_TOKEN"))
        self.repo = os.getenv("GITHUB_REPOSITORY", "")
        self.owner = os.getenv("GITHUB_REPOSITORY_OWNER") or self.repo.split("/")[0]
        self.api = f"https://api.github.com/repos/{self.repo}"

    def _call(self, method, path, **kw):
        return requests.request(method, f"{self.api}{path}", timeout=30, headers={
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "Accept": "application/vnd.github+json"}, **kw)

    def _open(self):
        r = self._call("GET", "/issues", params={"state": "open", "labels": ISSUE_LABEL})
        return [i["number"] for i in r.json()] if r.ok else []

    def ask(self):
        """Open the issue once; later failed runs stay quiet."""
        self._quietly(self._ask)

    def done(self):
        self._quietly(self._done)

    def _quietly(self, fn):
        """GitHub being unreachable must never break (or hide) the sign-in result."""
        if not self.on:
            return
        try:
            fn()
        except (requests.RequestException, ValueError) as e:
            _log(f"Could not update the login issue: {type(e).__name__}")

    def _ask(self):
        if self._open():
            return
        self._call("POST", "/labels", json={"name": ISSUE_LABEL, "color": "10B981"})
        self._call("POST", "/issues", json={
            "title": "🔑 WHOOP يحتاج تسجيل دخول من الماك",
            "labels": [ISSUE_LABEL],
            "body": (f"@{self.owner}\n\nانتهى دخول WHOOP والسحب التلقائي واقف.\n\n"
                     "على الماك افتح **WHOOP Login.command** وسجل دخولك في النافذة اللي تطلع. الباقي تلقائي.\n\n"
                     "لا ترد هنا برمز: الرمز ينكتب في نافذة WHOOP نفسها. وهذي الصفحة تنقفل لحالها لما يرجع السحب.")})

    def _done(self):
        for n in self._open():
            self._call("POST", f"/issues/{n}/comments", json={"body": "✓ تم. رجع السحب التلقائي يشتغل."})
            self._call("PATCH", f"/issues/{n}", json={"state": "closed"})


# ───────────────────────── public entry ─────────────────────────

def _read_login(text):
    """{"refresh_token", "client_id"} from JSON text, or {} when it isn't a usable login."""
    try:
        d = json.loads(text or "")
    except ValueError:
        return {}
    return d if isinstance(d, dict) and d.get("refresh_token") and d.get("client_id") else {}


def _save(store: Path, login):
    store.parent.mkdir(parents=True, exist_ok=True)
    tmp = store.with_suffix(".tmp")
    tmp.touch(mode=0o600)
    tmp.write_text(json.dumps(login))
    tmp.replace(store)


def get_access_token(store: Path):
    """A fresh access token. The replacement refresh token is saved before this returns."""
    secret = os.getenv("WHOOP_LOGIN", "")
    seed, saved = _read_login(secret), _read_login(store.read_text() if store.exists() else "")
    seed_id = hashlib.sha256(secret.strip().encode()).hexdigest()

    # A login we haven't used yet wins over the one we've been renewing.
    tries = []
    if seed and saved.get("seed") != seed_id:
        tries.append(("new login", seed, seed_id))
    if saved:
        tries.append(("saved login", saved, saved.get("seed")))

    issue, refused = LoginIssue(), "no saved login"
    for name, login, used_seed in tries:
        try:
            res = _refresh(login["refresh_token"], login["client_id"])
        except LoginExpired as e:
            refused = str(e)
            _log(f"WHOOP refused the {name} ({refused})")
            continue
        _save(store, {"refresh_token": res.get("RefreshToken") or login["refresh_token"],
                      "client_id": login["client_id"], "seed": used_seed,
                      "renewed": f"{datetime.now():%Y-%m-%d}"})
        _log(f"Signed in with the {name} ✓")
        issue.done()
        return res["AccessToken"]

    issue.ask()
    raise LoginExpired(f"WHOOP needs a new login from the Mac ({refused})")
