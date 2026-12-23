"""Posting to Bluesky and X with plain HTTP calls.

Bluesky: app password -> createSession -> uploadBlob -> createRecord.
X: OAuth 2.0 user token (refreshed every run) -> v2 media upload -> v2 create post.
"""

from __future__ import annotations

import base64
import re
from datetime import datetime, timezone

import requests

BSKY = "https://bsky.social/xrpc"
X_API = "https://api.x.com/2"
X_TOKEN_URL = "https://api.x.com/2/oauth2/token"
X_AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
X_SCOPES = "tweet.read tweet.write users.read media.write offline.access"
TIMEOUT = 30

URL_RE = re.compile(r"https?://[^\s)\]]+[^\s)\].,!?:;'\"]")
TAG_RE = re.compile(r"(?:^|\s)(#[A-Za-z][A-Za-z0-9_]{0,63})")


def _check(resp: requests.Response, what: str) -> dict:
    if resp.status_code >= 300:
        raise RuntimeError(f"{what} failed: HTTP {resp.status_code} {resp.text[:500]}")
    return resp.json() if resp.content else {}


# ---------------------------------------------------------------- Bluesky

def bsky_facets(text: str) -> list[dict]:
    """Clickable links and hashtags. Offsets are UTF-8 byte positions."""
    facets = []

    def span(start: int, end: int) -> dict:
        return {
            "byteStart": len(text[:start].encode("utf-8")),
            "byteEnd": len(text[:end].encode("utf-8")),
        }

    for m in URL_RE.finditer(text):
        facets.append({
            "index": span(m.start(), m.end()),
            "features": [{"$type": "app.bsky.richtext.facet#link", "uri": m.group(0)}],
        })
    for m in TAG_RE.finditer(text):
        start = m.start(1)
        facets.append({
            "index": span(start, m.end(1)),
            "features": [{"$type": "app.bsky.richtext.facet#tag", "tag": m.group(1)[1:]}],
        })
    return facets


def bsky_login(handle: str, app_password: str, session=requests) -> dict:
    """createSession: {"did", "accessJwt", "didDoc", ...}."""
    return _check(session.post(f"{BSKY}/com.atproto.server.createSession",
                               json={"identifier": handle, "password": app_password},
                               timeout=TIMEOUT), "Bluesky sign-in")


def bsky_record(text: str) -> dict:
    """A post record with clickable links and hashtags (no embed yet)."""
    record = {
        "$type": "app.bsky.feed.post",
        "text": text,
        "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "langs": ["en"],
    }
    facets = bsky_facets(text)
    if facets:
        record["facets"] = facets
    return record


def bsky_create(login: dict, handle: str, record: dict, session=requests) -> str:
    """createRecord for a post; returns its bsky.app URL."""
    out = _check(session.post(f"{BSKY}/com.atproto.repo.createRecord",
                              json={"repo": login["did"], "collection": "app.bsky.feed.post",
                                    "record": record},
                              headers={"Authorization": f"Bearer {login['accessJwt']}"},
                              timeout=TIMEOUT), "Bluesky post")
    rkey = out["uri"].rsplit("/", 1)[-1]
    return f"https://bsky.app/profile/{handle}/post/{rkey}"


def bsky_post(handle: str, app_password: str, text: str,
              image_bytes: bytes | None = None, alt: str = "",
              aspect: tuple[int, int] | None = None, session=requests) -> str:
    login = bsky_login(handle, app_password, session)
    auth = {"Authorization": f"Bearer {login['accessJwt']}"}
    record = bsky_record(text)
    if image_bytes:
        blob = _check(session.post(f"{BSKY}/com.atproto.repo.uploadBlob",
                                   data=image_bytes,
                                   headers={**auth, "Content-Type": "image/png"},
                                   timeout=TIMEOUT), "Bluesky image upload")["blob"]
        image = {"alt": alt, "image": blob}
        if aspect:
            image["aspectRatio"] = {"width": aspect[0], "height": aspect[1]}
        record["embed"] = {"$type": "app.bsky.embed.images", "images": [image]}
    return bsky_create(login, handle, record, session)


# ---------------------------------------------------------------- X

def _x_basic(client_id: str, client_secret: str) -> dict:
    token = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def x_exchange_code(client_id: str, client_secret: str, code: str,
                    verifier: str, redirect_uri: str, session=requests) -> dict:
    return _check(session.post(X_TOKEN_URL, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
        "code_verifier": verifier, "client_id": client_id,
    }, headers=_x_basic(client_id, client_secret), timeout=TIMEOUT), "X sign-in")


def x_refresh(client_id: str, client_secret: str, refresh_token: str, session=requests) -> dict:
    """Returns new access_token and refresh_token. The old refresh token stops working."""
    return _check(session.post(X_TOKEN_URL, data={
        "grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id,
    }, headers=_x_basic(client_id, client_secret), timeout=TIMEOUT), "X token refresh")


def x_post(access_token: str, text: str, image_bytes: bytes | None = None,
           session=requests, reply_to: str | None = None,
           media_ids: list[str] | None = None) -> str:
    """Returns the post URL; the post id is its last part.

    media_ids: already uploaded media (for example a video from post_video.py).
    """
    auth = {"Authorization": f"Bearer {access_token}"}
    body: dict = {"text": text}
    if reply_to:
        body["reply"] = {"in_reply_to_tweet_id": reply_to}
    if media_ids:
        body["media"] = {"media_ids": list(media_ids)}
    if image_bytes:
        try:
            media = _check(session.post(f"{X_API}/media/upload", headers=auth,
                                        files={"media": ("image.png", image_bytes, "image/png")},
                                        data={"media_category": "tweet_image"},
                                        timeout=60), "X image upload")
            body["media"] = {"media_ids": [media["data"]["id"]]}
        except RuntimeError as e:
            # A token without the media.write scope gets 403 here. Post the text anyway
            # rather than miss the day; the run summary shows the warning.
            print(f"WARNING: {e}; posting to X without the image")
    out = _check(session.post(f"{X_API}/tweets", headers=auth, json=body, timeout=TIMEOUT),
                 "X post")
    return f"https://x.com/HushCalmSocial/status/{out['data']['id']}"
