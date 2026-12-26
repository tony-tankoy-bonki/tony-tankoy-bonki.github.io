"""How Hush's Bluesky posts are doing: likes, reposts, replies and quotes per post.

Reads the account's own feed (posts and replies) from Bluesky's public API, labels each
post from log.jsonl (daily post, countdown, video, or reply), and prints to the job
summary: every post ranked by score, totals by kind / media / hashtag / posting hour,
and the follower count. Reads only; posts nothing.

Run:  python social/bsky_metrics.py   (optional env: BSKY_ACTOR, SOCIAL_DATA_DIR)
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import requests

PUBLIC = "https://public.api.bsky.app/xrpc"
HANDLE = "hushcalmsocial.bsky.social"
TIMEOUT = 30
LOG_KINDS = {"bluesky_url": "daily", "countdown_bluesky_url": "countdown", "video_bluesky_url": "video"}


def get(method: str, params: dict, session=requests) -> dict:
    r = session.get(f"{PUBLIC}/{method}", params=params, timeout=TIMEOUT)
    if r.status_code >= 300:
        raise RuntimeError(f"{method} failed: HTTP {r.status_code} {r.text[:300]}")
    return r.json()


def score(p: dict) -> int:
    """Replies, reposts and quotes reach new people; likes mostly don't."""
    return p["likes"] + 2 * (p["reposts"] + p["replies"]) + 3 * p["quotes"]


def media(post: dict) -> str:
    t = ((post.get("embed") or {}).get("$type") or "")
    for key, name in (("video", "video"), ("images", "image"), ("external", "link card"),
                      ("record", "quote")):
        if key in t:
            return name
    return "text"


def log_labels(data_dir: Path) -> dict[str, dict]:
    """rkey -> {kind, date, theme} from log.jsonl."""
    path = data_dir / "log.jsonl"
    out = {}
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        for key, kind in LOG_KINDS.items():
            if e.get(key):
                rkey = e[key].rstrip("/").rsplit("/", 1)[-1]
                out[rkey] = {"kind": kind, "date": e.get("date"),
                             "theme": e.get("countdown_angle" if kind == "countdown" else "theme", "")}
    return out


def author_feed(actor: str, session=requests, pages: int = 5) -> list[dict]:
    items, cursor = [], None
    for _ in range(pages):
        params = {"actor": actor, "limit": 100, "filter": "posts_with_replies"}
        if cursor:
            params["cursor"] = cursor
        out = get("app.bsky.feed.getAuthorFeed", params, session)
        items += out.get("feed", [])
        cursor = out.get("cursor")
        if not cursor:
            break
    return items


def rows(feed: list[dict], did: str, labels: dict[str, dict]) -> list[dict]:
    out = []
    for item in feed:
        if item.get("reason"):  # a repost by us, not our post
            continue
        p = item["post"]
        if (p.get("author") or {}).get("did") != did:
            continue
        rec = p.get("record") or {}
        rkey = p["uri"].rsplit("/", 1)[-1]
        text = rec.get("text", "")
        label = labels.get(rkey, {})
        out.append({
            # The DID, not the handle: Actions masks the handle secret in logs.
            "url": f"https://bsky.app/profile/{did}/post/{rkey}",
            "kind": label.get("kind") or ("reply" if rec.get("reply") else "other post"),
            "theme": label.get("theme", ""),
            "created": rec.get("createdAt", ""),
            "chars": len(text),
            "tags": " ".join(re.findall(r"#\w+", text)) or "none",
            "media": media(p),
            "link": "yes" if re.search(r"https?://", text) else "no",
            "text": " ".join(text.split()),
            "likes": p.get("likeCount", 0), "reposts": p.get("repostCount", 0),
            "replies": p.get("replyCount", 0), "quotes": p.get("quoteCount", 0),
        })
    for r in out:
        r["score"] = score(r)
    return sorted(out, key=lambda r: r["score"], reverse=True)


def hour(r: dict) -> str:
    try:
        return f"{datetime.fromisoformat(r['created'].replace('Z', '+00:00')).hour:02d}:00 UTC"
    except ValueError:
        return "unknown"


def groups(rs: list[dict], key) -> list[str]:
    acc = defaultdict(list)
    for r in rs:
        acc[key(r)].append(r["score"])
    return [f"| {k} | {len(v)} | {sum(v) / len(v):.1f} |"
            for k, v in sorted(acc.items(), key=lambda kv: -sum(kv[1]) / len(kv[1]))]


def report(rs: list[dict], followers: int) -> str:
    lines = [f"## Bluesky metrics for {HANDLE}", "", f"**Followers:** {followers:,}",
             f"**Posts read:** {len(rs)}", "",
             "Score = likes + 2 x (reposts + replies) + 3 x quotes.", "",
             "| # | score | likes | reposts | replies | quotes | kind | theme | media | chars | tags | posted | text |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rs, 1):
        text = r["text"][:90].replace("|", "/")
        lines.append(f"| {i} | {r['score']} | {r['likes']} | {r['reposts']} | {r['replies']} | "
                     f"{r['quotes']} | {r['kind']} | {r['theme']} | {r['media']} | {r['chars']} | "
                     f"{r['tags']} | {r['created'][:16]} | [{text}]({r['url']}) |")
    own = [r for r in rs if r["kind"] != "reply"]
    for title, key, pool in (("kind", lambda r: r["kind"], rs),
                             ("media (own posts)", lambda r: r["media"], own),
                             ("hashtags (own posts)", lambda r: r["tags"], own),
                             ("posting hour (own posts)", hour, own),
                             ("length (own posts)", lambda r: "under 200" if r["chars"] < 200 else
                              ("200-259" if r["chars"] < 260 else "260+"), own)):
        lines += ["", f"### Average score by {title}", "", "| group | posts | avg score |",
                  "|---|---|---|"] + groups(pool, key)
    return "\n".join(lines) + "\n"


def main(session=requests) -> int:
    actor = os.environ.get("BSKY_ACTOR", "").strip() or HANDLE
    data_dir = Path(os.environ.get("SOCIAL_DATA_DIR", Path(__file__).parent / ".data"))
    profile = get("app.bsky.actor.getProfile", {"actor": actor}, session)
    rs = rows(author_feed(actor, session), profile["did"], log_labels(data_dir))
    text = report(rs, profile.get("followersCount", 0))
    print(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
