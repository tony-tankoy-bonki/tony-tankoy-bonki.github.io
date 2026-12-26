"""Post one video with a caption to Bluesky, by hand (a one-off, not on a schedule).

Run:  python social/post_video.py --video social/media/launch-video.mp4 \\
          --bluesky-text "..." [--platform both|bluesky] [--dry-run]

Hush dropped X in Dec 2026: PLATFORMS below is Bluesky only, so the X code is never
reached (it is kept, unused, in case X ever comes back; --x-text and --x-reply are ignored).
X:        v2 chunked media upload (initialize, append, finalize, then poll STATUS until
          it succeeds), alt text, the post, then an optional reply (for the link: X shows
          posts with links to fewer people). The X sign-in is the same rotating refresh
          token as autopost.py, saved encrypted on the social-data branch.
Bluesky:  the video service (video.bsky.app uploadVideo with a service auth token, then
          poll getJobStatus), then a post with an app.bsky.embed.video embed. If the video
          service fails, it falls back to uploadBlob on the PDS.

The post URL goes into today's log.jsonl entry as video_bluesky_url, and a platform that
already has one is skipped, so running it again never posts twice.
Env: the same as autopost.py (BSKY_HANDLE, BSKY_APP_PASSWORD, SOCIAL_BANNED_WORDS,
SOCIAL_DATA_DIR, HUSH_PREORDER_URL).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

import requests

sys.path.insert(0, str(Path(__file__).parent))
import autopost  # noqa: E402
import platforms  # noqa: E402
from platforms import BSKY, X_API, _check  # noqa: E402

HERE = Path(__file__).parent
DEFAULT_VIDEO = HERE / "media" / "launch-video.mp4"
ALT = ("Hush launch video: an endless feed scrolls past, stops, a moon rises with 'What if the "
       "feed just ended?', then the Hush app and 'Pre-order free on the App Store, on iPhone "
       "9 January'.")
ASPECT = (1080, 1350)
X_MEDIA_CATEGORY = "tweet_video"  # amplify_video is for ads
X_CHUNK = 4 * 1024 * 1024  # multipart segments may be up to 8 MB
VIDEO_SERVICE = "https://video.bsky.app/xrpc"
UPLOAD_TIMEOUT = 300
MAX_WAIT = 600  # seconds to wait for X or Bluesky to process the video
PLATFORMS = ("bluesky",)  # X was dropped in Dec 2026; "both" means every platform here

Sleep = Callable[[float], None]


def summary(line: str) -> None:
    autopost.summary(line)


# ---------------------------------------------------------------- checks

def text_problems(x_text: str, bluesky_text: str, x_reply: Optional[str], wanted: list[str],
                  day=None) -> list[str]:
    """The house rules (banned words, private names, launch wording, links, length)."""
    day = day or autopost.dublin_today()
    allowed = {autopost.app_store_url(), autopost.BETA_LINK}
    texts = []
    if "x" in wanted:
        texts += [("X post", x_text)] + ([("X reply", x_reply)] if x_reply else [])
    if "bluesky" in wanted:
        texts.append(("Bluesky post", bluesky_text))
    found = []
    for label, text in texts:
        if not (text or "").strip():
            found.append(f"{label} is empty")
            continue
        for pattern, why in autopost.BANNED + autopost.POST_RULES:
            if re.search(pattern, text, re.IGNORECASE):
                found.append(f"{label} {why}")
        for word in autopost.private_words():
            if word.lower() in text.lower():
                found.append(f"{label} mentions a private name")
        for url in platforms.URL_RE.findall(text):
            if url not in allowed:
                found.append(f"{label} has an unknown link {url}")
        found += [f"{label} {why}" for why in
                  autopost.launch_wording_problems(text, day, autopost.app_store_url())]
    if "x" in wanted:
        if x_text and platforms.URL_RE.search(x_text):
            found.append("X post has a link (put it in --x-reply: X shows link posts to fewer people)")
        for label, text in (("X post", x_text), ("X reply", x_reply)):
            if text and autopost.x_length(text) > 280:
                found.append(f"{label} is too long (X counts links as 23)")
    if "bluesky" in wanted and len(bluesky_text or "") > 300:
        found.append("Bluesky post is too long (300 characters)")
    return found


# ---------------------------------------------------------------- X

def x_upload_video(token: str, data: bytes, alt: str = ALT, session=requests,
                   sleep: Sleep = time.sleep, max_wait: int = MAX_WAIT) -> str:
    """Chunked upload; returns the media id once X has processed the video."""
    auth = {"Authorization": f"Bearer {token}"}
    init = _check(session.post(f"{X_API}/media/upload/initialize", headers=auth, json={
        "media_type": "video/mp4", "total_bytes": len(data), "media_category": X_MEDIA_CATEGORY,
    }, timeout=platforms.TIMEOUT), "X video upload (initialize)")
    media_id = init["data"]["id"]
    for i, start in enumerate(range(0, len(data), X_CHUNK)):
        _check(session.post(f"{X_API}/media/upload/{media_id}/append", headers=auth,
                            data={"segment_index": str(i)},
                            files={"media": ("chunk", data[start:start + X_CHUNK],
                                             "application/octet-stream")},
                            timeout=UPLOAD_TIMEOUT), f"X video upload (append {i})")
    out = _check(session.post(f"{X_API}/media/upload/{media_id}/finalize", headers=auth,
                              timeout=platforms.TIMEOUT), "X video upload (finalize)")
    info = (out.get("data") or {}).get("processing_info")
    waited = 0.0
    while info and info.get("state") != "succeeded":
        if info.get("state") == "failed":
            raise RuntimeError(f"X could not process the video: {info}")
        if waited >= max_wait:
            raise RuntimeError(f"X was still processing the video after {max_wait}s: {info}")
        wait = max(1, int(info.get("check_after_secs") or 2))
        sleep(wait)
        waited += wait
        status = _check(session.get(f"{X_API}/media/upload", headers=auth,
                                    params={"command": "STATUS", "media_id": media_id},
                                    timeout=platforms.TIMEOUT), "X video upload (status)")
        info = (status.get("data") or {}).get("processing_info") or {"state": "succeeded"}
    if alt:
        try:
            _check(session.post(f"{X_API}/media/metadata", headers=auth, json={
                "id": media_id, "metadata": {"alt_text": {"text": alt[:1000]}},
            }, timeout=platforms.TIMEOUT), "X alt text")
        except RuntimeError as e:
            summary(f"WARNING: {e}; posting the video without alt text")
    return media_id


def post_x_video(data_dir: Path, text: str, data: bytes, reply: Optional[str], entry: dict,
                 session=requests, sleep: Sleep = time.sleep) -> None:
    """Upload, post and reply; writes video_x_url (and video_x_reply_url) into entry."""
    token = autopost.x_token(data_dir)  # refreshes and saves the rotated token
    if not token:
        return
    media_id = x_upload_video(token, data, ALT, session=session, sleep=sleep)
    entry["video_x_url"] = platforms.x_post(token, text, session=session, media_ids=[media_id])
    summary(f"X: {entry['video_x_url']}")
    if reply:
        post_id = entry["video_x_url"].rstrip("/").rsplit("/", 1)[-1]
        entry["video_x_reply_url"] = platforms.x_post(token, reply, session=session,
                                                      reply_to=post_id)
        entry["video_x_reply_text"] = reply
        summary(f"X reply: {entry['video_x_reply_url']}")


# ---------------------------------------------------------------- Bluesky

def pds_did(login: dict) -> str:
    """did:web of the account's PDS (the audience for the video service token)."""
    for svc in (login.get("didDoc") or {}).get("service", []):
        if svc.get("id", "").endswith("#atproto_pds") and svc.get("serviceEndpoint"):
            return "did:web:" + urlparse(svc["serviceEndpoint"]).hostname
    raise RuntimeError("Bluesky sign-in gave no PDS address (didDoc)")


