"""Delete one of Hush's own Bluesky posts, given its link.

Run by hand from Actions > "Social: delete a Bluesky post". Deleting can't be undone, so
it takes one full post link, only works on Hush's own account, and prints the text first.

Run:  python social/delete_bsky_post.py   (env: BSKY_HANDLE, BSKY_APP_PASSWORD, POST_URL)
"""

from __future__ import annotations

import os
import re
import sys

import requests

import platforms

POST_URL = re.compile(r"https://bsky\.app/profile/([^/\s]+)/post/([a-z0-9]+)/?")
COLLECTION = "app.bsky.feed.post"


def parse(url: str) -> tuple[str, str]:
    m = POST_URL.fullmatch(url.strip())
    if not m:
        raise ValueError("Give the full link: https://bsky.app/profile/<handle>/post/<id>")
    return m.group(1), m.group(2)


def get_record(did: str, rkey: str, headers: dict, session=requests):
    return session.get(f"{platforms.BSKY}/com.atproto.repo.getRecord",
                       params={"repo": did, "collection": COLLECTION, "rkey": rkey},
                       headers=headers, timeout=platforms.TIMEOUT)


def delete(url: str, handle: str, app_password: str, session=requests) -> str:
    """Deletes the post and returns the text it had."""
    who, rkey = parse(url)
    login = platforms.bsky_login(handle, app_password, session)
    if who.lower() not in (handle.strip().lstrip("@").lower(), login["did"]):
        raise ValueError("That post isn't on Hush's own account.")
    headers = {"Authorization": f"Bearer {login['accessJwt']}"}
    text = platforms._check(get_record(login["did"], rkey, headers, session),
                            "Finding the post")["value"].get("text", "")
    print(f"Deleting this post:\n{text}\n")
    platforms._check(session.post(f"{platforms.BSKY}/com.atproto.repo.deleteRecord",
                                  json={"repo": login["did"], "collection": COLLECTION, "rkey": rkey},
                                  headers=headers, timeout=platforms.TIMEOUT), "Deleting the post")
    if get_record(login["did"], rkey, headers, session).status_code == 200:
        raise RuntimeError("Bluesky accepted the delete, but the post is still there.")
    return text


def main() -> int:
    delete(os.environ["POST_URL"], os.environ["BSKY_HANDLE"], os.environ["BSKY_APP_PASSWORD"])
    print("Deleted.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
