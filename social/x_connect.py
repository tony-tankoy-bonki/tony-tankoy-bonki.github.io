"""One-time X sign-in (OAuth 2.0 with PKCE), run from the 'Social: connect X' workflow.

Step 1 (no URL): prints a link. Open it on a device signed in to @HushCalmSocial, tap
Authorize. The browser then goes to http://127.0.0.1:8080/callback?... and shows an
error page. That's expected: copy the whole address from the address bar.
Step 2: run the workflow again and paste that address. The sign-in is saved, encrypted.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

sys.path.insert(0, str(Path(__file__).parent))
import platforms  # noqa: E402
import state  # noqa: E402

REDIRECT_URI = "http://127.0.0.1:8080/callback"


def start(data_dir: Path, client_id: str, secret: str) -> str:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    nonce = secrets.token_urlsafe(16)
    data = state.load(data_dir, secret)
    data["pending"] = {"verifier": verifier, "state": nonce}
    state.save(data_dir, secret, data)
    return platforms.X_AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT_URI,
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
    tokens = platforms.x_exchange_code(client_id, secret, code, pending["verifier"], REDIRECT_URI, **kwargs)
    data.pop("pending", None)
    data["refresh_token"] = tokens["refresh_token"]
    state.save(data_dir, secret, data)


def main() -> int:
    data_dir = Path(os.environ["SOCIAL_DATA_DIR"])
    data_dir.mkdir(parents=True, exist_ok=True)
    cid, secret = os.environ["X_CLIENT_ID"], os.environ["X_CLIENT_SECRET"]
    url = os.environ.get("REDIRECT_URL", "").strip()
    out = os.environ.get("GITHUB_STEP_SUMMARY")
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
