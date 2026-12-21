"""Hush social auto-poster.

Once a day: ask Claude for one post (an X version and a Bluesky version), check it
against the house rules, post it, and log it on the social-data branch.
X and Bluesky post at different times, so the day's draft is written by whichever
run comes first (saved as today-draft.json) and reused by the other.

Run:  python social/autopost.py [--platform x|bluesky|both] [--dry-run]
      python social/autopost.py --preview 7     (draft the next 7 days into preview.md)
Env:  ANTHROPIC_API_KEY, BSKY_HANDLE, BSKY_APP_PASSWORD, X_CLIENT_ID, X_CLIENT_SECRET,
      SOCIAL_DATA_DIR (checkout of the social-data branch), HUSH_READ_TOKEN (optional,
      read-only token for the private app repo, for the weekly changelog).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

import requests
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).parent))
import platforms  # noqa: E402
import state  # noqa: E402

HERE = Path(__file__).parent
ASSETS = json.loads((HERE / "assets" / "assets.json").read_text())
BETA_LINK = "https://testflight.apple.com/join/VXhvWh53"
X_LINK_REPLY = f"Free beta on TestFlight: {BETA_LINK}"
MODEL = "claude-opus-5-5"
PLATFORMS = ("x", "bluesky")
LINKS_PER_WEEK = 3  # per platform, rolling 7 days

# Weekly content mix, Monday = 0. Keep in step with "Weekly content mix" in brand.md.
WEEKLY_MIX = [
    ("build in public", "What changed in Hush this week, in plain user words, with a screenshot."),
    ("opinion", "A short, slightly opinionated take on doomscrolling or attention. No link."),
    ("demo", "Show the \"You're all caught up\" screen (attach 1-caught-up.png) and invite people to the beta."),
    ("lesson", "A decision or a mistake made building Hush, and what was learned."),
    ("question", "A genuine question to the audience that helps shape Hush (for example, what makes you scroll too long)."),
    ("behind the scenes", "Being a solo maker in Ireland building an iPhone app with AI, App Review."),
    ("story", "A small story with an honest insight. No invented numbers."),
]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
NO_LINK_DAYS = {1}  # Tuesday
LINK_DAY = 2  # Wednesday always carries the beta link
BSKY_TAGS = {"buildinpublic", "indiedev", "iosdev", "digitalminimalism", "screentime", "nosurf"}

BANNED = [
    (r"\breels?\b", "says Reels (Meta trademark)"),
    (r"\u2014", "uses an em dash"),
    (r"@\w", "tags an account"),
    (r"\b(game[- ]changer|unlock|delve|elevate|seamless(ly)?|journey)\b", "AI-sounding word"),
    (r"fast-paced world", "AI-sounding phrase"),
    (r"let'?s dive in", "AI-sounding phrase"),
    (r"\b(official|approved by (meta|instagram)|partnered with)\b", "implies a Meta link"),
    (r"\b(block|remove|hide)s? (all )?ads\b", "claims to remove ads"),
    (r"\bgiveaway\b|\bfollow (us|me)\b|\bDM (us|me)\b", "engagement bait"),
    (r"\b(like|repost|retweet|rt) if\b|\bsmash\b|\bdrop a\b", "engagement bait"),
]


class Draft(BaseModel):
    theme: str = Field(description="Which theme from the weekly mix this post uses")
    x_text: str = Field(description="The X post. Under 260 characters. Never contains a link: "
                        "if include_beta_link is true the code adds the link as a reply.")
    bluesky_text: str = Field(description="The Bluesky post, written natively for Bluesky. Under 290 "
                              "characters including the link. Contains the beta link only when "
                              "include_beta_link is true and Bluesky links are allowed today.")
    image: Literal["none", "1-caught-up.png", "2-what-hush-hides.png",
                   "3-message-alerts.png", "4-settings.png"]
    include_beta_link: bool = Field(description="True if this post should carry the beta link "
                                    "(always true on Wednesday, never on Tuesday)")


# ---------------------------------------------------------------- inputs

def read_log(data_dir: Path) -> list[dict]:
    path = data_dir / "log.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def save_entry(data_dir: Path, entry: dict) -> None:
    """One line per day: rewrite the line for entry's date, or add it."""
    log = read_log(data_dir)
    for i, e in enumerate(log):
        if e.get("date") == entry["date"]:
            log[i] = entry
            break
    else:
        log.append(entry)
    (data_dir / "log.jsonl").write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in log))


