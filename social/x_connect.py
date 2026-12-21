"""One-time X sign-in (OAuth 2.0 with PKCE), run from the 'Social: connect X' workflow.

Step 1 (no URL): prints a link. Open it on a device signed in to @HushCalmSocial, tap
Authorize. The browser then goes to http://127.0.0.1:8080/callback?... and shows an
error page. That's expected: copy the whole address from the address bar.
Step 2: run the workflow again and paste that address. The sign-in is saved, encrypted.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

sys.path.insert(0, str(Path(__file__).parent))
import platforms  # noqa: E402
import state  # noqa: E402

REDIRECT_URI = "http://127.0.0.1:8080/callback"
# Web page that passes the code on automatically (X codes expire in 30 seconds).
RELAY_REDIRECT_URI = "https://tony-tankoy-bonki.github.io/Hush/x-callback/"
RELAY = "https://ntfy.sh/hush-x-"


def start(data_dir: Path, client_id: str, secret: str, redirect_uri: str = REDIRECT_URI) -> str:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    nonce = secrets.token_urlsafe(24)
    data = state.load(data_dir, secret)
    data["pending"] = {"verifier": verifier, "state": nonce, "redirect_uri": redirect_uri}
    state.save(data_dir, secret, data)
    return platforms.X_AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
        "scope": platforms.X_SCOPES, "state": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })


def finish(data_dir: Path, client_id: str, secret: str, redirect_url: str, session=None) -> None:
    data = state.load(data_dir, secret)
    pending = data.get("pending")
    if not pending:
        raise SystemExit("No sign-in started. Run the workflow once with the URL box empty first.")
    q = parse_qs(urlparse(redirect_url.strip()).query)
    if q.get("state", [""])[0] != pending["state"]:
        raise SystemExit("That address is from an older sign-in link. Start again.")
    code = q.get("code", [""])[0]
    if not code:
        raise SystemExit("No code in that address. Copy the full address after tapping Authorize.")
    kwargs = {"session": session} if session else {}
    tokens = platforms.x_exchange_code(client_id, secret, code, pending["verifier"],
                                       pending.get("redirect_uri", REDIRECT_URI), **kwargs)
    data.pop("pending", None)
    data["refresh_token"] = tokens["refresh_token"]
    state.save(data_dir, secret, data)


def wait_for_code(branch: str, minutes: float = 10, every: float = 2.0) -> str:
    """X codes expire after 30 seconds, too fast to paste by hand. Instead, the address is
    pushed as x-code.txt to `branch`, and this picks it up within a few seconds."""
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        if subprocess.run(["git", "fetch", "-q", "--depth=1", "origin", branch],
                          capture_output=True).returncode == 0:
            shown = subprocess.run(["git", "show", "FETCH_HEAD:x-code.txt"],
                                   capture_output=True, text=True)
            if shown.returncode == 0 and "code=" in shown.stdout:
                return shown.stdout.strip()
        time.sleep(every)
    raise SystemExit(f"No x-code.txt appeared on {branch} in {minutes} minutes.")


def wait_for_relay(nonce: str, minutes: float = 10, every: float = 2.0, session=None) -> str:
    """Waits for the x-callback web page to pass on the address X sent the browser to."""
    import requests
    session = session or requests
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        try:
            r = session.get(RELAY + nonce + "/json", params={"poll": "1", "since": "all"}, timeout=15)
            for line in r.text.splitlines():
                msg = json.loads(line) if line.strip() else {}
                if msg.get("event") == "message" and "code=" in msg.get("message", ""):
                    return msg["message"]
        except Exception as e:  # keep waiting through network blips
            print(f"relay check failed: {e}", flush=True)
        time.sleep(every)
    raise SystemExit(f"Nobody authorized within {minutes} minutes.")


def main() -> int:
    data_dir = Path(os.environ["SOCIAL_DATA_DIR"])
    data_dir.mkdir(parents=True, exist_ok=True)
    cid, secret = os.environ["X_CLIENT_ID"], os.environ["X_CLIENT_SECRET"]
    url = os.environ.get("REDIRECT_URL", "").strip()
    out = os.environ.get("GITHUB_STEP_SUMMARY")
    wait_branch = os.environ.get("WAIT_BRANCH", "").strip()
    if not url and os.environ.get("USE_RELAY") == "true":
        link = start(data_dir, cid, secret, RELAY_REDIRECT_URI)
        (data_dir / "x-sign-in-link.txt").write_text(link + "\n")
        subprocess.run(["bash", "social/data-branch.sh", "save", "X sign-in link"], check=True)
        print("Waiting for Authorize on X...", flush=True)
        url = wait_for_relay(state.load(data_dir, secret)["pending"]["state"])
    if not url and wait_branch:
        link = start(data_dir, cid, secret)
        (data_dir / "x-sign-in-link.txt").write_text(link + "\n")
        subprocess.run(["bash", "social/data-branch.sh", "save", "X sign-in link"], check=True)
        print(f"Waiting for x-code.txt on {wait_branch}...", flush=True)
        url = wait_for_code(wait_branch)
    if url:
        finish(data_dir, cid, secret, url)
        (data_dir / "x-sign-in-link.txt").unlink(missing_ok=True)
        msg = "X connected. Daily posts will now go to X too."
    else:
        link = start(data_dir, cid, secret)
        # GitHub hides secret values in logs, which breaks the client id inside the link,
        # so the link is also saved on the social-data branch (a client id isn't secret).
        (data_dir / "x-sign-in-link.txt").write_text(link + "\n")
        msg = ("Open x-sign-in-link.txt on the social-data branch, signed in as @HushCalmSocial, "
               "tap Authorize, then copy the address of the error page and run this workflow "
               "again with it.")
    print(msg)
    if out:
        with open(out, "a") as f:
            f.write(msg + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
