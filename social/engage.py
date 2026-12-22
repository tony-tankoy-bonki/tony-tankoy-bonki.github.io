"""Hush reply bot and engagement alerts.

Every 2 hours:
1. Bluesky: answer people who replied to or mentioned Hush (one reply each, max 20 a day).
2. X: draft answers to mentions and put them in a GitHub issue; post only the ones the
   owner approves with a thumbs-up reaction (X requires approval for AI reply bots).
3. Alerts: open a GitHub issue when a recent post takes off or a big account replies,
   and a weekly summary on Sundays.

Run:  python social/engage.py [--dry-run]
Env:  ANTHROPIC_API_KEY, BSKY_HANDLE, BSKY_APP_PASSWORD, X_CLIENT_ID, X_CLIENT_SECRET,
      X_REFRESH_TOKEN, SOCIAL_BANNED_WORDS, GITHUB_TOKEN, GITHUB_REPOSITORY,
      SOCIAL_DATA_DIR, SOCIAL_AUTOPOST / SOCIAL_REPLIES ("off" = draft and alert only).
"""

from __future__ import annotations

import argparse
import json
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
import engage_api as api  # noqa: E402
import platforms  # noqa: E402
import state  # noqa: E402
from autopost import BANNED, BETA_LINK, MODEL, private_words, read_log  # noqa: E402

HERE = Path(__file__).parent
STATE_FILE = "engage-state.json"
OWNER = "tony-tankoy-bonki"  # GitHub user who approves X replies and gets alerts
APPROVAL_TITLE = "X replies to approve"
DAILY_CAP = 20
MAX_REPLY = 250
PENDING_DAYS = 3
BIG_ACCOUNT = 5000
THRESHOLDS = {"likes": 10, "reposts": 3, "replies": 3, "quotes": 1}
# The owner manages nothing day to day: only HIGH priority alerts @mention (and so email) him.
# A post is high priority at HIGH_FACTOR x any threshold; a replier at BIG_ACCOUNT followers.
HIGH_FACTOR = 5

OPT_OUT = re.compile(
    r"\bunsubscribe\b|\bleave me alone\b|\bgo away\b|"
    r"\bstop (replying|messaging|tagging|mentioning|spamming|@ing|it|this|that)\b|"
    r"^\W*(please\W+)?stop\W*(please\W*)?$",
    re.IGNORECASE)


class ReplyDecision(BaseModel):
    action: Literal["reply", "skip"]
    reason: str = Field(description="Why you chose this, in a few words")
    text: str = Field(default="", description="The reply, under 250 characters. Empty if skipping.")


# ---------------------------------------------------------------- helpers

def summary(line: str) -> None:
    print(line)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(line + "\n")


def load_state(data_dir: Path) -> dict:
    path = Path(data_dir) / STATE_FILE
    st = json.loads(path.read_text()) if path.exists() else {}
    st.setdefault("do_not_reply", [])
    st.setdefault("bsky", {})
    st.setdefault("x", {})
    st.setdefault("alerts_fired", {})
    return st


def save_state(data_dir: Path, st: dict) -> None:
    (Path(data_dir) / STATE_FILE).write_text(json.dumps(st, indent=2, ensure_ascii=False))


def parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def wants_out(text: str) -> bool:
    """True when someone asks the bot to stop talking to them."""
    return bool(OPT_OUT.search(re.sub(r"@[\w.\-]+", " ", text or "").strip()))


def bump_daily(section: dict, today: str) -> int:
    """Count of replies/drafts made today for this platform."""
    if section.get("day") != today:
        section["day"], section["count"] = today, 0
    return section["count"]


def reply_problems(text: str, platform: str) -> list[str]:
    found = []
    if not text.strip():
        found.append("reply is empty")
    for pattern, why in BANNED:
        if re.search(pattern, text, re.IGNORECASE):
            found.append(f"reply {why}")
    for word in private_words():
        if word.lower() in text.lower():
            found.append("reply mentions a private name")
    if len(text) > MAX_REPLY:
        found.append(f"reply is over {MAX_REPLY} characters")
    if re.search(r"(^|\s)#\w", text):
        found.append("reply has a hashtag")
    for url in platforms.URL_RE.findall(text):
        if platform == "x":
            found.append("X replies may not contain links (say 'link in bio')")
        elif url != BETA_LINK:
            found.append(f"reply has an unknown link {url}")
    return found