def recent_changelog(days: int = 7) -> list[str]:
    """Titles of Hush pull requests merged in the last week (build-in-public material)."""
    # The app repo is private, so this needs a read-only token for it (optional).
    token, repo = os.environ.get("HUSH_READ_TOKEN"), os.environ.get("HUSH_REPO", "tony-tankoy-bonki/Hush")
    if not token or not repo:
        return []
    try:
        r = requests.get(f"https://api.github.com/repos/{repo}/pulls",
                         params={"state": "closed", "per_page": 30, "sort": "updated",
                                 "direction": "desc"},
                         headers={"Authorization": f"Bearer {token}"}, timeout=20)
        r.raise_for_status()
    except requests.RequestException:
        return []
    since = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for pr in r.json():
        merged = pr.get("merged_at")
        if merged and datetime.fromisoformat(merged.replace("Z", "+00:00")) > since:
            if not pr["head"]["ref"].startswith("social"):
                out.append(pr["title"])
    return out


def theme_for(day: date) -> tuple[str, str]:
    return WEEKLY_MIX[day.weekday()]


def links_in_week(log: list[dict], day: date, platform: str) -> int:
    """Beta links posted on one platform in the 7 days ending on `day`."""
    first = (day - timedelta(days=6)).isoformat()
    n = 0
    for e in log:
        if not first <= e.get("date", "") <= day.isoformat():
            continue
        if platform == "x" and e.get("x_link_url"):
            n += 1
        if platform == "bluesky" and e.get("bluesky_url") and BETA_LINK in e.get("bluesky_text", ""):
            n += 1
    return n


def link_rules(log: list[dict], day: date) -> dict:
    """Whether each platform may carry the beta link on `day`, and whether it must.

    Wednesday always gets one; other days leave room for it (at most 3 a week in all).
    """
    wd = day.weekday()
    cap = LINKS_PER_WEEK if wd == LINK_DAY else LINKS_PER_WEEK - 1
    ok = {p: wd not in NO_LINK_DAYS and links_in_week(log, day, p) < cap for p in PLATFORMS}
    return {"x": ok["x"], "bluesky": ok["bluesky"], "required": wd == LINK_DAY}


# ---------------------------------------------------------------- checks

def x_length(text: str) -> int:
    """X counts every link as 23 characters."""
    return len(platforms.URL_RE.sub("x" * 23, text))


def private_words() -> list[str]:
    """Names that must never appear (kept in a secret so they aren't published here)."""
    raw = os.environ.get("SOCIAL_BANNED_WORDS", "")
    return [w.strip() for w in raw.split(",") if w.strip()]


NO_LINKS = {"x": False, "bluesky": False, "required": False}


