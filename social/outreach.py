"""Hush outreach: get the new accounts seen by joining conversations that already have an audience.

A few times a day:
1. Find recent top posts (last 24 hours) on Bluesky and X about screen time, doomscrolling,
   digital minimalism, phone habits, social media breaks and new year phone resolutions.
2. Skip anything risky (politics, grief, health crises, kids, Meta/Instagram), our own posts,
   opted-out people and authors we drafted a reply to in the last 14 days.
3. Ask Claude for a short, useful reply to the best few. Drafts go into the GitHub issues
   "X replies to approve" and "Bluesky replies to approve". NOTHING is posted until the owner
   reacts 👍 on the draft (unsolicited automated replies are spam on both platforms).
4. Bluesky only, no AI text, and only when SOCIAL_OUTREACH_AUTO_ENGAGE=on: like a few top posts
   and follow a few real people posting on the topic. Off by default: Bluesky's developer
   guidelines count automated likes and follows as spam. While off, the run summary lists what it
   would have liked or followed, to do by hand. Never on X (its automation rules forbid it).

Run:  python social/outreach.py [--dry-run]
Env:  as engage.py, plus SOCIAL_OUTREACH ("off" pauses everything) and
      SOCIAL_OUTREACH_AUTO_ENGAGE ("on" allows the Bluesky likes and follows).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import requests
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).parent))
import engage  # noqa: E402
import engage_api as api  # noqa: E402
import platforms  # noqa: E402
from autopost import MODEL  # noqa: E402
from engage import summary  # noqa: E402

HERE = Path(__file__).parent
STATE_FILE = "outreach-state.json"
X_TITLE = engage.APPROVAL_TITLE  # same issue as the mention replies
BSKY_TITLE = "Bluesky replies to approve"

X_AUTO_CAP = 3  # X replies sent without a 👍 per run: X can suspend for automated replies
DRAFT_CAP = 5            # drafts per platform per UTC day
BSKY_DRAFTS_PER_RUN = 2  # spread Bluesky drafts over the day's runs
CLAUDE_TRIES_PER_RUN = 6  # candidates sent to Claude per platform per run (cost bound)
LIKE_CAP = 10            # Bluesky likes per day (only with SOCIAL_OUTREACH_AUTO_ENGAGE=on)
FOLLOW_CAP = 5           # Bluesky follows per day (same switch)
AUTHOR_COOLDOWN_DAYS = 14
PENDING_DAYS = 2         # a reply to a day-old post is stale after that
MENTION_WINDOW = 4       # at most 1 Hush mention in any 4 drafts in a row
MIN_AUDIENCE = 100       # followers an author needs before we draft a reply to them
FOLLOW_RANGE = (50, 20000)
MIN_POSTS_TO_FOLLOW = 50

# X pay-per-use (docs.x.com/x-api/getting-started/pricing, checked Dec 2026): each post
# returned costs $0.005 and each user returned costs $0.010. One search a day of 10 posts
# with their 10 authors is at most $0.15; the cap below keeps it under $0.20 a day.
X_PRICE_POST, X_PRICE_USER = 0.005, 0.010
X_SEARCH_RESULTS = 10    # the endpoint's minimum
X_DAILY_USD = 0.20
X_SEARCHES_PER_DAY = 1

# Quoted: Bluesky search matches unquoted words separately ("screen" OR "time" style noise).
BSKY_QUERIES = ['"screen time"', "doomscrolling", '"digital minimalism"', '"phone addiction"',
                '"social media break"', '"Calm January"', '"phone free january"',
                '"less scrolling"', '"scroll less"']
# A post must actually say one of these to be drafted for, liked or have its author followed.
ON_TOPIC = re.compile(r"screen ?time|doom ?scroll\w*|digital minimalis\w*|phone addict\w*|"
                      r"social media (break|detox)|calm january|phone[- ]free|scroll(ing)? less|"
                      r"less scrolling|on my phone (too much|less)|digital detox|dumb ?phone",
                      re.IGNORECASE)


def on_topic(c: dict) -> bool:
    return bool(ON_TOPIC.search(c.get("text", "")))
X_QUERY = ('("screen time" OR doomscrolling OR "digital minimalism" OR "phone addiction" OR '
           '"social media break" OR "calm january" OR "phone free january" OR '
           '"scroll less" OR "less screen time") lang:en -is:retweet -is:reply -has:links '
           '-from:HushCalmSocial')

SKIP_TOPICS = [
    ("political", r"\b(trump|biden|harris|vance|musk|election|elections|democrats?|republicans?|"
                  r"maga|gop|congress|senate|parliament|labour|tory|tories|brexit|gaza|israel|"
                  r"palestin\w*|ukraine|russia|immigra\w*|abortion|vote|voting|politic\w*|"
                  r"government|president|prime minister|left[- ]wing|right[- ]wing|fascis\w*)\b"),
    ("grief", r"\b(grief|griev\w*|passed away|funeral|died|death|dying|lost my|rip|condolences?|"
              r"memorial|bereave\w*|miscarriage)\b"),
    ("health crisis", r"\b(suicid\w*|self[- ]harm|kill myself|overdose|cancer|chemo|hospital\w*|icu|"
                      r"diagnos\w*|eating disorder|relapse|crisis|emergency|988|psychiatr\w*|"
                      r"breakdown|panic attacks?)\b"),
    ("kids", r"\b(kids?|child|children|childhood|teens?|teenagers?|minors?|toddlers?|my son|"
             r"my daughter|students?|schools?|parents?|parenting|groom\w*|predators?|csam|"
             r"under[- ]1[3-8]s?|age verification|kosa)\b"),
    ("Meta/Instagram", r"\b(meta|instagram|insta|zuckerberg|zuck|facebook|whatsapp|threads app)\b"),
]
BRAND = re.compile(
    r"\b(app|apps|official|inc|llc|ltd|gmbh|shop|store|brand|company|startup|agency|marketing|"
    r"news|media|podcast|coach|coaching|course|newsletter|promo|discount|deals?|sponsored|"
    r"link in bio|dm for|we help|our team|founder of|ceo|hiring)\b", re.IGNORECASE)
HUSH = re.compile(r"\bhush\b", re.IGNORECASE)
CLAIMS_ALERTS = re.compile(r"\b(notifications?|alerts?|badges?)\b", re.IGNORECASE)


class OutreachDecision(BaseModel):
    action: Literal["reply", "skip"]
    reason: str = Field(description="Why you chose this, in a few words")
    text: str = Field(default="", description="The reply, under 250 characters. Empty if skipping.")
    mentions_hush: bool = Field(default=False, description="True if the reply names Hush")


# ---------------------------------------------------------------- state

def load_state(data_dir: Path) -> dict:
    path = Path(data_dir) / STATE_FILE
    st = json.loads(path.read_text()) if path.exists() else {}
    for k, v in (("opt_out", []), ("authors", {}), ("seen", []), ("mentions", []),
                 ("log", []), ("bsky", {}), ("x", {})):
        st.setdefault(k, v)
    for p in ("bsky", "x"):
        for k, v in (("days", {}), ("pending", {}), ("handled", [])):
            st[p].setdefault(k, v)
    st["bsky"].setdefault("liked", [])
    st["bsky"].setdefault("followed", [])
    return st


def save_state(data_dir: Path, st: dict) -> None:
    (Path(data_dir) / STATE_FILE).write_text(json.dumps(st, indent=2, ensure_ascii=False))


def today_counts(section: dict, today: str) -> dict:
    days = section["days"]
    for d in sorted(d for d in days if d < today)[:-30]:
        del days[d]
    return days.setdefault(today, {})


def log(st: dict, now: datetime, platform: str, action: str, url: str, note: str = "") -> None:
    st["log"].append({"time": now.isoformat(), "platform": platform, "action": action,
                      "url": url, "note": note})
    del st["log"][:-500]


def opt_out_list(st: dict, data_dir: Path) -> set[str]:
    """Our own opt-outs plus the reply bot's do-not-reply list (Bluesky DIDs and x:<id>)."""
    out = set(st["opt_out"])
    path = Path(data_dir) / engage.STATE_FILE
    if path.exists():
        out |= set(json.loads(path.read_text()).get("do_not_reply", []))
    return out