def bsky_video_service_upload(login: dict, data: bytes, name: str, session=requests,
                              sleep: Sleep = time.sleep, max_wait: int = MAX_WAIT) -> dict:
    """uploadVideo via video.bsky.app, then poll getJobStatus; returns the video blob."""
    auth = {"Authorization": f"Bearer {login['accessJwt']}"}
    svc = _check(session.get(f"{BSKY}/com.atproto.server.getServiceAuth", headers=auth, params={
        "aud": pds_did(login), "lxm": "com.atproto.repo.uploadBlob",
        "exp": int(time.time()) + 30 * 60,
    }, timeout=platforms.TIMEOUT), "Bluesky service auth")
    r = session.post(f"{VIDEO_SERVICE}/app.bsky.video.uploadVideo",
                     params={"did": login["did"], "name": name}, data=data,
                     headers={"Authorization": f"Bearer {svc['token']}",
                              "Content-Type": "video/mp4", "Content-Length": str(len(data))},
                     timeout=UPLOAD_TIMEOUT)
    body = r.json() if r.content else {}
    if r.status_code == 409 and (body.get("jobId") or (body.get("jobStatus") or {}).get("jobId")):
        job = body.get("jobStatus") or body  # this video was uploaded before: reuse its job
    else:
        body = _check(r, "Bluesky video upload")
        job = body.get("jobStatus") or body  # the lexicon wraps it; the service may not
    waited = 0.0
    while not job.get("blob"):
        if job.get("state") == "JOB_STATE_FAILED":
            raise RuntimeError(f"Bluesky could not process the video: "
                               f"{job.get('error') or job.get('message') or job}")
        if waited >= max_wait:
            raise RuntimeError(f"Bluesky was still processing the video after {max_wait}s")
        sleep(2)
        waited += 2
        out = _check(session.get(f"{VIDEO_SERVICE}/app.bsky.video.getJobStatus",
                                 params={"jobId": job["jobId"]}, timeout=platforms.TIMEOUT),
                     "Bluesky video status")
        job = out.get("jobStatus") or out
    return job["blob"]