def problems(d: Draft, links: Optional[dict] = None, day: Optional[date] = None) -> list[str]:
    links = links or NO_LINKS
    found = []
    for label, text in (("X", d.x_text), ("Bluesky", d.bluesky_text)):
        if not text.strip():
            found.append(f"{label} post is empty")
        for pattern, why in BANNED:
            if re.search(pattern, text, re.IGNORECASE):
                found.append(f"{label} post {why}")
        for word in private_words():
            if word.lower() in text.lower():
                found.append(f"{label} post mentions a private name")
        if len(re.findall(r"instagram", text, re.IGNORECASE)) > 1:
            found.append(f"{label} post names Instagram more than once")
        for url in platforms.URL_RE.findall(text):
            if url != BETA_LINK:
                found.append(f"{label} post has an unknown link {url}")
    if x_length(d.x_text) > 270:
        found.append("X post is too long")
    if len(d.bluesky_text) > 295:
        found.append("Bluesky post is too long")
    if platforms.URL_RE.search(d.x_text) or "testflight.apple.com" in d.x_text.lower():
        found.append("X post has a link (never on X: the code adds it as a reply)")
    if len(re.findall(r"#\w", d.x_text)) > 1:
        found.append("X post has more than one hashtag")
    tags = [t[1:] for t in platforms.TAG_RE.findall(d.bluesky_text)]
    if len(tags) > 2:
        found.append("Bluesky post has more than two hashtags")
    for t in tags:
        if t.lower() not in BSKY_TAGS:
            found.append(f"Bluesky post uses #{t}; pick from " + ", ".join(sorted(BSKY_TAGS)))
    want = links.get("required") or d.include_beta_link
    if want and not (links["x"] or links["bluesky"]):
        found.append("include_beta_link is true but no link is allowed today")
    has_bsky_link = BETA_LINK in d.bluesky_text
    if has_bsky_link and not (want and links["bluesky"]):
        found.append("Bluesky post has the beta link but it isn't allowed today")
    if want and links["bluesky"] and not has_bsky_link:
        found.append("Bluesky post should include the beta link today")
    if links.get("required") and not d.include_beta_link:
        found.append("include_beta_link must be true today")
    if day is not None and day.weekday() == LINK_DAY and d.image != "1-caught-up.png":
        found.append("Wednesday's demo post must attach 1-caught-up.png")
    return found


def too_similar(d: Draft, log: list[dict]) -> bool:
    words = set(re.findall(r"[a-z']+", d.bluesky_text.lower()))
    for e in log[-20:]:
        old = set(re.findall(r"[a-z']+", e.get("bluesky_text", "").lower()))
        if words and old and len(words & old) / len(words | old) > 0.6:
            return True
    return False


# ---------------------------------------------------------------- drafting

