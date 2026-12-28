"""Hush YouTube Shorts: one short video a day, uploaded to YouTube.

Each run:
1. Checks the last 7 days of Shorts on YouTube and opens an "Engagement: Short ..." issue
   (once per video) when one takes off.
2. If no Short went out today: picks the day's theme from the weekly mix, asks Claude for a
   video (social/video_maker.py), renders it to a temp folder (never committed) and uploads it
   to YouTube.

Run:  python social/shorts.py [--dry-run] [--force] [--out DIR] [--privacy public|unlisted|private]
Env:  ANTHROPIC_API_KEY, YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN, SOCIAL_BANNED_WORDS,
      GITHUB_TOKEN, GITHUB_REPOSITORY, SOCIAL_DATA_DIR,
      SOCIAL_AUTOPOST / SOCIAL_SHORTS ("off" = render only, upload and announce nothing),
      HUSH_APP_STORE_URL / HUSH_PREORDER_URL (App Store link override),
      SOCIAL_APP_LINK ("off" = leave the App Store line out of the YouTube description).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import autopost  # noqa: E402
import engage_api as api  # noqa: E402
import youtube  # noqa: E402

HERE = Path(__file__).parent
OWNER = "tony-tankoy-bonki"  # GitHub user who gets engagement alerts
LOG = "shorts-log.jsonl"
STATE = "shorts-state.json"
THRESHOLDS = {"views": 1000, "likes": 50, "comments": 5}
TAGS = ["Hush", "screen time", "digital minimalism", "doomscrolling", "iPhone app",
        "indie dev", "build in public"]
TRIES = 3


def summary(line: str) -> None:
    autopost.summary(line)


# ---------------------------------------------------------------- log and state

def read_log(data_dir: Path) -> list[dict]:
    path = data_dir / LOG
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def append_log(data_dir: Path, entry: dict) -> None:
    with open(data_dir / LOG, "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_state(data_dir: Path) -> dict:
    path = data_dir / STATE
    st = json.loads(path.read_text()) if path.exists() else {}
    st.setdefault("alerts_fired", {})
    return st


def save_state(data_dir: Path, st: dict) -> None:
    (data_dir / STATE).write_text(json.dumps(st, indent=2, ensure_ascii=False))


def is_off(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() == "off"


def yt_token(session=requests) -> str | None:
    cid, secret, refresh = (os.environ.get(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET",
                                                         "YT_REFRESH_TOKEN"))
    if not (cid and secret and refresh):
        return None
    return youtube.access_token(cid, secret, refresh, session)


def github(session=requests) -> api.GitHub | None:
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    return api.GitHub(token, repo, session) if token and repo else None


# ---------------------------------------------------------------- checks

def problems(texts: dict[str, str]) -> list[str]:
    """House rules from autopost (no Reels, private names, em dashes, buzzwords, ...)."""
    found = []
    for label, text in texts.items():
        if not (text or "").strip():
            found.append(f"{label} is empty")
            continue
        for pattern, why in autopost.BANNED + autopost.POST_RULES:
            if re.search(pattern, text, re.IGNORECASE):
                found.append(f"{label} {why}")
        for word in autopost.private_words():
            if word.lower() in text.lower():
                found.append(f"{label} mentions a private name")
        for url in autopost.platforms.URL_RE.findall(text):
            if url != autopost.BETA_LINK:
                found.append(f"{label} has an unknown link {url}")
    return found


def good_draft(maker, log: list[dict], theme: str, client, on_app_store: bool):
    issues: list[str] = []
    for _ in range(TRIES):
        d = maker.draft_spec(log, theme, client, on_app_store=on_app_store)
        issues = problems({"YouTube title": d.youtube_title,
                           "YouTube description": d.youtube_description})
        if not issues:
            return d
        print("Short draft rejected: " + "; ".join(issues))
    raise RuntimeError(f"No Short draft passed the checks after {TRIES} tries: {'; '.join(issues)}")


def with_app_line(description: str, day) -> str:
    """Add the App Store line (pre-order until 9 Jan, then download) to the YouTube
    description, above the #Shorts line."""
    if not autopost.app_link_on():
        return description
    # Shorts descriptions do not make URLs clickable. Give the exact search term too.
    line = "Search the App Store for Hush: Calm Social.\n" + autopost.app_line(day)
    lines = description.rstrip().splitlines()
    if lines and lines[-1].strip().lower() == "#shorts":
        description = "\n".join(lines[:-1]).rstrip() + f"\n\n{line}\n\n{lines[-1].strip()}"
    else:
        description = description.rstrip() + f"\n\n{line}"
    return description


# ---------------------------------------------------------------- engagement