def bsky_blob_upload(login: dict, data: bytes, session=requests) -> dict:
    """Fallback: upload the mp4 straight to the PDS."""
    return _check(session.post(f"{BSKY}/com.atproto.repo.uploadBlob", data=data,
                               headers={"Authorization": f"Bearer {login['accessJwt']}",
                                        "Content-Type": "video/mp4"},
                               timeout=UPLOAD_TIMEOUT), "Bluesky video upload (uploadBlob)")["blob"]


def bsky_video_post(handle: str, app_password: str, text: str, data: bytes, name: str,
                    alt: str = ALT, aspect: tuple[int, int] = ASPECT, session=requests,
                    sleep: Sleep = time.sleep) -> str:
    login = platforms.bsky_login(handle, app_password, session)
    try:
        blob = bsky_video_service_upload(login, data, name, session=session, sleep=sleep)
    except (RuntimeError, KeyError, ValueError, requests.RequestException) as e:
        summary(f"WARNING: Bluesky video service failed ({e}); falling back to uploadBlob")
        blob = bsky_blob_upload(login, data, session)
    record = platforms.bsky_record(text)
    record["embed"] = {"$type": "app.bsky.embed.video", "video": blob, "alt": alt,
                       "aspectRatio": {"width": aspect[0], "height": aspect[1]}}
    return platforms.bsky_create(login, handle, record, session)


# ---------------------------------------------------------------- main

def save_video_fields(data_dir: Path, today: str, entry: dict) -> None:
    """Reread today's entry and change only the video_ fields."""
    latest = next((dict(e) for e in autopost.read_log(data_dir) if e.get("date") == today),
                  None) or {"date": today}
    latest.update({k: v for k, v in entry.items() if k.startswith("video_")})
    autopost.save_entry(data_dir, latest)


def main(argv=None, session=requests, sleep: Sleep = time.sleep) -> int:
    ap = argparse.ArgumentParser(description="Post one video to Bluesky")
    ap.add_argument("--video", default=str(DEFAULT_VIDEO), help="Path to the mp4")
    ap.add_argument("--x-text", default="", help="Ignored: Hush no longer posts to X")
    ap.add_argument("--bluesky-text", default="", help="The Bluesky post's text")
    ap.add_argument("--x-reply", default="", help="Ignored: Hush no longer posts to X")
    ap.add_argument("--platform", choices=["both", *PLATFORMS], default="both")
    ap.add_argument("--dry-run", action="store_true", help="Check everything, post nothing")
    args = ap.parse_args(argv)

    wanted = list(PLATFORMS) if args.platform == "both" else [args.platform]
    x_reply = args.x_reply.strip() or None
    video = Path(args.video)
    if not video.is_file():
        summary(f"FAILED: no video at {video}")
        return 1
    issues = text_problems(args.x_text, args.bluesky_text, x_reply, wanted)
    if issues:
        for i in issues:
            summary(f"FAILED check: {i}")
        return 1

    data_dir = Path(os.environ.get("SOCIAL_DATA_DIR", HERE / ".data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    today = autopost.dublin_today(datetime.now(timezone.utc)).isoformat()
    entry = next((dict(e) for e in autopost.read_log(data_dir) if e.get("date") == today),
                 None) or {"date": today}
    todo = [p for p in wanted if not entry.get(f"video_{p}_url")]
    for p in wanted:
        if p not in todo:
            summary(f"{p}: video already posted today ({entry[f'video_{p}_url']}), skipping.")

    data = video.read_bytes()
    summary(f"### Video post ({video.name}, {len(data) / 1e6:.1f} MB) to {', '.join(todo) or 'nothing'}")
    if "x" in todo:
        summary(f"**X:**\n\n{args.x_text}\n" + (f"\n**X reply:** {x_reply}\n" if x_reply else ""))
    if "bluesky" in todo:
        summary(f"**Bluesky:**\n\n{args.bluesky_text}\n")
    summary(f"Alt text: {ALT}")
    if args.dry_run:
        summary("Dry run: nothing posted.")
        return 0
    if not todo:
        return 0

    failures = []
    if "bluesky" in todo:
        handle, pw = os.environ.get("BSKY_HANDLE"), os.environ.get("BSKY_APP_PASSWORD")
        if not (handle and pw):
            summary("Bluesky skipped: BSKY_HANDLE / BSKY_APP_PASSWORD not set.")
        else:
            try:
                entry["video_bluesky_url"] = bsky_video_post(
                    handle, pw, args.bluesky_text, data, video.name, session=session, sleep=sleep)
                entry["video_bluesky_text"] = args.bluesky_text
                summary(f"Bluesky: {entry['video_bluesky_url']}")
            except Exception as e:
                failures.append(f"Bluesky: {e}")
            save_video_fields(data_dir, today, entry)
    if "x" in todo:
        try:
            post_x_video(data_dir, args.x_text, data, x_reply, entry, session=session, sleep=sleep)
        except Exception as e:
            failures.append(f"X: {e}")
        if entry.get("video_x_url"):
            entry["video_x_text"] = args.x_text
        save_video_fields(data_dir, today, entry)

    for f in failures:
        summary(f"FAILED: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