def draft(log: list[dict], day: date, links: dict,
          feedback: Optional[str] = None, client=None) -> Draft:
    import anthropic

    client = client or anthropic.Anthropic()
    brief = (HERE / "brand.md").read_text()
    theme, what = theme_for(day)
    recent = "\n".join(f"- [{e.get('date')}] {e.get('bluesky_text', '')}" for e in log[-15:]) or "(none yet)"
    changes = "\n".join(f"- {t}" for t in recent_changelog()) or "(none fetched; use Recent updates in the brief)"
    images = "\n".join(f"- {name}: {a['shows']}" for name, a in ASSETS.items())
    if links["required"]:
        link_note = "Today's post must carry the beta link (include_beta_link true)."
    elif links["x"] or links["bluesky"]:
        link_note = "The beta link is optional today; set include_beta_link only if it truly fits."
    else:
        link_note = "No link today (include_beta_link false)."
    link_note += (" X: never put a link in x_text; if include_beta_link is true the code replies "
                  "to the post with the link. Bluesky: "
                  + ("put the link in the text when include_beta_link is true." if links["bluesky"]
                     else "no link today, the weekly limit is reached."))
    ask = (
        f"Write the Hush post for {WEEKDAYS[day.weekday()]} {day.isoformat()}. "
        f"Theme: {theme}. {what}\n\n"
        f"Posts already published or planned (don't repeat their idea or wording):\n{recent}\n\n"
        f"Hush pull requests merged this week (internal titles; only use for 'build in public', "
        f"in plain user words, and skip anything that names Instagram features):\n{changes}\n\n"
        f"Screenshots you may attach (or 'none'):\n{images}\n\n"
        f"Links: {link_note}\n"
        "Write one X version and one Bluesky version. Write the Bluesky one natively for "
        "Bluesky, not a copy of the X one."
    )
    if feedback:
        ask += f"\n\nYour last draft broke these rules, fix them: {feedback}"
    resp = client.messages.parse(
        model=MODEL,
        max_tokens=16000,
        system=brief,
        output_config={"effort": "medium"},
        messages=[{"role": "user", "content": ask}],
        output_format=Draft,
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        raise RuntimeError(f"Claude gave no draft (stop reason {resp.stop_reason})")
    return resp.parsed_output


def make_good_draft(log, day: date, links: dict, client=None, tries: int = 3) -> Draft:
    feedback = None
    for _ in range(tries):
        d = draft(log, day, links, feedback, client)
        issues = problems(d, links, day)
        if too_similar(d, log):
            issues.append("too similar to an earlier post, pick a different angle")
        if not issues:
            d.theme = theme_for(day)[0]
            return d
        feedback = "; ".join(issues)
        print(f"Draft rejected: {feedback}")
    raise RuntimeError(f"No draft passed the checks after {tries} tries: {feedback}")


def todays_draft(data_dir: Path, log: list[dict], day: date) -> tuple[Draft, dict]:
    """The day's draft, written once by whichever platform's run comes first."""
    path = data_dir / "today-draft.json"
    if path.exists():
        saved = json.loads(path.read_text())
        if saved.get("date") == day.isoformat():
            return Draft(**saved["draft"]), saved["links"]
    links = link_rules(log, day)
    d = make_good_draft(log, day, links)
    path.write_text(json.dumps({"date": day.isoformat(), "links": links, "draft": d.model_dump()},
                               indent=2, ensure_ascii=False))
    return d, links


# ---------------------------------------------------------------- preview

def preview(data_dir: Path, log: list[dict], days: int, start: date, client=None) -> Path:
    """Draft the next `days` days (posting nothing) into preview.md for review."""
    planned = list(log)
    out = [f"# Hush post preview\n\nMade {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. "
           "Nothing here has been posted; each day is drafted again on the day.\n"]
    for i in range(days):
        day = start + timedelta(days=i)
        links = link_rules(planned, day)
        d = make_good_draft(planned, day, links, client=client)
        want = links["required"] or d.include_beta_link
        x_link = want and links["x"]
        bsky_link = BETA_LINK in d.bluesky_text
        planned.append({"date": day.isoformat(), "theme": d.theme, "x_text": d.x_text,
                        "bluesky_text": d.bluesky_text, "x_url": "preview", "bluesky_url": "preview",
                        **({"x_link_url": "preview"} if x_link else {})})
        out.append(
            f"## {day.isoformat()} ({WEEKDAYS[day.weekday()]}): {d.theme}\n\n"
            f"**X:**\n\n{d.x_text}\n\n"
            + (f"**X reply:** {X_LINK_REPLY}\n\n" if x_link else "")
            + f"**Bluesky:**\n\n{d.bluesky_text}\n\n"
            f"- Image: {d.image}\n"
            f"- Link: X {'yes (as a reply)' if x_link else 'no'}, Bluesky {'yes' if bsky_link else 'no'}\n")
    path = data_dir / "preview.md"
    path.write_text("\n".join(out))
    return path


# ---------------------------------------------------------------- main

def summary(line: str) -> None:
    print(line)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(line + "\n")


def post_bluesky(d: Draft, image, alt, aspect) -> Optional[str]:
    handle, pw = os.environ.get("BSKY_HANDLE"), os.environ.get("BSKY_APP_PASSWORD")
    if not (handle and pw):
        summary("Bluesky skipped: BSKY_HANDLE / BSKY_APP_PASSWORD not set.")
        return None
    url = platforms.bsky_post(handle, pw, d.bluesky_text, image, alt or "", aspect)
    summary(f"Bluesky: {url}")
    return url


def post_x(data_dir: Path, d: Draft, image, with_link: bool, entry: dict) -> None:
    cid, csecret = os.environ.get("X_CLIENT_ID"), os.environ.get("X_CLIENT_SECRET")
    x_state = state.load(data_dir, csecret) if csecret else {}
    # First run: start from the refresh token made in the X developer console (secret
    # X_REFRESH_TOKEN). It changes on every use, so later runs use the saved one.
    if csecret and not x_state.get("refresh_token") and os.environ.get("X_REFRESH_TOKEN"):
        x_state["refresh_token"] = os.environ["X_REFRESH_TOKEN"].strip()
    if not (cid and csecret and x_state.get("refresh_token")):
        summary("X skipped: not connected yet (add the X_REFRESH_TOKEN secret).")
        return
    tokens = platforms.x_refresh(cid, csecret, x_state["refresh_token"])
    x_state["refresh_token"] = tokens["refresh_token"]
    state.save(data_dir, csecret, x_state)  # save before posting: old token is now dead
    entry["x_url"] = platforms.x_post(tokens["access_token"], d.x_text, image)
    summary(f"X: {entry['x_url']}")
    if with_link:
        # X shows posts with links to fewer people, so the link goes in a reply.
        post_id = entry["x_url"].rstrip("/").rsplit("/", 1)[-1]
        entry["x_link_url"] = platforms.x_post(tokens["access_token"], X_LINK_REPLY, reply_to=post_id)
        summary(f"X link reply: {entry['x_link_url']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="Draft and check, but post nothing")
    ap.add_argument("--platform", choices=["x", "bluesky", "both"], default="both")
    ap.add_argument("--preview", type=int, metavar="DAYS",
                    help="Draft the next DAYS days into preview.md and post nothing")
    args = ap.parse_args(argv)

    data_dir = Path(os.environ.get("SOCIAL_DATA_DIR", HERE / ".data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    log = read_log(data_dir)
    now = datetime.now(timezone.utc)
    day = now.date()
    today = day.isoformat()

    if args.preview:
        path = preview(data_dir, log, args.preview, day + timedelta(days=1))
        summary(path.read_text())
        return 0

    if args.dry_run:
        links = link_rules(log, day)
        d = make_good_draft(log, day, links)
        summary(f"### Draft ({d.theme})\n\n**X:**\n\n{d.x_text}\n\n**Bluesky:**\n\n{d.bluesky_text}\n\n"
                f"Image: {d.image}\nBeta link: {d.include_beta_link or links['required']}\n")
        # Kept on the social-data branch so drafts can be reviewed without opening Actions.
        (data_dir / "last-draft.json").write_text(json.dumps(
            {"made": now.isoformat(), "links": links, **d.model_dump()}, indent=2, ensure_ascii=False))
        summary("Dry run: nothing posted.")
        return 0

    wanted = list(PLATFORMS) if args.platform == "both" else [args.platform]
    entry = next((dict(e) for e in log if e.get("date") == today), None) or {}
    todo = [p for p in wanted if not entry.get(f"{p}_url")]
    if not todo:
        summary(f"Already posted today on {', '.join(wanted)}, nothing to do.")
        return 0

    d, links = todays_draft(data_dir, log, day)
    summary(f"### Today's post ({d.theme})\n\n**X:**\n\n{d.x_text}\n\n**Bluesky:**\n\n"
            f"{d.bluesky_text}\n\nImage: {d.image}\n")
    entry.update({"date": today, "theme": d.theme, "x_text": d.x_text,
                  "bluesky_text": d.bluesky_text, "image": d.image})

    image = alt = aspect = None
    if d.image != "none":
        image = (HERE / "assets" / d.image).read_bytes()
        alt = ASSETS[d.image]["alt"]
        aspect = (1080, 1350)

    failures = []
    if "bluesky" in todo:
        try:
            url = post_bluesky(d, image, alt, aspect)
            if url:
                entry["bluesky_url"] = url
        except Exception as e:  # keep going so X still posts
            failures.append(str(e))
    if "x" in todo:
        # Recheck the weekly count now, in case the draft was made earlier.
        with_link = (links["required"] or d.include_beta_link) and link_rules(log, day)["x"]
        try:
            post_x(data_dir, d, image, with_link, entry)
        except Exception as e:
            failures.append(str(e))

    save_entry(data_dir, entry)
    for f in failures:
        summary(f"FAILED: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
