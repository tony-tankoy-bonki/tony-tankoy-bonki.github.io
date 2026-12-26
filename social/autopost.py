"""Hush social auto-poster.

Once a day: ask Claude for one post (an X version and a Bluesky version), check it
against the house rules, post it, and log it on the social-data branch.
X and Bluesky post at different times, so the day's draft is written by whichever
run comes first (saved as today-draft.json) and reused by the other.

Run:  python social/autopost.py [--platform x|bluesky|both] [--dry-run]
      python social/autopost.py --preview 7     (draft the next 7 days into preview.md)
      python social/autopost.py --countdown [--platform ...] [--dry-run]
            (second, short "N days until the App Store" post, 23 Dec 2026 to 8 Jan 2027)
Env:  ANTHROPIC_API_KEY, BSKY_HANDLE, BSKY_APP_PASSWORD, X_CLIENT_ID, X_CLIENT_SECRET,
      SOCIAL_DATA_DIR (checkout of the social-data branch), HUSH_READ_TOKEN (optional,
      read-only token for the private app repo, for the weekly changelog),
      HUSH_APP_STORE_URL / HUSH_PREORDER_URL (optional overrides of the App Store link,
      which every daily and countdown post carries), SOCIAL_APP_LINK (set to "off" to
      stop adding the App Store link), SOCIAL_COUNTDOWN (set to "off" to pause the
      countdown posts).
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
from zoneinfo import ZoneInfo

import requests
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).parent))
import hush_updates  # noqa: E402
import platforms  # noqa: E402
import state  # noqa: E402

HERE = Path(__file__).parent
ASSETS = json.loads((HERE / "assets" / "assets.json").read_text())
BETA_LINK = "https://testflight.apple.com/join/VXhvWh53"
X_LINK_REPLY = f"Free beta on TestFlight: {BETA_LINK}"
MODEL = "claude-opus-5-5"
PLATFORMS = ("x", "bluesky")
LINKS_PER_WEEK = 3  # beta links per platform, rolling 7 days (the App Store link is extra)

# The App Store page (pre-order until launch day, then download). Every daily and countdown
# post carries it, on both platforms, unless SOCIAL_APP_LINK=off.
APP_STORE_DEFAULT = "https://apps.apple.com/app/id6849283144"
DUBLIN = ZoneInfo("Europe/Dublin")
LAUNCH_DAY = date(2027, 1, 9)  # App Store launch, Europe/Dublin date


def app_store_url() -> str:
    """HUSH_APP_STORE_URL, else HUSH_PREORDER_URL, else the App Store page above."""
    for name in ("HUSH_APP_STORE_URL", "HUSH_PREORDER_URL"):
        url = os.environ.get(name, "").strip()
        if url:
            return url
    return APP_STORE_DEFAULT


APP_STORE_URL = app_store_url()


def app_link_on() -> bool:
    return os.environ.get("SOCIAL_APP_LINK", "").strip().lower() != "off"


def dublin_today(now: Optional[datetime] = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(DUBLIN).date()


def launched(day: date) -> bool:
    """True from launch day (9 Jan 2027, inclusive): 'out now' and download, not pre-order."""
    return day >= LAUNCH_DAY


def app_line(day: date, url: Optional[str] = None) -> str:
    """The fixed App Store line (X link reply, Short descriptions, TikTok captions)."""
    url = url or app_store_url()
    if launched(day):
        return f"Hush is out now, free on the App Store: {url}"
    return f"Pre-order Hush, free on the App Store, coming 9 January: {url}"


def app_wording(day: date) -> str:
    """How posts talk about the App Store on `day` (for the prompts)."""
    if launched(day):
        return ("Hush is out now on the App Store, free. Invite people to download it. "
                "Don't say pre-order any more.")
    return ("Pre-orders are open on the App Store: Hush is free and comes out on Saturday "
            "9 January. Invite people to pre-order it. Say 'pre-order', 'coming 9 January', "
            "'free'. Never say it is out now or to download it now.")

# Weekly content mix, Monday = 0. Keep in step with "Weekly content mix" in brand.md.
WEEKLY_MIX = [
    ("build in public", "What changed in Hush this week, in plain user words, with a screenshot."),
    ("opinion", "A short, slightly opinionated take on doomscrolling or attention. No beta link."),
    ("demo", "Show the \"You're all caught up\" screen (attach 1-caught-up.png) and invite people to the beta."),
    ("lesson", "A decision or a mistake made building Hush, and what was learned."),
    ("question", "A genuine question to the audience that helps shape Hush (for example, what makes you scroll too long)."),
    ("behind the scenes", "Being a solo maker in Ireland building an iPhone app with AI, App Review."),
    ("story", "A small story with an honest insight. No invented numbers."),
]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
NO_LINK_DAYS = {1}  # Tuesday
LINK_DAY = 2  # Wednesday always carries the beta link
# How to write the Bluesky version (brand.md "Bluesky playbook" has the reasons).
BSKY_CRAFT = (
    "Bluesky checklist: the first line is a hook under 90 characters that makes sense alone "
    "(custom feeds and the Discover feed show posts to strangers without context). Then one or "
    "two short lines. Put the App Store link on its own line with a short invitation "
    "(\"Pre-order, free, coming 9 January:\"), and the hashtags last. One hashtag is usually best; two only if both match the post. Name a concrete thing "
    "you can see in Hush (the \"You're all caught up\" screen, friends' posts, the short video "
    "feed hidden) rather than abstract calm. Leave room: aim for 200 to 260 characters in all. "
    "Never repeat the opening words of a recent post."
)
BSKY_TAGS = {"buildinpublic", "indiedev", "iosdev", "digitalminimalism", "screentime", "nosurf"}

BANNED = [
    (r"\breels?\b", "says Reels (Meta trademark)"),
    (r"\u2014", "uses an em dash"),
    (r"@\w", "tags an account"),
    (r"\b(game[- ]changer|unlock|delve|elevate|seamless(ly)?|journey)\b", "AI-sounding word"),
    (r"fast-paced world", "AI-sounding phrase"),
    (r"let'?s dive in", "AI-sounding phrase"),
    (r"\b(official|approved by (meta|instagram)|partnered with)\b", "implies a Meta link"),
    (r"\b(block|remove|hide|strip|skip)s?( all| the)? ads\b|\bad-?free\b|\bno ads\b", "claims to remove ads"),
    (r"\bgiveaway\b|\bfollow (us|me)\b|\bDM (us|me)\b", "engagement bait"),
    (r"\b(like|repost|retweet|rt) if\b|\bsmash\b|\bdrop a\b", "engagement bait"),
]
# Hush has no notifications. Not in BANNED, which also checks replies to strangers (who may
# talk about their own phone's notifications); every post Hush writes is checked for it.
NO_ALERTS = (r"\bnotif|\balerts?\b|\bbadges?\b|messages reach you", "claims notifications (Hush has none)")


class Draft(BaseModel):
    theme: str = Field(description="Which theme from the weekly mix this post uses")
    x_text: str = Field(description="The X post. Under 260 characters. Never contains a link: "
                        "if include_beta_link is true the code adds the link as a reply.")
    bluesky_text: str = Field(description="The Bluesky post, written natively for Bluesky. Under 290 "
                              "characters including links. Contains the App Store link whenever the "
                              "code says so (normally every day), and the beta link only when "
                              "include_beta_link is true and Bluesky beta links are allowed today.")
    image: Literal["none", "1-caught-up.png", "2-what-hush-hides.png",
                   "4-settings.png"]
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


def recent_changelog() -> list[str]:
    """What's new in Hush for the drafter: versions and what may be claimed about each, the
    next version's App Store notes, and recently merged app changes (see hush_updates.py).
    Read from the private app repo with HUSH_READ_TOKEN every run; the last good list is kept
    on the social-data branch, so a failed read never leaves the drafter without it."""
    try:
        block = hush_updates.prompt_block(dublin_today(), extra=tuple(BANNED) + (NO_ALERTS,))
    except Exception as e:  # never stop a post over this
        print(f"Hush updates not read: {e}")
        return []
    return [] if block.startswith("(none") else block.splitlines()


def theme_for(day: date) -> tuple[str, str]:
    return WEEKLY_MIX[day.weekday()]


def links_in_week(log: list[dict], day: date, platform: str) -> int:
    """Beta links posted on one platform in the 7 days ending on `day`."""
    first = (day - timedelta(days=6)).isoformat()
    n = 0
    for e in log:
        if not first <= e.get("date", "") <= day.isoformat():
            continue
        # x_link_text names what the X reply carried; older entries only had beta replies.
        if platform == "x" and e.get("x_link_url") and BETA_LINK in e.get("x_link_text", BETA_LINK):
            n += 1
        if platform == "bluesky" and e.get("bluesky_url") and BETA_LINK in e.get("bluesky_text", ""):
            n += 1
    return n


def link_rules(log: list[dict], day: date) -> dict:
    """Whether each platform may carry the beta link on `day`, and whether it must.

    Wednesday always gets one; other days leave room for it (at most 3 a week in all).
    "app" is the App Store link, which goes on every post (both platforms) unless
    SOCIAL_APP_LINK=off; it doesn't count towards the beta link's weekly cap.
    """
    wd = day.weekday()
    cap = LINKS_PER_WEEK if wd == LINK_DAY else LINKS_PER_WEEK - 1
    ok = {p: wd not in NO_LINK_DAYS and links_in_week(log, day, p) < cap for p in PLATFORMS}
    return {"x": ok["x"], "bluesky": ok["bluesky"], "required": wd == LINK_DAY, "app": app_link_on()}


def x_link_reply(day: date, app: bool, beta: bool) -> Optional[str]:
    """The reply under the X post: the App Store line and/or the beta line, or None."""
    lines = ([app_line(day)] if app else []) + ([X_LINK_REPLY] if beta else [])
    return "\n\n".join(lines) or None


# ---------------------------------------------------------------- checks

def x_length(text: str) -> int:
    """X counts every link as 23 characters."""
    return len(platforms.URL_RE.sub("x" * 23, text))


def private_words() -> list[str]:
    """Names that must never appear (kept in a secret so they aren't published here)."""
    raw = os.environ.get("SOCIAL_BANNED_WORDS", "")
    return [w.strip() for w in raw.split(",") if w.strip()]


NO_LINKS = {"x": False, "bluesky": False, "required": False, "app": False}

# Before launch day posts never say Hush is out; from launch day they never say pre-order.
PRE_LAUNCH_WORDS = [
    (r"\b(out|live|downloadable)\s+(now|today)\b", "says Hush is out before 9 Jan"),
    (r"\b(is|it's|hush's)\s+(now\s+)?(out|live)\b", "says Hush is out before 9 Jan"),
    (r"\bnow\s+(live|out|on the app store)\b", "says Hush is out before 9 Jan"),
    (r"\bdownloadable\b|\bdownload (it|hush)?\s*(now|today)\b", "says to download Hush before 9 Jan"),
]
POST_LAUNCH_WORDS = [(r"\bpre-?orders?(ed|ing)?\b", "says pre-order after the 9 Jan launch")]


def launch_wording_problems(text: str, day: date, url: Optional[str] = None) -> list[str]:
    checked = text.replace(url, "") if url else text
    rules = POST_LAUNCH_WORDS if launched(day) else PRE_LAUNCH_WORDS
    return [why for pattern, why in rules if re.search(pattern, checked, re.IGNORECASE)]


def problems(d: Draft, links: Optional[dict] = None, day: Optional[date] = None) -> list[str]:
    links = links or NO_LINKS
    app_url = app_store_url() if links.get("app") else None
    found = []
    for label, text in (("X", d.x_text), ("Bluesky", d.bluesky_text)):
        if not text.strip():
            found.append(f"{label} post is empty")
        for pattern, why in BANNED + [NO_ALERTS]:
            if re.search(pattern, text, re.IGNORECASE):
                found.append(f"{label} post {why}")
        for word in private_words():
            if word.lower() in text.lower():
                found.append(f"{label} post mentions a private name")
        if len(re.findall(r"instagram", text, re.IGNORECASE)) > 1:
            found.append(f"{label} post names Instagram more than once")
        for url in platforms.URL_RE.findall(text):
            if url not in (BETA_LINK, app_url):
                found.append(f"{label} post has an unknown link {url}")
        if day is not None:
            found += [f"{label} post {why}" for why in launch_wording_problems(text, day, app_url)]
    if x_length(d.x_text) > 270:
        found.append("X post is too long")
    if len(d.bluesky_text) > 295:
        found.append("Bluesky post is too long")
    if (platforms.URL_RE.search(d.x_text) or "testflight.apple.com" in d.x_text.lower()
            or "apps.apple.com" in d.x_text.lower()):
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
    if app_url and app_url not in d.bluesky_text:
        found.append(f"Bluesky post must include the App Store link {app_url}")
    if day is not None and day.weekday() == LINK_DAY and d.image != "1-caught-up.png":
        found.append("Wednesday's demo post must attach 1-caught-up.png")
    return found


def opening(text: str, n: int = 3) -> str:
    return " ".join(re.findall(r"[a-z']+", text.lower())[:n])


def repeats_opening(text: str, log: list[dict], days: int = 7) -> bool:
    """True if the Bluesky post starts with the same three words as a recent post."""
    first = opening(text)
    if not first:
        return False
    for e in log[-days:]:
        for k in ("bluesky_text", "countdown_bluesky_text"):
            if e.get(k) and opening(e[k]) == first:
                return True
    return False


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
    changes = "\n".join(recent_changelog()) or "(none fetched; use Recent updates in the brief)"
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
    if links.get("app"):
        verb = "download" if launched(day) else "pre-order"
        link_note += (f"\nApp Store link, on every post today: {app_store_url()} . {app_wording(day)} "
                      f"Bluesky: put this App Store link in the text, with a short invitation to "
                      f"{verb} (keep the whole post under 290 characters). X: never put it in x_text; "
                      f"the code replies to the X post with \"{app_line(day)}\". The X post itself "
                      f"may mention {'that Hush is out' if launched(day) else 'pre-orders'} in words.")
    else:
        link_note += "\nNo App Store link today."
    ask = (
        f"Write the Hush post for {WEEKDAYS[day.weekday()]} {day.isoformat()}. "
        f"Theme: {theme}. {what}\n\n"
        f"Posts already published or planned (don't repeat their idea or wording):\n{recent}\n\n"
        f"What's new in Hush (real changes, from the app's code and App Store notes; follow each "
        f"claim label exactly, in plain user words). On build-in-public days lead with the newest "
        f"change; on other days mention one only if it fits the theme:\n{changes}\n\n"
        f"Screenshots you may attach (or 'none'):\n{images}\n\n"
        f"Links: {link_note}\n"
        "Write one X version and one Bluesky version. Write the Bluesky one natively for "
        "Bluesky, not a copy of the X one.\n\n" + BSKY_CRAFT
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
        if repeats_opening(d.bluesky_text, log):
            issues.append("the Bluesky post opens with the same words as a recent post; open differently")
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
        # A draft saved before the App Store link existed is written again.
        fresh = "app" in saved.get("links", {}) or not app_link_on()
        if saved.get("date") == day.isoformat() and fresh:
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
        reply = x_link_reply(day, links.get("app", False), x_link)
        planned.append({"date": day.isoformat(), "theme": d.theme, "x_text": d.x_text,
                        "bluesky_text": d.bluesky_text, "x_url": "preview", "bluesky_url": "preview",
                        **({"x_link_url": "preview", "x_link_text": reply} if reply else {})})
        out.append(
            f"## {day.isoformat()} ({WEEKDAYS[day.weekday()]}): {d.theme}\n\n"
            f"**X:**\n\n{d.x_text}\n\n"
            + (f"**X reply:** {reply}\n\n" if reply else "")
            + f"**Bluesky:**\n\n{d.bluesky_text}\n\n"
            f"- Image: {d.image}\n"
            f"- Beta link: X {'yes (as a reply)' if x_link else 'no'}, Bluesky {'yes' if bsky_link else 'no'}\n"
            f"- App Store link: {'yes, both' if links.get('app') else 'no (SOCIAL_APP_LINK=off)'}\n")
    path = data_dir / "preview.md"
    path.write_text("\n".join(out))
    return path


# ---------------------------------------------------------------- countdown

# A second, short post each day in the run-up to the App Store launch (9 Jan 2027).
# Separate from the main post: its own draft file and its own log fields
# (countdown_x_url, countdown_bluesky_url, ...) in the same day's log entry.
COUNTDOWN_FIRST = date(2026, 12, 23)
COUNTDOWN_LAST = date(2027, 1, 8)
COUNTDOWN_X_MAX = 199  # "under 200 characters" on X
COUNTDOWN_ANGLES = [
    ("approval story", "How Apple approved Hush on 22 Dec after two rejections, told in one honest beat."),
    ("a feature", "One thing Hush does (from 'What Hush is'), shown as a small concrete moment."),
    ("calm January tip", "One small, practical tip for a calmer January with your phone. No health claims."),
    ("tester moment", "A small moment of the kind a beta tester has with Hush. No quotes, no invented people or numbers."),
    ("maker note", "A line from the solo maker in Ireland getting ready for launch day."),
]
SEASONAL = {
    (12, 24): "Christmas Eve",
    (12, 25): "Christmas Day",
    (12, 26): "St Stephen's Day",
    (12, 31): "New Year's Eve",
    (1, 1): "New Year's Day",
}
NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
                "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
                "seventeen", "eighteen", "nineteen", "twenty"]
# Brand hard rules that matter most before launch (brand.md "What Hush is" and "Hard rules").
PRELAUNCH = [
    (r"\b(out|live|available|downloadable)\s+(now|today)\b", "says Hush is out before 9 Jan"),
    (r"\b(is|it's|hush's)\s+(now\s+)?(out|live|available)\b", "says Hush is out before 9 Jan"),
    (r"\bnow\s+(live|out|available|on the app store)\b", "says Hush is out before 9 Jan"),
    (r"\bdownloadable\b|\bdownload (it|hush) (now|today)\b", "says Hush can be downloaded before 9 Jan"),
    (r"apps\.apple\.com|itunes\.apple\.com", "gives an App Store link before 9 Jan"),
    NO_ALERTS,
]


class CountdownDraft(BaseModel):
    angle: str = Field(description="The angle this countdown post uses")
    x_text: str = Field(description="The X post. Under 200 characters. Never contains a link: if "
                        "include_link is true the code adds the link as a reply.")
    bluesky_text: str = Field(description="The Bluesky post. Under 290 characters including the "
                              "link. Contains the link only when include_link is true.")
    image: Literal["none", "1-caught-up.png", "2-what-hush-hides.png", "4-settings.png"]
    include_link: bool = Field(description="True if this post carries the link it was given. "
                               "Always false when no link was given.")


def in_countdown(day: date) -> bool:
    return COUNTDOWN_FIRST <= day <= COUNTDOWN_LAST


def days_to_launch(day: date) -> int:
    return (LAUNCH_DAY - day).days


def countdown_phrase(day: date) -> str:
    n = days_to_launch(day)
    return "tomorrow" if n == 1 else f"{n} days"


def countdown_angle(day: date) -> tuple[str, str]:
    season = SEASONAL.get((day.month, day.day))
    if season:
        return ("seasonal note", f"It is {season}. A calm, kind {season} note that still counts down. "
                "No guilt about phones, no health claims.")
    return COUNTDOWN_ANGLES[(day - COUNTDOWN_FIRST).days % len(COUNTDOWN_ANGLES)]


def preorder_url() -> Optional[str]:
    """The App Store link every countdown post carries, or None when SOCIAL_APP_LINK=off."""
    return app_store_url() if app_link_on() else None


def countdown_link_reply(url: str, day: Optional[date] = None) -> str:
    return app_line(day or dublin_today(), url)


def says_count(text: str, day: date) -> bool:
    n, low = days_to_launch(day), text.lower()
    if n == 1:
        return "tomorrow" in low
    word = NUMBER_WORDS[n] if n < len(NUMBER_WORDS) else None
    return bool(re.search(rf"\b{n}\b", low) or (word and re.search(rf"\b{word}\b", low)))


def countdown_problems(c: CountdownDraft, day: date, url: Optional[str]) -> list[str]:
    """The same house rules as the main post, plus the pre-launch ones."""
    found = []
    for label, text in (("X", c.x_text), ("Bluesky", c.bluesky_text)):
        if not text.strip():
            found.append(f"{label} post is empty")
        for pattern, why in BANNED + PRELAUNCH:
            # The pre-order link itself is allowed even if it is an App Store address.
            checked = text.replace(url, "") if url else text
            if re.search(pattern, checked, re.IGNORECASE):
                found.append(f"{label} post {why}")
        for word in private_words():
            if word.lower() in text.lower():
                found.append(f"{label} post mentions a private name")
        if len(re.findall(r"instagram", text, re.IGNORECASE)) > 1:
            found.append(f"{label} post names Instagram more than once")
        for u in platforms.URL_RE.findall(text):
            if u != url:
                found.append(f"{label} post has a link that isn't allowed: {u}")
        if not says_count(text, day):
            found.append(f"{label} post must say {countdown_phrase(day)!r} until the App Store launch")
    if x_length(c.x_text) > COUNTDOWN_X_MAX:
        found.append("X post is too long (must be under 200 characters)")
    if len(c.bluesky_text) > 295:
        found.append("Bluesky post is too long")
    if platforms.URL_RE.search(c.x_text):
        found.append("X post has a link (never on X: the code adds it as a reply)")
    if len(re.findall(r"#\w", c.x_text)) > 1:
        found.append("X post has more than one hashtag")
    tags = [t[1:] for t in platforms.TAG_RE.findall(c.bluesky_text)]
    if len(tags) > 2:
        found.append("Bluesky post has more than two hashtags")
    for t in tags:
        if t.lower() not in BSKY_TAGS:
            found.append(f"Bluesky post uses #{t}; pick from " + ", ".join(sorted(BSKY_TAGS)))
    if c.include_link and not url:
        found.append("include_link is true but there is no link to share")
    if url and not c.include_link:
        found.append("include_link must be true: every countdown post carries the App Store link")
    if url and c.include_link and url not in c.bluesky_text:
        found.append("Bluesky post should include the link")
    if url and not c.include_link and url in c.bluesky_text:
        found.append("Bluesky post has the link but include_link is false")
    return found


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z']+", text.lower()))


def countdown_too_similar(c: CountdownDraft, earlier: list[str]) -> bool:
    words = _words(c.bluesky_text) | _words(c.x_text)
    for old in earlier:
        o = _words(old)
        if words and o and len(words & o) / len(words | o) > 0.5:
            return True
    return False


def countdown_context(log: list[dict], main: Optional[Draft]) -> list[str]:
    """Texts the countdown post must not repeat: today's main post and recent posts."""
    out = [main.x_text, main.bluesky_text] if main else []
    for e in log[-10:]:
        out += [e[k] for k in ("bluesky_text", "countdown_bluesky_text", "countdown_x_text") if e.get(k)]
    return out


def draft_countdown(log: list[dict], day: date, main: Optional[Draft], url: Optional[str],
                    feedback: Optional[str] = None, client=None) -> CountdownDraft:
    import anthropic

    client = client or anthropic.Anthropic()
    brief = (HERE / "brand.md").read_text()
    angle, what = countdown_angle(day)
    n = days_to_launch(day)
    when = ("Hush comes to the App Store tomorrow, Saturday 9 January. Say 'tomorrow'." if n == 1
            else f"It is {n} days until Hush is on the App Store (Saturday 9 January). Say '{n} days'.")
    main_note = (f"X: {main.x_text}\nBluesky: {main.bluesky_text}" if main
                 else "(not written yet)")
    recent = "\n".join(f"- [{e.get('date')}] {e.get('bluesky_text', '')}"
                       + (f"\n  countdown: {e['countdown_bluesky_text']}" if e.get("countdown_bluesky_text") else "")
                       for e in log[-10:]) or "(none yet)"
    images = "\n".join(f"- {name}: {a['shows']}" for name, a in ASSETS.items())
    changes = "\n".join(recent_changelog()) or "(nothing new fetched)"
    if url:
        link_note = (f"Every countdown post carries the App Store link (and no other): {url} . "
                     f"{app_wording(day)} Set include_link true and put the link in the Bluesky text "
                     "with a short invitation to pre-order. Never put it in x_text; the code replies "
                     f"to the X post with \"{app_line(day, url)}\".")
    else:
        link_note = "No link of any kind today (include_link false). The beta link stays with the main post."
    ask = (
        f"Write a short countdown post for Hush for {WEEKDAYS[day.weekday()]} {day.isoformat()}. "
        f"This is a second post today, separate from the main post. {when}\n"
        f"Angle: {angle}. {what}\n\n"
        "Rules for this post: X version under 200 characters. Hush is not out on the App Store yet: "
        "never say it is out, live, available or downloadable. Pre-orders are open, so invite "
        "people to pre-order. The only App Store link allowed is the one under Links. "
        "It is fine to point to the free TestFlight beta in words.\n\n"
        f"Today's main post (don't repeat its idea or wording):\n{main_note}\n\n"
        f"Recent posts (don't repeat them either):\n{recent}\n\n"
        f"What's new in Hush (use only on the 'a feature' or 'maker note' angle, and follow each "
        f"claim label exactly):\n{changes}\n\n"
        f"Screenshots you may attach (usually 'none'):\n{images}\n\n"
        f"Links: {link_note}\n"
        "Write one X version and one Bluesky version (Bluesky may be a bit warmer, with at most "
        "one or two hashtags from the brief at the end).\n\n" + BSKY_CRAFT
    )
    if feedback:
        ask += f"\n\nYour last draft broke these rules, fix them: {feedback}"
    resp = client.messages.parse(
        model=MODEL,
        max_tokens=8000,
        system=brief,
        output_config={"effort": "medium"},
        messages=[{"role": "user", "content": ask}],
        output_format=CountdownDraft,
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        raise RuntimeError(f"Claude gave no countdown draft (stop reason {resp.stop_reason})")
    return resp.parsed_output


def make_good_countdown(log, day: date, main: Optional[Draft], url: Optional[str],
                        client=None, tries: int = 3) -> CountdownDraft:
    feedback = None
    earlier = countdown_context(log, main)
    for _ in range(tries):
        c = draft_countdown(log, day, main, url, feedback, client)
        issues = countdown_problems(c, day, url)
        if countdown_too_similar(c, earlier):
            issues.append("too similar to today's main post or a recent post, pick a different angle")
        if not issues:
            c.angle = countdown_angle(day)[0]
            return c
        feedback = "; ".join(issues)
        print(f"Countdown draft rejected: {feedback}")
    raise RuntimeError(f"No countdown draft passed the checks after {tries} tries: {feedback}")


def saved_main_draft(data_dir: Path, day: date) -> Optional[Draft]:
    path = data_dir / "today-draft.json"
    if path.exists():
        saved = json.loads(path.read_text())
        if saved.get("date") == day.isoformat():
            return Draft(**saved["draft"])
    return None


def todays_countdown(data_dir: Path, log: list[dict], day: date, main: Optional[Draft],
                     url: Optional[str]) -> CountdownDraft:
    """The day's countdown draft, written once by whichever platform's run comes first."""
    path = data_dir / "countdown-draft.json"
    if path.exists():
        saved = json.loads(path.read_text())
        if saved.get("date") == day.isoformat():
            return CountdownDraft(**saved["draft"])
    c = make_good_countdown(log, day, main, url)
    path.write_text(json.dumps({"date": day.isoformat(), "draft": c.model_dump()},
                               indent=2, ensure_ascii=False))
    return c


def run_countdown(data_dir: Path, log: list[dict], now: datetime, platform: str, dry_run: bool) -> int:
    if os.environ.get("SOCIAL_COUNTDOWN", "").strip().lower() == "off":
        summary("Countdown paused (SOCIAL_COUNTDOWN=off), nothing to do.")
        return 0
    day = dublin_today(now)
    if not in_countdown(day):
        summary(f"No countdown post on {day.isoformat()} (only {COUNTDOWN_FIRST} to {COUNTDOWN_LAST}).")
        return 0
    today = day.isoformat()
    url = preorder_url()

    if dry_run:
        c = make_good_countdown(log, day, saved_main_draft(data_dir, day), url)
        summary(f"### Countdown draft ({c.angle}, {countdown_phrase(day)})\n\n**X:**\n\n{c.x_text}\n\n"
                f"**Bluesky:**\n\n{c.bluesky_text}\n\nImage: {c.image}\nLink: {c.include_link}\n")
        summary("Dry run: nothing posted.")
        return 0

    wanted = list(PLATFORMS) if platform == "both" else [platform]
    entry = next((dict(e) for e in log if e.get("date") == today), None) or {"date": today}
    todo = [p for p in wanted if not entry.get(f"countdown_{p}_url")]
    if not todo:
        summary(f"Countdown already posted today on {', '.join(wanted)}, nothing to do.")
        return 0

    main = saved_main_draft(data_dir, day)
    if main is None and not (data_dir / "countdown-draft.json").exists():
        # The main post's runs come later in the day; write its draft now (they reuse it)
        # so the countdown can avoid repeating it. Not fatal if it fails.
        try:
            main = todays_draft(data_dir, log, day)[0]
        except Exception as e:
            summary(f"Main draft not available ({e}); writing the countdown without it.")
    c = todays_countdown(data_dir, log, day, main, url)
    summary(f"### Countdown ({c.angle}, {countdown_phrase(day)})\n\n**X:**\n\n{c.x_text}\n\n"
            f"**Bluesky:**\n\n{c.bluesky_text}\n\nImage: {c.image}\n")
    entry.update({"countdown_angle": c.angle, "countdown_x_text": c.x_text,
                  "countdown_bluesky_text": c.bluesky_text, "countdown_image": c.image})

    image = alt = aspect = None
    if c.image != "none":
        image = (HERE / "assets" / c.image).read_bytes()
        alt = ASSETS[c.image]["alt"]
        aspect = (1080, 1350)

    failures = []
    if "bluesky" in todo:
        try:
            u = post_bluesky(c.bluesky_text, image, alt, aspect)
            if u:
                entry["countdown_bluesky_url"] = u
        except Exception as e:
            failures.append(str(e))
    if "x" in todo:
        reply = countdown_link_reply(url, day) if url else None
        try:
            post_x(data_dir, c.x_text, image, reply, entry, prefix="countdown_")
        except Exception as e:
            failures.append(str(e))

    # Reread the day's entry and change only the countdown fields, so the main post's
    # fields are never touched.
    latest = next((dict(e) for e in read_log(data_dir) if e.get("date") == today), None) or {"date": today}
    latest.update({k: v for k, v in entry.items() if k.startswith("countdown_")})
    save_entry(data_dir, latest)
    for f in failures:
        summary(f"FAILED: {f}")
    return 1 if failures else 0


# ---------------------------------------------------------------- main

def summary(line: str) -> None:
    print(line)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(line + "\n")


def post_bluesky(text: str, image, alt, aspect) -> Optional[str]:
    handle, pw = os.environ.get("BSKY_HANDLE"), os.environ.get("BSKY_APP_PASSWORD")
    if not (handle and pw):
        summary("Bluesky skipped: BSKY_HANDLE / BSKY_APP_PASSWORD not set.")
        return None
    url = platforms.bsky_post(handle, pw, text, image, alt or "", aspect)
    summary(f"Bluesky: {url}")
    return url


def x_token(data_dir: Path) -> Optional[str]:
    """A fresh X access token, or None if X isn't connected yet."""
    cid, csecret = os.environ.get("X_CLIENT_ID"), os.environ.get("X_CLIENT_SECRET")
    x_state = state.load(data_dir, csecret) if csecret else {}
    # First run: start from the refresh token made in the X developer console (secret
    # X_REFRESH_TOKEN). It changes on every use, so later runs use the saved one.
    if csecret and not x_state.get("refresh_token") and os.environ.get("X_REFRESH_TOKEN"):
        x_state["refresh_token"] = os.environ["X_REFRESH_TOKEN"].strip()
    if not (cid and csecret and x_state.get("refresh_token")):
        summary("X skipped: not connected yet (add the X_REFRESH_TOKEN secret).")
        return None
    tokens = platforms.x_refresh(cid, csecret, x_state["refresh_token"])
    x_state["refresh_token"] = tokens["refresh_token"]
    state.save(data_dir, csecret, x_state)  # save before posting: old token is now dead
    return tokens["access_token"]


def post_x(data_dir: Path, text: str, image, link_reply: Optional[str], entry: dict,
           prefix: str = "") -> None:
    """Post on X; logs {prefix}x_url, and {prefix}x_link_url when link_reply is given."""
    token = x_token(data_dir)
    if not token:
        return
    entry[f"{prefix}x_url"] = platforms.x_post(token, text, image)
    summary(f"X: {entry[f'{prefix}x_url']}")
    if link_reply:
        # X shows posts with links to fewer people, so the link goes in a reply.
        post_id = entry[f"{prefix}x_url"].rstrip("/").rsplit("/", 1)[-1]
        entry[f"{prefix}x_link_url"] = platforms.x_post(token, link_reply, reply_to=post_id)
        entry[f"{prefix}x_link_text"] = link_reply
        summary(f"X link reply: {entry[f'{prefix}x_link_url']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="Draft and check, but post nothing")
    ap.add_argument("--platform", choices=["x", "bluesky", "both"], default="both")
    ap.add_argument("--preview", type=int, metavar="DAYS",
                    help="Draft the next DAYS days into preview.md and post nothing")
    ap.add_argument("--countdown", action="store_true",
                    help="The second, short countdown post (23 Dec 2026 to 8 Jan 2027)")
    args = ap.parse_args(argv)

    data_dir = Path(os.environ.get("SOCIAL_DATA_DIR", HERE / ".data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    log = read_log(data_dir)
    now = datetime.now(timezone.utc)
    day = now.date()
    today = day.isoformat()

    if args.countdown:
        return run_countdown(data_dir, log, now, args.platform, args.dry_run)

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
            url = post_bluesky(d.bluesky_text, image, alt, aspect)
            if url:
                entry["bluesky_url"] = url
        except Exception as e:  # keep going so X still posts
            failures.append(str(e))
    if "x" in todo:
        # Recheck the weekly count now, in case the draft was made earlier.
        with_link = (links["required"] or d.include_beta_link) and link_rules(log, day)["x"]
        reply = x_link_reply(dublin_today(now), links.get("app", False), with_link)
        try:
            post_x(data_dir, d.x_text, image, reply, entry)
        except Exception as e:
            failures.append(str(e))

    save_entry(data_dir, entry)
    for f in failures:
        summary(f"FAILED: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