def check_engagement(data_dir: Path, log: list[dict], token: str | None, gh: api.GitHub | None,
                     now: datetime, session=requests) -> None:
    if not token:
        return
    st = load_state(data_dir)
    fired = st["alerts_fired"]
    week_ago = (now - timedelta(days=7)).date().isoformat()
    recent = {e["youtube_id"]: e for e in log
              if e.get("youtube_id") and e.get("date", "") >= week_ago}
    stats = youtube.video_stats(token, list(recent), session)
    for vid, s in stats.items():
        hit = [k for k, v in THRESHOLDS.items() if s.get(k, 0) >= v]
        if not hit or vid in fired:
            continue
        e = recent[vid]
        title = f"Engagement: Short {short_text(e.get('title') or e.get('hook') or vid)}"
        body = (("@" + OWNER + " " if any(s.get(k, 0) >= 5 * v for k, v in THRESHOLDS.items()) else "") + f"a YouTube Short is taking off ({', '.join(hit)} over the line).\n\n"
                f"{e.get('youtube_url')}\n\n**Now:** {s['views']:,} views, {s['likes']:,} likes, "
                f"{s['comments']:,} comments\n\n**Suggestion:** reply to the top comments today, "
                "pin the best one, and make a follow-up Short on the same idea this week.")
        if gh:
            number = gh.create_issue(title, body)
            summary(f"Alert issue #{number}: {title}")
        else:
            summary(f"ALERT (no GITHUB_TOKEN, not filed): {title}\n{body}")
        fired[vid] = now.isoformat()
    cutoff = (now - timedelta(days=30)).isoformat()
    for k in [k for k, v in fired.items() if v < cutoff]:
        del fired[k]
    save_state(data_dir, st)


def short_text(text: str, n: int = 50) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


# ---------------------------------------------------------------- main

def main(argv=None, session=requests, client=None, maker=None, now: datetime | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="Render and save the video, upload nothing")
    ap.add_argument("--force", action="store_true", help="Make one even if today's Short went out")
    ap.add_argument("--out", help="Folder for short.mp4 (default: a temp folder)")
    ap.add_argument("--privacy", choices=["public", "unlisted", "private"], default="public")
    args = ap.parse_args(argv)

    data_dir = Path(os.environ.get("SOCIAL_DATA_DIR", HERE / ".data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    log = read_log(data_dir)
    paused = is_off("SOCIAL_AUTOPOST") or is_off("SOCIAL_SHORTS")
    live = not args.dry_run and not paused
    if paused:
        summary("Shorts are off (SOCIAL_AUTOPOST or SOCIAL_SHORTS = off): rendering only.")

    gh = github(session)
    token, token_error = None, None
    try:
        token = yt_token(session)
    except Exception as e:
        token_error = str(e)
        summary(f"YouTube sign-in failed: {e}")
    try:
        check_engagement(data_dir, log, token, gh, now, session)
    except Exception as e:  # alerts are a nice-to-have; still make today's video
        summary(f"Engagement check failed: {e}")

    if live and not args.force and any(e.get("date") == today for e in log):
        summary("Already made today's Short, nothing to do.")
        return 0

    if maker is None:
        import video_maker as maker  # lazy: needs ffmpeg/playwright only when rendering
    if client is None:
        import anthropic
        client = anthropic.Anthropic()

    theme = autopost.theme_for(now.date())[0]
    day = autopost.dublin_today(now)
    live_store = autopost.launched(day)
    d = good_draft(maker, log, theme, client, on_app_store=live_store)
    description = with_app_line(d.youtube_description, day)
    out_dir = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="short-"))
    out_dir.mkdir(parents=True, exist_ok=True)
    video = Path(maker.render(d.spec(on_app_store=live_store), out_dir / "short.mp4", music_seed=today))
    summary(f"### Today's Short ({theme})\n\n**YouTube title:** {d.youtube_title}\n\n"
            f"**YouTube description:**\n\n{description}\n\nVideo: {video}")

    if not live:
        (data_dir / "last-short-draft.json").write_text(json.dumps(
            {"made": now.isoformat(), "theme": theme, "youtube_title": d.youtube_title,
             "youtube_description": description},
            indent=2, ensure_ascii=False))
        summary("Dry run: nothing uploaded.")
        return 0

    entry = {"date": today, "theme": theme, "hook": d.hook or d.youtube_title,
             "title": d.youtube_title, "youtube_url": None}
    failures = []
    if token:
        try:
            up = youtube.upload(token, video, d.youtube_title, description, TAGS,
                                args.privacy, session)
            entry.update(youtube_url=up["url"], youtube_id=up["id"])
            summary(f"YouTube: {up['url']}")
        except Exception as e:  # still log the day so the backup run doesn't make another
            failures.append(str(e))
    elif token_error:
        failures.append(f"YouTube sign-in failed: {token_error}")
    else:
        summary("YouTube skipped: YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN not set.")
    append_log(data_dir, entry)
    for f in failures:
        summary(f"FAILED: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
