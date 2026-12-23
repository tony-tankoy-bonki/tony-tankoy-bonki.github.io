"""Sets the Hush Bluesky profile: name, bio and banner (run by hand from Actions).

Keeps the avatar and any labels already on the profile.
Env: BSKY_HANDLE, BSKY_APP_PASSWORD.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from engage_api import BSKY, TIMEOUT, Bsky, _check  # noqa: E402

ROOT = Path(__file__).parent.parent
NAME = "Hush"
BIO = ("A calm way to keep up with friends \U0001F319 New posts from people you follow, "
       "then you're all caught up. Free iPhone app from Ireland. "
       "Pre-order now, out 9 Jan.\n\n"
       "All links: tony-tankoy-bonki.github.io/Hush/links\n"
       "Posts are AI-assisted. Not affiliated with Meta.")
BANNER = ROOT / "Hush" / "brand" / "bluesky-banner.jpg"


def build_record(current: dict, banner_blob: dict | None) -> dict:
    rec = dict(current)
    rec["$type"] = "app.bsky.actor.profile"
    rec["displayName"] = NAME
    rec["description"] = BIO
    rec.pop("pronouns", None)  # a brand account has none
    if banner_blob:
        rec["banner"] = banner_blob
    return rec


def main() -> int:
    b = Bsky(os.environ["BSKY_HANDLE"], os.environ["BSKY_APP_PASSWORD"])
    r = requests.get(f"{BSKY}/com.atproto.repo.getRecord", headers=b.auth, timeout=TIMEOUT,
                     params={"repo": b.did, "collection": "app.bsky.actor.profile", "rkey": "self"})
    current, cid = ({}, None)
    if r.status_code == 200:
        current, cid = r.json().get("value", {}), r.json().get("cid")
    blob = _check(requests.post(f"{BSKY}/com.atproto.repo.uploadBlob", data=BANNER.read_bytes(),
                                headers={**b.auth, "Content-Type": "image/jpeg"}, timeout=TIMEOUT),
                  "Bluesky banner upload")["blob"]
    body = {"repo": b.did, "collection": "app.bsky.actor.profile", "rkey": "self",
            "record": build_record(current, blob)}
    if cid:
        body["swapRecord"] = cid
    _check(requests.post(f"{BSKY}/com.atproto.repo.putRecord", json=body, headers=b.auth,
                         timeout=TIMEOUT), "Bluesky profile update")
    print("Bluesky profile updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
