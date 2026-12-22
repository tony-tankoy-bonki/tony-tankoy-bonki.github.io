"""Plain HTTP calls for the reply bot: Bluesky, X and GitHub issues.

Every function takes a `session` (requests or a test fake with get/post/put/patch).
"""

from __future__ import annotations

from datetime import datetime, timezone

import requests

from platforms import BSKY, X_API, TIMEOUT, bsky_facets

BSKY_PUBLIC = "https://public.api.bsky.app/xrpc"
GH_API = "https://api.github.com"


def _check(resp, what: str) -> dict:
    if resp.status_code >= 300:
        raise RuntimeError(f"{what} failed: HTTP {resp.status_code} {resp.text[:500]}")
    return resp.json() if resp.content else {}


def now_z() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------- Bluesky

class Bsky:
    """One signed-in Bluesky session (createSession once per run)."""

    def __init__(self, handle: str, app_password: str, session=requests):
        self.s, self.handle = session, handle
        login = _check(session.post(f"{BSKY}/com.atproto.server.createSession",
                                    json={"identifier": handle, "password": app_password},
                                    timeout=TIMEOUT), "Bluesky sign-in")
        self.did = login["did"]
        self.auth = {"Authorization": f"Bearer {login['accessJwt']}"}

    def _get(self, method: str, params: dict, what: str) -> dict:
        return _check(self.s.get(f"{BSKY}/{method}", params=params, headers=self.auth,
                                 timeout=TIMEOUT), what)

    def _post(self, method: str, body: dict, what: str) -> dict:
        return _check(self.s.post(f"{BSKY}/{method}", json=body, headers=self.auth,
                                  timeout=TIMEOUT), what)

    def notifications(self, limit: int = 50) -> list[dict]:
        return self._get("app.bsky.notification.listNotifications", {"limit": limit},
                         "Bluesky notifications").get("notifications", [])

    def thread(self, uri: str) -> dict:
        return self._get("app.bsky.feed.getPostThread",
                         {"uri": uri, "depth": 0, "parentHeight": 4}, "Bluesky thread")["thread"]

    def profiles(self, dids: list[str]) -> list[dict]:
        out = []
        for i in range(0, len(dids), 25):
            out += self._get("app.bsky.actor.getProfiles", {"actors": dids[i:i + 25]},
                             "Bluesky profiles").get("profiles", [])
        return out

    def reply(self, text: str, parent: dict, root: dict) -> str:
        record = {"$type": "app.bsky.feed.post", "text": text, "createdAt": now_z(),
                  "langs": ["en"], "reply": {"root": root, "parent": parent}}
        facets = bsky_facets(text)
        if facets:
            record["facets"] = facets
        out = self._post("com.atproto.repo.createRecord",
                         {"repo": self.did, "collection": "app.bsky.feed.post", "record": record},
                         "Bluesky reply")
        return f"https://bsky.app/profile/{self.handle}/post/{out['uri'].rsplit('/', 1)[-1]}"

    def search_posts(self, q: str, since: str, limit: int = 25) -> list[dict]:
        """Top posts matching q since an ISO time (used by outreach.py)."""
        return self._get("app.bsky.feed.searchPosts",
                         {"q": q, "sort": "top", "since": since, "lang": "en", "limit": limit},
                         "Bluesky search").get("posts", [])

    def _create(self, collection: str, record: dict, what: str) -> dict:
        return self._post("com.atproto.repo.createRecord",
                          {"repo": self.did, "collection": collection, "record": record}, what)

    def like(self, uri: str, cid: str) -> None:
        self._create("app.bsky.feed.like", {"$type": "app.bsky.feed.like", "createdAt": now_z(),
                                            "subject": {"uri": uri, "cid": cid}}, "Bluesky like")

    def follow(self, did: str) -> None:
        self._create("app.bsky.graph.follow", {"$type": "app.bsky.graph.follow",
                                               "createdAt": now_z(), "subject": did},
                     "Bluesky follow")

    def update_seen(self, seen_at: str) -> None:
        self._post("app.bsky.notification.updateSeen", {"seenAt": seen_at}, "Bluesky updateSeen")

    def ensure_bot_label(self) -> bool:
        """Adds the self-label "bot" to the profile if missing. True if it changed."""
        r = self.s.get(f"{BSKY}/com.atproto.repo.getRecord", headers=self.auth, timeout=TIMEOUT,
                       params={"repo": self.did, "collection": "app.bsky.actor.profile", "rkey": "self"})
        if r.status_code == 400 and "RecordNotFound" in r.text:
            data = {}
        else:
            data = _check(r, "Bluesky profile read")
        record = dict(data.get("value") or {"$type": "app.bsky.actor.profile"})
        labels = record.get("labels") or {}
        values = labels.get("values") or []
        if any(v.get("val") == "bot" for v in values):
            return False
        record["labels"] = {"$type": "com.atproto.label.defs#selfLabels",
                            "values": values + [{"val": "bot"}]}
        body = {"repo": self.did, "collection": "app.bsky.actor.profile", "rkey": "self",
                "record": record}
        if data.get("cid"):
            body["swapRecord"] = data["cid"]
        self._post("com.atproto.repo.putRecord", body, "Bluesky profile label")
        return True


