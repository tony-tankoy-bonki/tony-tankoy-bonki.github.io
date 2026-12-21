"""YouTube Data API v3: sign in with a refresh token, upload a Short, read its numbers.

Every function takes a `session` (requests or a test fake with get/post/put).
Google refresh tokens don't change on use, so YT_REFRESH_TOKEN can stay a fixed secret
(as long as the Google Cloud app is "In production"; in "Testing" it dies after 7 days).
"""

from __future__ import annotations

import time
from pathlib import Path

import requests

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
API = "https://www.googleapis.com/youtube/v3"
TIMEOUT = 30
UPLOAD_TIMEOUT = 600
CATEGORY_SCIENCE_TECH = "28"


def _check(resp, what: str) -> dict:
    if resp.status_code >= 300:
        raise RuntimeError(f"{what} failed: HTTP {resp.status_code} {resp.text[:500]}")
    return resp.json() if resp.content else {}


def access_token(client_id: str, client_secret: str, refresh_token: str, session=requests) -> str:
    out = _check(session.post(TOKEN_URL, data={
        "grant_type": "refresh_token", "refresh_token": refresh_token.strip(),
        "client_id": client_id.strip(), "client_secret": client_secret.strip(),
    }, timeout=TIMEOUT), "YouTube sign-in")
    return out["access_token"]


def clean(text: str, limit: int) -> str:
    """YouTube rejects < and > in titles and descriptions, and caps their length."""
    text = (text or "").replace("<", "").replace(">", "").strip()
    return text[:limit].rstrip()


def video_body(title: str, description: str, tags: list[str], privacy: str = "public") -> dict:
    return {
        "snippet": {
            "title": clean(title, 100),
            "description": clean(description, 5000),
            "tags": tags,
            "categoryId": CATEGORY_SCIENCE_TECH,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
            # Our Shorts are screen recordings and graphics, not realistic altered or
            # synthetic people or events, so no "altered or synthetic content" label.
            "containsSyntheticMedia": False,
        },
    }


def upload(token: str, path: Path, title: str, description: str, tags: list[str],
           privacy: str = "public", session=requests, tries: int = 3) -> dict:
    """Resumable upload in one PUT (Shorts are small). Returns {"id", "url"}."""
    data = Path(path).read_bytes()
    auth = {"Authorization": f"Bearer {token}"}
    start = session.post(
        UPLOAD_URL, params={"uploadType": "resumable", "part": "snippet,status"},
        headers={**auth, "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Type": "video/mp4",
                 "X-Upload-Content-Length": str(len(data))},
        json=video_body(title, description, tags, privacy), timeout=TIMEOUT)
    _check(start, "YouTube upload start")
    location = start.headers.get("Location") or start.headers.get("location")
    if not location:
        raise RuntimeError("YouTube upload start gave no upload URL")
    last = None
    for i in range(tries):
        try:
            r = session.put(location, data=data, timeout=UPLOAD_TIMEOUT,
                            headers={**auth, "Content-Type": "video/mp4"})
        except requests.RequestException as e:
            last = str(e)
        else:
            if r.status_code < 300:
                vid = r.json()["id"]
                return {"id": vid, "url": f"https://youtube.com/shorts/{vid}"}
            if r.status_code not in (500, 502, 503, 504):
                _check(r, "YouTube upload")
            last = f"HTTP {r.status_code}"
        time.sleep(2 ** i)
    raise RuntimeError(f"YouTube upload failed after {tries} tries: {last}")


def video_stats(token: str, ids: list[str], session=requests) -> dict[str, dict]:
    """{id: {"views", "likes", "comments"}} for up to 50 videos (1 quota unit)."""
    if not ids:
        return {}
    out = _check(session.get(f"{API}/videos", params={"part": "statistics", "id": ",".join(ids[:50])},
                             headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT),
                 "YouTube stats")
    stats = {}
    for item in out.get("items", []):
        s = item.get("statistics") or {}
        stats[item["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                             "comments": int(s.get("commentCount", 0))}
    return stats