def ask_claude(context: str, platform: str, client, feedback: str | None = None) -> ReplyDecision:
    system = (HERE / "replies.md").read_text() + "\n\n---\n\n" + (HERE / "brand.md").read_text()
    where = "X (no links at all)" if platform == "x" else "Bluesky"
    ask = f"Someone replied to or mentioned Hush on {where}. Decide whether to reply.\n\n{context}"
    if feedback:
        ask += f"\n\nYour last reply broke these rules, fix them or skip: {feedback}"
    resp = client.messages.parse(
        model=MODEL,
        max_tokens=8000,
        system=system,
        output_config={"effort": "medium"},
        messages=[{"role": "user", "content": ask}],
        output_format=ReplyDecision,
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        return ReplyDecision(action="skip", reason=f"no answer (stop reason {resp.stop_reason})")
    return resp.parsed_output


def decide_reply(context: str, platform: str, client) -> ReplyDecision:
    """Ask Claude, check the reply, retry once with feedback, else skip."""
    d = ask_claude(context, platform, client)
    if d.action == "skip":
        return d
    issues = reply_problems(d.text, platform)
    if not issues:
        return d
    d = ask_claude(context, platform, client, "; ".join(issues))
    if d.action == "skip":
        return d
    issues = reply_problems(d.text, platform)
    if issues:
        return ReplyDecision(action="skip", reason="failed checks twice: " + "; ".join(issues))
    return d


class LazyClient:
    def __init__(self):
        self._c = None

    @property
    def messages(self):
        if self._c is None:
            import anthropic
            self._c = anthropic.Anthropic()
        return self._c.messages


# ---------------------------------------------------------------- Bluesky

def bsky_refs(notif: dict) -> tuple[dict, dict]:
    """(parent, root) strong refs for replying to the post in a notification."""
    parent = {"uri": notif["uri"], "cid": notif["cid"]}
    root = ((notif.get("record") or {}).get("reply") or {}).get("root")
    return parent, ({"uri": root["uri"], "cid": root["cid"]} if root else parent)


def bsky_url(handle: str, uri: str) -> str:
    return f"https://bsky.app/profile/{handle}/post/{uri.rsplit('/', 1)[-1]}"


def bsky_context(thread: dict, notif: dict, my_did: str) -> str:
    chain, node = [], thread.get("parent")
    while node and len(chain) < 4:
        post = node.get("post")
        if post:
            who = "Hush (you)" if post["author"]["did"] == my_did else post["author"].get("handle", "someone")
            chain.append(f"{who}: {post.get('record', {}).get('text', '')}")
        node = node.get("parent")
    lines = ["Earlier in the thread (oldest first):", *reversed(chain)] if chain else []
    lines.append(f"\nThe post to answer, from {notif['author'].get('handle', 'someone')}:\n"
                 f"{(notif.get('record') or {}).get('text', '')}")
    return "\n".join(lines)


def new_bsky_notifications(notifs: list[dict], cursor: str | None, my_did: str,
                           now: datetime) -> list[dict]:
    """Replies and mentions newer than the cursor (first run: last 24 hours), oldest first."""
    since = parse_time(cursor) if cursor else now - timedelta(hours=24)
    keep = [n for n in notifs
            if n.get("reason") in ("reply", "mention")
            and n["author"]["did"] != my_did
            and parse_time(n["indexedAt"]) > since]
    return sorted(keep, key=lambda n: parse_time(n["indexedAt"]))


def run_bluesky(st: dict, client, post: bool, notable: list, session=requests,
                now: datetime | None = None) -> None:
    handle, pw = os.environ.get("BSKY_HANDLE"), os.environ.get("BSKY_APP_PASSWORD")
    if not (handle and pw):
        summary("Bluesky skipped: BSKY_HANDLE / BSKY_APP_PASSWORD not set.")
        return
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    bs = st["bsky"]
    b = api.Bsky(handle, pw, session)
    if b.ensure_bot_label():
        summary("Bluesky: added the 'bot' self-label to the profile.")

    todo = new_bsky_notifications(b.notifications(), bs.get("cursor"), b.did, now)
    if not todo:
        summary("Bluesky: no new replies or mentions.")
        return

    dnr = st["do_not_reply"]
    try:
        followers = {p["did"]: p.get("followersCount", 0)
                     for p in b.profiles(sorted({n["author"]["did"] for n in todo}))}
    except Exception as e:  # big-account alerts are a nice-to-have
        print(f"Bluesky profiles lookup failed: {e}")
        followers = {}

    replied = bs.setdefault("replied", [])
    for n in todo:
        did, who = n["author"]["did"], n["author"].get("handle", "")
        text = (n.get("record") or {}).get("text", "")
        url = bsky_url(who, n["uri"])
        if bump_daily(bs, today) >= DAILY_CAP:
            summary(f"Bluesky: daily cap of {DAILY_CAP} replies reached; the rest wait.")
            break
        bs["cursor"] = n["indexedAt"]  # mark first: never reply twice to one notification
        if did in dnr or n["uri"] in replied:
            continue
        if wants_out(text):
            dnr.append(did)
            summary(f"Bluesky: {who} asked to stop; added to do-not-reply.")
            continue
        if followers.get(did, 0) >= BIG_ACCOUNT:
            notable.append({"key": f"bsky:{n['uri']}", "platform": "Bluesky", "url": url,
                            "who": who, "followers": followers[did], "text": text})
        d = decide_reply(bsky_context(b.thread(n["uri"]), n, b.did), "bluesky", client)
        if d.action == "skip":
            summary(f"Bluesky: skipped {url} ({d.reason})")
            continue
        replied.append(n["uri"])
        del replied[:-500]
        if not post:
            summary(f"Bluesky draft (not posted, replies are off) for {url}: {d.text}")
            continue
        parent, root = bsky_refs(n)
        out = b.reply(d.text, parent, root)
        bs["count"] += 1
        summary(f"Bluesky: replied to {url}: {out}")
    if post:
        b.update_seen(api.now_z())


# ---------------------------------------------------------------- X

def x_access_token(data_dir: Path) -> str | None:
    """Refresh the X token exactly as autopost does, saving the new one before any use."""
    cid, csecret = os.environ.get("X_CLIENT_ID"), os.environ.get("X_CLIENT_SECRET")
    if not (cid and csecret):
        return None
    xs = state.load(data_dir, csecret)
    if not xs.get("refresh_token") and os.environ.get("X_REFRESH_TOKEN"):
        xs["refresh_token"] = os.environ["X_REFRESH_TOKEN"].strip()
    if not xs.get("refresh_token"):
        return None
    tokens = platforms.x_refresh(cid, csecret, xs["refresh_token"])
    xs["refresh_token"] = tokens["refresh_token"]
    state.save(data_dir, csecret, xs)  # the old refresh token is dead now
    return tokens["access_token"]


def approval_issue(gh: api.GitHub, xs: dict) -> int:
    number = gh.find_open_issue(APPROVAL_TITLE)
    if number is None:
        number = gh.create_issue(APPROVAL_TITLE, (
            f"@{OWNER} the reply bot drafted answers to people who mentioned Hush on X. "
            "X only allows AI replies with a human in the loop, so each draft is a comment "
            "below.\n\nReact 👍 on a comment to post it, 👎 to drop it. Drafts expire after "
            f"{PENDING_DAYS} days. Keep this issue open; new drafts are added here."))
    xs["issue"] = number
    return number


def handle_approvals(xs: dict, token: str, gh: api.GitHub, post: bool, now: datetime,
                     session=requests, poster=None, days: int = PENDING_DAYS) -> None:
    """Post drafts the owner reacted 👍 to, drop 👎 ones, expire old ones.

    poster(key, pending_entry) -> url posts one draft; the default replies on X.
    outreach.py reuses this for its X and Bluesky drafts."""
    if poster is None:
        def poster(tid, p):
            return api.x_reply(token, p["text"], tid, session)
    pending, done = xs.setdefault("pending", {}), xs.setdefault("handled", [])
    for tid, p in list(pending.items()):
        votes = {r.get("content") for r in gh.reactions(p["comment_id"])
                 if (r.get("user") or {}).get("login", "").lower() == OWNER}
        # "auto": outreach drafts tony chose to send without a 👍 (22 Dec); a 👎 still stops one.
        if "+1" in votes or (p.get("auto") and "-1" not in votes):
            if not post:
                continue  # replies are paused; keep it pending
            url = poster(tid, p)
            del pending[tid]
            done.append(tid)
            summary(f"Posted approved reply {url}")
            gh.edit_comment(p["comment_id"], f"Posted: {url}\n\n> {p['text']}")
        elif "-1" in votes:
            del pending[tid]
            done.append(tid)
            gh.edit_comment(p["comment_id"], f"Dropped\n\n> {p['text']}")
        elif now - parse_time(p["created"]) > timedelta(days=days):
            del pending[tid]
            done.append(tid)
            gh.edit_comment(p["comment_id"],
                            f"Expired (not approved within {days} days)\n\n> {p['text']}")
    del done[:-500]


def run_x(st: dict, token: str, gh: api.GitHub | None, client, post: bool, notable: list,
          session=requests, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    xs = st["x"]
    if gh is None:
        summary("X replies skipped: GITHUB_TOKEN / GITHUB_REPOSITORY not set (needed for approvals).")
        return
    if not xs.get("user_id"):
        xs["user_id"] = api.x_get(token, "users/me", session=session)["data"]["id"]
    handle_approvals(xs, token, gh, post, now, session)

    params = {"max_results": 20, "tweet.fields": "conversation_id,author_id,created_at",
              "expansions": "author_id", "user.fields": "public_metrics,username"}
    if xs.get("since_id"):
        params["since_id"] = xs["since_id"]
    else:
        params["start_time"] = (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = api.x_get(token, f"users/{xs['user_id']}/mentions", params, session)
    tweets = sorted(out.get("data") or [], key=lambda t: int(t["id"]))
    if not tweets:
        summary("X: no new mentions.")
        return
    users = {u["id"]: u for u in (out.get("includes") or {}).get("users", [])}
    dnr, pending = st["do_not_reply"], xs.setdefault("pending", {})
    handled = set(xs.setdefault("handled", []))
    today = now.date().isoformat()
    number = None  # approval issue, looked up when the first draft is ready
    for t in tweets:
        tid, aid = t["id"], t.get("author_id", "")
        user = users.get(aid, {})
        who = user.get("username", aid)
        url = f"https://x.com/i/status/{tid}"
        if bump_daily(xs, today) >= DAILY_CAP:
            summary(f"X: daily cap of {DAILY_CAP} drafts reached; the rest wait.")
            break
        xs["since_id"] = tid
        if aid == xs["user_id"] or tid in pending or tid in handled or f"x:{aid}" in dnr:
            continue
        if wants_out(t.get("text", "")):
            dnr.append(f"x:{aid}")
            summary(f"X: {who} asked to stop; added to do-not-reply.")
            continue
        fol = (user.get("public_metrics") or {}).get("followers_count", 0)
        if fol >= BIG_ACCOUNT:
            notable.append({"key": f"x:{tid}", "platform": "X", "url": url, "who": who,
                            "followers": fol, "text": t.get("text", "")})
        context = f"The post to answer, from {who}:\n{t.get('text', '')}"
        d = decide_reply(context, "x", client)
        if d.action == "skip":
            summary(f"X: skipped {url} ({d.reason})")
            continue
        if number is None:
            number = approval_issue(gh, xs)
        quoted = "\n".join("> " + line for line in t.get("text", "").splitlines())
        cid = gh.comment(number, (
            f"**{who}** ({fol:,} followers) wrote {url}\n\n{quoted}\n\n"
            f"**Draft reply:**\n\n{d.text}\n\nReact 👍 to post it, 👎 to drop it."))
        pending[tid] = {"comment_id": cid, "text": d.text, "created": now.isoformat()}
        xs["count"] += 1
        summary(f"X: drafted a reply to {url} for approval")


# ---------------------------------------------------------------- alerts

def crossed(m: dict) -> list[str]:
    return [k for k, v in THRESHOLDS.items() if m.get(k, 0) >= v]


def suggestion(m: dict) -> str:
    if m.get("quotes", 0) >= 1:
        return "Someone quoted it: read their take and reply in the thread if it adds something."
    if m.get("replies", 0) >= 3:
        return "Conversation is happening: check the replies today while it is warm."
    if m.get("reposts", 0) >= 3:
        return "It is spreading: consider pinning it for a few days."
    return "This angle works: consider a follow-up post on the same theme this week."


def high_priority(m: dict) -> bool:
    return any(m.get(k, 0) >= v * HIGH_FACTOR for k, v in THRESHOLDS.items())


def notify(gh: api.GitHub | None, title: str, body: str, ping: bool = False) -> None:
    """File an alert issue. Only ping=True @mentions the owner (GitHub emails him)."""
    if gh:
        number = gh.create_issue(title, (f"@{OWNER} " if ping else "") + body)
        summary(f"Alert issue #{number}: {title}")
    else:
        summary(f"ALERT (no GITHUB_TOKEN, not filed): {title}\n{body}")


def short(text: str, n: int = 50) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def collect_metrics(log: list[dict], x_token: str | None, session=requests) -> list[dict]:
    """One row per platform post: platform, url, text, likes, reposts, replies, quotes."""
    rows = []
    x_posts = {e["x_url"].rstrip("/").rsplit("/", 1)[-1]: e for e in log if e.get("x_url")}
    if x_token and x_posts:
        out = api.x_get(x_token, "tweets", {"ids": ",".join(list(x_posts)[:100]),
                                            "tweet.fields": "public_metrics"}, session)
        for t in out.get("data") or []:
            pm, e = t.get("public_metrics") or {}, x_posts[t["id"]]
            rows.append({"platform": "X", "url": e["x_url"], "text": e.get("x_text", ""),
                         "likes": pm.get("like_count", 0), "reposts": pm.get("retweet_count", 0),
                         "replies": pm.get("reply_count", 0), "quotes": pm.get("quote_count", 0)})
    b_posts = [e for e in log if e.get("bluesky_url")]
    if b_posts:
        dids, uris = {}, {}
        for e in b_posts:
            m = re.search(r"/profile/([^/]+)/post/([^/?#]+)", e["bluesky_url"])
            if not m:
                continue
            actor = m.group(1)
            if not actor.startswith("did:") and actor not in dids:
                dids[actor] = api.bsky_public("com.atproto.identity.resolveHandle",
                                              {"handle": actor}, session)["did"]
            did = actor if actor.startswith("did:") else dids[actor]
            uris[f"at://{did}/app.bsky.feed.post/{m.group(2)}"] = e
        keys = list(uris)
        for i in range(0, len(keys), 25):
            out = api.bsky_public("app.bsky.feed.getPosts", {"uris": keys[i:i + 25]}, session)
            for p in out.get("posts", []):
                e = uris.get(p["uri"])
                if e:
                    rows.append({"platform": "Bluesky", "url": e["bluesky_url"],
                                 "text": e.get("bluesky_text", ""),
                                 "likes": p.get("likeCount", 0), "reposts": p.get("repostCount", 0),
                                 "replies": p.get("replyCount", 0), "quotes": p.get("quoteCount", 0)})
    return rows


def numbers(r: dict) -> str:
    return f"{r['likes']} likes, {r['reposts']} reposts, {r['replies']} replies, {r['quotes']} quotes"


def followers_line(x_token: str | None, session=requests) -> str:
    parts = []
    handle = os.environ.get("BSKY_HANDLE")
    if handle:
        try:
            p = api.bsky_public("app.bsky.actor.getProfile", {"actor": handle}, session)
            parts.append(f"Bluesky {p.get('followersCount', 0):,}")
        except Exception as e:
            print(f"Bluesky followers lookup failed: {e}")
    if x_token:
        try:
            me = api.x_get(x_token, "users/me", {"user.fields": "public_metrics"}, session)["data"]
            parts.append(f"X {me.get('public_metrics', {}).get('followers_count', 0):,}")
        except Exception as e:
            print(f"X followers lookup failed: {e}")
    return ", ".join(parts) or "not available"


def run_alerts(st: dict, data_dir: Path, gh: api.GitHub | None, x_token: str | None,
               notable: list, session=requests, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    fired = st["alerts_fired"]
    week_ago = (now - timedelta(days=7)).date().isoformat()
    recent = [e for e in read_log(data_dir) if e.get("date", "") >= week_ago]
    rows = collect_metrics(recent, x_token, session) if recent else []

    for r in rows:
        hit = crossed(r)
        key = f"post:{r['url']}"
        if hit and key not in fired:
            notify(gh, f"Engagement: {short(r['text'])}",
                   f"a {r['platform']} post is taking off ({', '.join(hit)} over the line).\n\n"
                   f"{r['url']}\n\n> {short(r['text'], 300)}\n\n**Now:** {numbers(r)}\n\n"
                   f"**Suggestion:** {suggestion(r)}", ping=high_priority(r))
            fired[key] = now.isoformat()
    for n in notable:
        if n["key"] in fired:
            continue
        notify(gh, f"Engagement: {n['who']} ({n['followers']:,} followers) replied on {n['platform']}",
               f"an account with {n['followers']:,} followers replied to or mentioned Hush.\n\n"
               f"{n['url']}\n\n> {short(n['text'], 300)}\n\n**Suggestion:** a thoughtful personal "
               "reply here could reach their audience; answer it yourself if the bot skipped it.",
               ping=True)
        fired[n["key"]] = now.isoformat()
    cutoff = (now - timedelta(days=30)).isoformat()
    for k in [k for k, v in fired.items() if v < cutoff]:
        del fired[k]

    today = now.date().isoformat()
    if now.weekday() == 6 and st.get("weekly_summary") != today:
        if rows:
            total = {k: sum(r[k] for r in rows) for k in THRESHOLDS}
            best = max(rows, key=lambda r: r["likes"] + 2 * (r["reposts"] + r["replies"]) + 3 * r["quotes"])
            body = (f"here is the Hush social week ending {today}.\n\n"
                    f"**Posts:** {len(recent)} days posted, {len(rows)} platform posts\n"
                    f"**Totals:** {numbers(total)}\n"
                    f"**Best post:** {best['url']} ({numbers(best)})\n> {short(best['text'], 300)}\n"
                    f"**Followers:** {followers_line(x_token, session)}\n\n"
                    f"**Suggestion:** {suggestion(best)}")
        else:
            body = (f"no posts were logged in the week ending {today}. "
                    f"Followers: {followers_line(x_token, session)}.")
        notify(gh, f"Weekly social summary {today}", body)
        st["weekly_summary"] = today


# ---------------------------------------------------------------- main

def main(argv=None, session=requests, client=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="Draft and alert, but post nothing")
    args = ap.parse_args(argv)

    data_dir = Path(os.environ.get("SOCIAL_DATA_DIR", HERE / ".data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    st = load_state(data_dir)
    off = {os.environ.get("SOCIAL_AUTOPOST", "").lower(), os.environ.get("SOCIAL_REPLIES", "").lower()}
    post = not args.dry_run and "off" not in off
    if not post:
        summary("Replies are off: drafting and alerting only, posting nothing.")
    client = client or LazyClient()
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    gh = api.GitHub(token, repo, session) if token and repo else None
    notable: list = []
    failures: list[str] = []
    x_token = None

    def section(name, fn):
        try:
            fn()
        except Exception as e:
            traceback.print_exc()
            failures.append(f"{name}: {e}")
        finally:
            save_state(data_dir, st)

    section("Bluesky", lambda: run_bluesky(st, client, post, notable, session))

    def do_x():
        nonlocal x_token
        x_token = x_access_token(data_dir)
        if not x_token:
            summary("X skipped: not connected yet (add the X_REFRESH_TOKEN secret).")
            return
        run_x(st, x_token, gh, client, post, notable, session)

    section("X", do_x)
    section("Alerts", lambda: run_alerts(st, data_dir, gh, x_token, notable, session))

    for f in failures:
        summary(f"FAILED: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