# ---------------------------------------------------------------- filters

def skip_reason(text: str) -> str | None:
    for why, pattern in SKIP_TOPICS:
        if re.search(pattern, text or "", re.IGNORECASE):
            return why
    return None


def looks_like_brand(c: dict) -> bool:
    bio = " ".join([c.get("handle", ""), c.get("name", ""), c.get("bio", "")])
    return bool(BRAND.search(bio.replace(".bsky.social", "")))


def score(c: dict) -> float:
    """Engagement, weighted towards authors with a real audience."""
    eng = c["likes"] + 2 * c["reposts"] + c["replies"]
    return eng * (1 + math.log10(1 + c["followers"]) / 2)


def cooling_down(st: dict, key: str, now: datetime) -> bool:
    last = st["authors"].get(key)
    return bool(last) and now - engage.parse_time(last) < timedelta(days=AUTHOR_COOLDOWN_DAYS)


def usable(cands: list[dict], st: dict, opt_out: set[str], my_key: str, now: datetime) -> list[dict]:
    """Candidates that pass every skip rule, best first."""
    keep, seen = [], set(st["seen"])
    for c in cands:
        why = None
        if c["author_key"] == my_key:
            why = "our own post"
        elif c["author_key"] in opt_out or c["author_id"] in opt_out:
            why = "opted out"
        elif c.get("is_bot"):
            why = "a bot"
        elif not c["text"].strip():
            why = "no text"
        elif looks_like_brand(c):
            why = "looks like a brand"
        elif now - c["created"] > timedelta(hours=24):
            why = "older than a day"
        why = why or skip_reason(c["text"])
        if why:
            c["skip"] = why
            continue
        c["seen_before"] = c["key"] in seen
        c["cooling"] = cooling_down(st, c["author_key"], now)
        keep.append(c)
    return sorted(keep, key=score, reverse=True)


