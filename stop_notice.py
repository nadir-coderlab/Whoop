"""
One email when the WHOOP sync stops, and nothing more until it has worked again.

The email is GitHub's own: this mentions the owner on one issue (label whoop-stop). A second
label on that issue remembers what was already sent; adding or removing labels sends no mail.

    python stop_notice.py --data data          (last step of the daily run)

If the notice can't be sent this fails the run, so GitHub's "run failed" email takes its place.
"""
import argparse
import os
import time
from pathlib import Path

import requests

ISSUE = "whoop-stop"
SENT = {"expired": "whoop-stop: expired", "unreachable": "whoop-stop: unreachable"}
PATIENCE = 30 * 3600      # seconds without new data before an outage is worth an email

TEXT = {
    "expired": ("سحب WHOOP وقف لأن دخولك انتهى.\n\n"
                "عشان يرجع يشتغل:\n"
                "1. على الماك افتح التنزيلات ثم WHOOP-Login\n"
                "2. اضغط مرتين على WHOOP Login.command\n"
                "3. سجل دخولك في نافذة WHOOP والباقي تلقائي"),
    "unreachable": ("سحب WHOOP واقف من أكثر من يوم لأن WHOOP ما يعطينا البيانات.\n\n"
                    "ما عليك شي الحين. السحب يحاول كل يوم لحاله. "
                    "ولو طوّل افتح محادثة مع Claude وقل له سحب WHOOP وقف."),
}
FOOTER = "هذي رسالة وحدة بس وما تتكرر كل يوم. لا ترد عليها."


class GitHub:
    def __init__(self):
        self.repo = os.environ["GITHUB_REPOSITORY"]
        self.owner = self.repo.split("/")[0]
        self.head = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                     "Accept": "application/vnd.github+json"}

    def __call__(self, method, path, **kw):
        r = requests.request(method, f"https://api.github.com/repos/{self.repo}{path}",
                             headers=self.head, timeout=30, **kw)
        r.raise_for_status()
        return r.json() if r.content else None

    def issue(self):
        found = self("GET", "/issues", params={"labels": ISSUE, "state": "all"})
        return found[0] if found else None


def send(gh, text):
    """Mention the owner once: a comment on the notice issue, or the issue itself the first time."""
    body, issue = f"@{gh.owner} {text}\n\n{FOOTER}", gh.issue()
    if issue:
        gh("POST", f"/issues/{issue['number']}/comments", json={"body": body})
        return issue["number"]
    return gh("POST", "/issues", json={"title": "🔔 تنبيه توقف WHOOP", "labels": [ISSUE], "body": body})["number"]


def sent_labels(issue):
    names = {x["name"] for x in (issue or {}).get("labels", [])}
    return {kind for kind, label in SENT.items() if label in names}


def due(status, sent, last_ok, now):
    """Is there something the owner has not been told yet?"""
    if status not in TEXT or status in sent or "expired" in sent:
        return False
    return status == "expired" or now - last_ok > PATIENCE


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    data = Path(ap.parse_args(argv).data)
    status_file, ok_file = data / "whoop.status", data / "raw" / "last_ok"
    status = status_file.read_text().strip() if status_file.exists() else ""
    last_ok = float(ok_file.read_text()) if ok_file.exists() else 0

    gh = GitHub()
    issue = gh.issue()
    sent = sent_labels(issue)
    if not status:
        for kind in sent:
            gh("DELETE", f"/issues/{issue['number']}/labels/{requests.utils.quote(SENT[kind])}")
        print("WHOOP sync is working")
    elif due(status, sent, last_ok, time.time()):
        n = send(gh, TEXT[status])
        gh("POST", f"/issues/{n}/labels", json={"labels": [SENT[status]]})
        print(f"Notice sent ({status})")
    else:
        print(f"No notice needed ({status})")


if __name__ == "__main__":
    main()