def bsky_public(method: str, params: dict, session=requests) -> dict:
    """Unauthenticated AppView read (getPosts, getProfile, resolveHandle)."""
    return _check(session.get(f"{BSKY_PUBLIC}/{method}", params=params, timeout=TIMEOUT), method)


# ---------------------------------------------------------------- X

def x_get(token: str, path: str, params: dict | None = None, session=requests) -> dict:
    return _check(session.get(f"{X_API}/{path}", params=params or {},
                              headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT),
                  f"X GET {path.split('?')[0]}")


def x_reply(token: str, text: str, in_reply_to: str, session=requests) -> str:
    out = _check(session.post(f"{X_API}/tweets", headers={"Authorization": f"Bearer {token}"},
                              json={"text": text, "reply": {"in_reply_to_tweet_id": in_reply_to}},
                              timeout=TIMEOUT), "X reply")
    return f"https://x.com/HushCalmSocial/status/{out['data']['id']}"


# ---------------------------------------------------------------- GitHub issues

class GitHub:
    def __init__(self, token: str, repo: str, session=requests):
        self.s, self.repo = session, repo
        self.h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                  "X-GitHub-Api-Version": "2022-11-28"}

    def _url(self, path: str) -> str:
        return f"{GH_API}/repos/{self.repo}/{path}"

    def find_open_issue(self, title: str) -> int | None:
        r = _check(self.s.get(self._url("issues"), headers=self.h, timeout=TIMEOUT,
                              params={"state": "open", "labels": "social", "per_page": 100}),
                   "GitHub issue list")
        for i in r:
            if i.get("title") == title and "pull_request" not in i:
                return i["number"]
        return None

    def create_issue(self, title: str, body: str) -> int:
        r = self.s.post(self._url("issues"), headers=self.h, timeout=TIMEOUT,
                        json={"title": title, "body": body, "labels": ["social"]})
        if r.status_code == 422:  # label could not be applied; open it without
            r = self.s.post(self._url("issues"), headers=self.h, timeout=TIMEOUT,
                            json={"title": title, "body": body})
        return _check(r, "GitHub issue create")["number"]

    def comment(self, number: int, body: str) -> int:
        return _check(self.s.post(self._url(f"issues/{number}/comments"), headers=self.h,
                                  json={"body": body}, timeout=TIMEOUT), "GitHub comment")["id"]

    def edit_comment(self, comment_id: int, body: str) -> None:
        _check(self.s.patch(self._url(f"issues/comments/{comment_id}"), headers=self.h,
                            json={"body": body}, timeout=TIMEOUT), "GitHub comment edit")

    def reactions(self, comment_id: int) -> list[dict]:
        return _check(self.s.get(self._url(f"issues/comments/{comment_id}/reactions"),
                                 headers=self.h, params={"per_page": 100}, timeout=TIMEOUT),
                      "GitHub reactions")