def mention_allowed(st: dict) -> bool:
    return not any(st["mentions"][-(MENTION_WINDOW - 1):])


def outreach_problems(text: str, platform: str, allow_mention: bool) -> list[str]:
    found = engage.reply_problems(text, platform)
    if platforms.URL_RE.search(text) or "testflight" in text.lower() or re.search(r"\w\.(com|app|io)\b", text):
        found.append("outreach replies may not contain any link")
    if re.search(r"link in (my )?bio", text, re.IGNORECASE):
        found.append("outreach replies may not point to the bio")
    if len(re.findall(r"instagram", text, re.IGNORECASE)) > 1:
        found.append("reply names Instagram more than once")
    mentions = bool(HUSH.search(text))
    if mentions and not allow_mention:
        found.append("this reply may not mention Hush")
    if mentions and CLAIMS_ALERTS.search(text):
        found.append("never say or imply Hush has notifications or alerts")
    return sorted(set(found), key=found.index)


# ---------------------------------------------------------------- Claude

def ask_claude(c: dict, allow_mention: bool, client, feedback: str | None = None) -> OutreachDecision:
    system = (HERE / "outreach.md").read_text() + "\n\n---\n\n" + (HERE / "brand.md").read_text()
    where = "X (no links at all)" if c["platform"] == "x" else "Bluesky (no links at all)"
    rule = ("A Hush mention IS allowed in this reply, only if it directly fits. No link."
            if allow_mention else "A Hush mention is NOT allowed in this reply. Do not name Hush.")
    ask = (f"A popular post on {where} from someone with {c['followers']:,} followers "
           f"({c['likes']} likes). Decide whether to draft a reply.\n\n{rule}\n\n"
           f"The post:\n{c['text']}")
    if feedback:
        ask += f"\n\nYour last reply broke these rules, fix them or skip: {feedback}"
    resp = client.messages.parse(
        model=MODEL,
        max_tokens=8000,
        system=system,
        output_config={"effort": "medium"},
        messages=[{"role": "user", "content": ask}],
        output_format=OutreachDecision,
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        return OutreachDecision(action="skip", reason=f"no answer (stop reason {resp.stop_reason})")
    return resp.parsed_output


def decide(c: dict, allow_mention: bool, client) -> OutreachDecision:
    """Ask Claude, check the draft, retry once with feedback, else skip."""
    feedback = None
    for _ in range(2):
        d = ask_claude(c, allow_mention, client, feedback)
        if d.action == "skip":
            return d
        issues = outreach_problems(d.text, c["platform"], allow_mention)
        if not issues:
            d.mentions_hush = bool(HUSH.search(d.text))
            return d
        feedback = "; ".join(issues)
    return OutreachDecision(action="skip", reason="failed checks twice: " + feedback)


# ---------------------------------------------------------------- approval issue

def approval_issue(gh: api.GitHub, section: dict, title: str, platform: str) -> int:
    number = gh.find_open_issue(title)
    if number is None:
        number = gh.create_issue(title, (
            f"@{engage.OWNER} the social bot drafted replies on {platform}. Nothing here is posted "
            "until you approve it: replying to strangers automatically counts as spam on both X "
            "and Bluesky.\n\nReact 👍 on a comment to post it, 👎 to drop it. Drafts expire after "
            "a few days. Keep this issue open; new drafts are added here."))
    section["issue"] = number
    return number


def draft_comment(c: dict, text: str) -> str:
    quoted = "\n".join("> " + line for line in c["text"].splitlines())
    return (f"**Outreach** on {c['platform_name']}: **{c['handle']}** ({c['followers']:,} followers), "
            f"{c['likes']:,} likes, {c['reposts']:,} reposts\n{c['url']}\n\n{quoted}\n\n"
            f"**Draft reply:**\n\n{text}\n\nReact 👍 to post it, 👎 to drop it. "
            f"Expires after {PENDING_DAYS} days.")


def auto_reply() -> bool:
    """tony (22 Dec): "take the risk and engage yourself, don't wait for my approval".
    Drafts still go in the approval issue as a record, then post on the same run.
    Set SOCIAL_OUTREACH_AUTO_REPLY=off to go back to waiting for a 👍."""
    return os.environ.get("SOCIAL_OUTREACH_AUTO_REPLY", "on").lower() != "off"


def draft_replies(st: dict, section: dict, cands: list[dict], gh: api.GitHub | None, client,
                  dry: bool, now: datetime, title: str, limit: int) -> int:
    """Draft up to `limit` replies into the approval issue. Returns how many."""
    counts = today_counts(section, now.date().isoformat())
    made, tried, number = 0, 0, section.get("issue")
    for c in cands:
        if made >= limit or counts.get("drafts", 0) >= DRAFT_CAP:
            break
        if tried >= CLAUDE_TRIES_PER_RUN:
            break
        if c["seen_before"] or c["cooling"] or c["followers"] < MIN_AUDIENCE or c["key"] in section["pending"]:
            continue
        tried += 1
        st["seen"].append(c["key"])
        del st["seen"][:-1000]
        allow = mention_allowed(st)
        d = decide(c, allow, client)
        c["approved_by_claude"] = d.action != "skip"
        if d.action == "skip":
            summary(f"{c['platform_name']}: skipped {c['url']} ({d.reason})")
            continue
        if dry or gh is None:
            summary(f"{c['platform_name']} draft (not filed: {'dry run' if dry else 'no GITHUB_TOKEN'}) "
                    f"for {c['url']}: {d.text}")
            made += 1
            continue
        if number is None:
            number = approval_issue(gh, section, title, c["platform_name"])
        cid = gh.comment(number, draft_comment(c, d.text))
        section["pending"][c["key"]] = {"comment_id": cid, "text": d.text, "created": now.isoformat(),
                                        "url": c["url"], "auto": auto_reply(), **c.get("refs", {})}
        st["authors"][c["author_key"]] = now.isoformat()
        st["mentions"].append(d.mentions_hush)
        del st["mentions"][:-50]
        counts["drafts"] = counts.get("drafts", 0) + 1
        made += 1
        log(st, now, c["platform"], "draft", c["url"], "mentions Hush" if d.mentions_hush else "")
        summary(f"{c['platform_name']}: drafted a reply to {c['url']} for approval")
    cutoff = (now - timedelta(days=AUTHOR_COOLDOWN_DAYS)).isoformat()
    for k in [k for k, v in st["authors"].items() if v < cutoff]:
        del st["authors"][k]
    return made


# ---------------------------------------------------------------- Bluesky

def bsky_candidates(posts: list[dict], profiles: dict[str, dict]) -> list[dict]:
    out = []
    for p in posts:
        a, rec = p.get("author") or {}, p.get("record") or {}
        prof = profiles.get(a.get("did"), {})
        labels = (a.get("labels") or []) + (prof.get("labels") or [])
        parent = {"uri": p["uri"], "cid": p["cid"]}
        root = (rec.get("reply") or {}).get("root")
        out.append({
            "platform": "bluesky", "platform_name": "Bluesky", "key": p["uri"], "cid": p["cid"],
            "author_key": a.get("did", ""), "author_id": a.get("did", ""),
            "handle": a.get("handle", ""), "name": prof.get("displayName") or a.get("displayName") or "",
            "bio": prof.get("description", ""), "followers": prof.get("followersCount", 0),
            "follows": prof.get("followsCount", 0), "posts": prof.get("postsCount", 0),
            "following": bool((prof.get("viewer") or a.get("viewer") or {}).get("following")),
            "liked": bool((p.get("viewer") or {}).get("like")),
            "is_bot": any(lab.get("val") == "bot" for lab in labels),
            "likes": p.get("likeCount", 0), "reposts": p.get("repostCount", 0),
            "replies": p.get("replyCount", 0), "text": rec.get("text", ""),
            "created": engage.parse_time(rec.get("createdAt") or p.get("indexedAt")),
            "url": engage.bsky_url(a.get("handle", ""), p["uri"]),
            "refs": {"parent": parent, "root": {"uri": root["uri"], "cid": root["cid"]} if root else parent},
        })
    return out


def bsky_likes_and_follows(st: dict, b: api.Bsky | None, cands: list[dict], auto: bool,
                           now: datetime) -> None:
    """Bluesky only, no AI text. Real people posting on the topic, never brands or bots."""
    bs = st["bsky"]
    counts = today_counts(bs, now.date().isoformat())
    liked, followed = set(bs["liked"]), set(bs["followed"])
    # Only posts Claude read and judged worth joining: keyword matches alone let jokes,
    # venting and adult promos through on the first live run.
    cands = [c for c in cands if c.get("approved_by_claude")]
    to_like, authors = [], set()
    for c in cands:
        if len(to_like) >= LIKE_CAP - counts.get("likes", 0):
            break
        if c["liked"] or c["key"] in liked or c["author_key"] in authors:
            continue
        to_like.append(c)
        authors.add(c["author_key"])
    to_follow = []
    for c in cands:
        if len(to_follow) >= FOLLOW_CAP - counts.get("follows", 0):
            break
        lo, hi = FOLLOW_RANGE
        if (c["following"] or c["author_key"] in followed or not lo <= c["followers"] <= hi
                or c["posts"] < MIN_POSTS_TO_FOLLOW or c["follows"] > 3 * c["followers"] + 500
                or c["author_key"] in {f["author_key"] for f in to_follow}):
            continue
        to_follow.append(c)
    if not auto or b is None:
        for c in to_like:
            summary(f"Bluesky: worth a like by hand (auto-engage is off): {c['url']}")
        for c in to_follow:
            summary(f"Bluesky: worth a follow by hand (auto-engage is off): https://bsky.app/profile/{c['handle']}")
        return
    for c in to_like:
        b.like(c["key"], c["cid"])
        bs["liked"].append(c["key"])
        counts["likes"] = counts.get("likes", 0) + 1
        log(st, now, "bluesky", "like", c["url"])
    for c in to_follow:
        b.follow(c["author_key"])
        bs["followed"].append(c["author_key"])
        counts["follows"] = counts.get("follows", 0) + 1
        log(st, now, "bluesky", "follow", f"https://bsky.app/profile/{c['handle']}")
    del bs["liked"][:-2000]
    del bs["followed"][:-2000]
    summary(f"Bluesky: liked {len(to_like)} posts and followed {len(to_follow)} accounts.")


def run_bluesky(st: dict, data_dir: Path, gh, client, post: bool, dry: bool, auto: bool,
                session=requests, now: datetime | None = None) -> None:
    handle, pw = os.environ.get("BSKY_HANDLE"), os.environ.get("BSKY_APP_PASSWORD")
    if not (handle and pw):
        summary("Bluesky skipped: BSKY_HANDLE / BSKY_APP_PASSWORD not set.")
        return
    now = now or datetime.now(timezone.utc)
    bs = st["bsky"]
    b = api.Bsky(handle, pw, session)
    if not dry and b.ensure_bot_label():
        summary("Bluesky: added the 'bot' self-label to the profile.")
    if gh is not None:
        engage.handle_approvals(bs, "", gh, post, now, session, days=PENDING_DAYS,
                                poster=lambda key, p: b.reply(p["text"], p["parent"], p["root"]))

    since = (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    posts, uris = [], set()
    for q in BSKY_QUERIES:
        for p in b.search_posts(q, since):
            if p["uri"] not in uris:
                uris.add(p["uri"])
                posts.append(p)
    if not posts:
        summary("Bluesky: no recent posts found.")
        return
    profiles = {p["did"]: p for p in b.profiles(sorted({p["author"]["did"] for p in posts}))}
    cands = usable(bsky_candidates(posts, profiles), st, opt_out_list(st, data_dir), b.did, now)
    cands = [c for c in cands if on_topic(c)]
    summary(f"Bluesky: {len(posts)} posts found, {len(cands)} pass the skip rules.")
    draft_replies(st, bs, cands, gh, client, dry, now, BSKY_TITLE, BSKY_DRAFTS_PER_RUN)
    if gh is not None and not dry and auto_reply():
        engage.handle_approvals(bs, "", gh, post, now, session, days=PENDING_DAYS,
                                poster=lambda key, p: b.reply(p["text"], p["parent"], p["root"]))
    bsky_likes_and_follows(st, None if dry or not post else b, cands, auto, now)


# ---------------------------------------------------------------- X

def x_cost(counts: dict) -> float:
    return round(counts.get("posts_read", 0) * X_PRICE_POST + counts.get("users_read", 0) * X_PRICE_USER, 4)


def x_can_search(counts: dict) -> bool:
    worst = X_SEARCH_RESULTS * (X_PRICE_POST + X_PRICE_USER)
    return (counts.get("searches", 0) < X_SEARCHES_PER_DAY
            and x_cost(counts) + worst <= X_DAILY_USD + 1e-9)


def x_candidates(out: dict) -> list[dict]:
    users = {u["id"]: u for u in (out.get("includes") or {}).get("users", [])}
    cands = []
    for t in out.get("data") or []:
        u = users.get(t.get("author_id"), {})
        pm, um = t.get("public_metrics") or {}, u.get("public_metrics") or {}
        name = u.get("username", t.get("author_id", ""))
        cands.append({
            "platform": "x", "platform_name": "X", "key": t["id"],
            "author_key": "x:" + t.get("author_id", ""), "author_id": t.get("author_id", ""),
            "handle": name, "name": u.get("name", ""), "bio": u.get("description", ""),
            "followers": um.get("followers_count", 0), "is_bot": False,
            "likes": pm.get("like_count", 0), "reposts": pm.get("retweet_count", 0),
            "replies": pm.get("reply_count", 0), "text": t.get("text", ""),
            "created": engage.parse_time(t["created_at"]),
            "url": f"https://x.com/{name}/status/{t['id']}",
        })
    return cands


def run_x(st: dict, data_dir: Path, token: str, gh, client, post: bool, dry: bool,
          session=requests, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    xs = st["x"]
    if gh is None:
        summary("X outreach skipped: GITHUB_TOKEN / GITHUB_REPOSITORY not set (needed for approvals).")
        return
    engage.handle_approvals(xs, token, gh, post, now, session, days=PENDING_DAYS)
    counts = today_counts(xs, now.date().isoformat())
    if counts.get("drafts", 0) >= DRAFT_CAP:
        summary(f"X: {DRAFT_CAP} drafts already today.")
        return
    if not x_can_search(counts):
        summary(f"X: today's search budget is used (est. ${x_cost(counts):.3f}).")
        return
    if not xs.get("user_id"):
        path = Path(data_dir) / engage.STATE_FILE
        known = json.loads(path.read_text()).get("x", {}).get("user_id") if path.exists() else None
        if known:
            xs["user_id"] = known
        else:
            xs["user_id"] = api.x_get(token, "users/me", session=session)["data"]["id"]
            counts["users_read"] = counts.get("users_read", 0) + 1
    params = {"query": X_QUERY, "max_results": X_SEARCH_RESULTS, "sort_order": "relevancy",
              "start_time": (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "tweet.fields": "author_id,created_at,public_metrics", "expansions": "author_id",
              "user.fields": "public_metrics,username,name,description"}
    counts["searches"] = counts.get("searches", 0) + 1  # counted before the call: never retried
    out = api.x_get(token, "tweets/search/recent", params, session)
    counts["posts_read"] = counts.get("posts_read", 0) + len(out.get("data") or [])
    counts["users_read"] = counts.get("users_read", 0) + len((out.get("includes") or {}).get("users", []))
    counts["usd"] = x_cost(counts)
    summary(f"X: search read {len(out.get('data') or [])} posts (est. ${counts['usd']:.3f} today).")
    cands = usable(x_candidates(out), st, opt_out_list(st, data_dir), "x:" + xs["user_id"], now)
    cands = [c for c in cands if on_topic(c)]
    draft_replies(st, xs, cands, gh, client, dry, now, X_TITLE, X_AUTO_CAP if auto_reply() else DRAFT_CAP)
    if not dry and auto_reply():
        engage.handle_approvals(xs, token, gh, post, now, session, days=PENDING_DAYS)


# ---------------------------------------------------------------- main

def main(argv=None, session=requests, client=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="Find and draft, but file and post nothing")
    args = ap.parse_args(argv)

    if os.environ.get("SOCIAL_OUTREACH", "").lower() == "off":
        summary("Outreach is paused (SOCIAL_OUTREACH = off).")
        return 0
    data_dir = Path(os.environ.get("SOCIAL_DATA_DIR", HERE / ".data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    st = load_state(data_dir)
    off = {os.environ.get("SOCIAL_AUTOPOST", "").lower(), os.environ.get("SOCIAL_REPLIES", "").lower()}
    post = not args.dry_run and "off" not in off
    auto = os.environ.get("SOCIAL_OUTREACH_AUTO_ENGAGE", "").lower() == "on"
    if not post:
        summary("Posting is off: approved drafts wait, no likes or follows.")
    client = client or engage.LazyClient()
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    gh = api.GitHub(token, repo, session) if token and repo else None
    failures: list[str] = []

    def section(name, fn):
        try:
            fn()
        except Exception as e:
            traceback.print_exc()
            failures.append(f"{name}: {e}")
        finally:
            save_state(data_dir, st)

    section("Bluesky", lambda: run_bluesky(st, data_dir, gh, client, post, args.dry_run, auto, session))

    def do_x():
        # Since Dec 2026 X's API refuses replies to posts that don't mention us
        # (403 "You can only reply to or quote posts where you are mentioned"), so
        # X outreach can't post anything. Off unless SOCIAL_OUTREACH_X=on.
        if os.environ.get("SOCIAL_OUTREACH_X", "off").lower() != "on":
            summary("X skipped: X's API no longer allows replies to strangers' posts.")
            return
        xs = st["x"]
        counts = today_counts(xs, datetime.now(timezone.utc).date().isoformat())
        if not xs["pending"] and not x_can_search(counts):
            summary("X: nothing to do (no drafts waiting, search budget used).")
            return
        x_token = engage.x_access_token(data_dir)
        if not x_token:
            summary("X skipped: not connected yet (add the X_REFRESH_TOKEN secret).")
            return
        run_x(st, data_dir, x_token, gh, client, post, args.dry_run, session)

    section("X", do_x)
    for f in failures:
        summary(f"FAILED: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
