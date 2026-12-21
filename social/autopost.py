"""Hush social auto-poster.

Once a day: ask Claude for one post (an X version and a Bluesky version), check it
against the house rules, post it, and log it on the social-data branch.

Run:  python social/autopost.py [--dry-run]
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
from datetime import datetime, timedelta, timezone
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
MODEL = "claude-opus-5-5"
THEMES = [
    "relatable moment", "one feature", "build in public", "calm-tech thought",
    "beta invite", "behind the scenes",
]

BANNED = [
    (r"\breels?\b", "says Reels (Meta trademark)"),
    (r"\u2014", "uses an em dash"),
    (r"@\w", "tags an account"),
    (r"\b(game[- ]changer|unlock|delve|elevate|seamless(ly)?|journey)\b", "AI-sounding word"),
    (r"fast-paced world", "AI-sounding phrase"),
    (r"\b(official|approved by (meta|instagram)|partnered with)\b", "implies a Meta link"),
    (r"\b(block|remove|hide)s? (all )?ads\b", "claims to remove ads"),
    (r"\bgiveaway\b|\bfollow (us|me)\b|\bDM (us|me)\b", "engagement bait"),
]


class Draft(BaseModel):
    theme: str = Field(description="Which theme from the brief this post uses")
    x_text: str = Field(description="The X post. Under 260 characters including any link.")
    bluesky_text: str = Field(description="The Bluesky post. Under 290 characters.")
    image: Literal["none", "1-caught-up.png", "2-what-hush-hides.png",
                   "3-message-alerts.png", "4-settings.png"]
    include_beta_link: bool = Field(description="True if the posts contain the beta link")


# ---------------------------------------------------------------- inputs

def read_log(data_dir: Path) -> list[dict]:
    path = data_dir / "log.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def append_log(data_dir: Path, entry: dict) -> None:
    with open(data_dir / "log.jsonl", "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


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


def x_link_allowed(log: list[dict]) -> bool:
    """A link on X costs $0.20 instead of $0.015, so allow one in every 4 X posts."""
    x_posts = [e for e in log if e.get("x_url")]
    return not any(BETA_LINK in e.get("x_text", "") for e in x_posts[-3:])


def next_theme(log: list[dict]) -> str:
    used = [e.get("theme", "") for e in log[-len(THEMES):]]
    for t in THEMES:
        if t not in used:
            return t
    return THEMES[len(log) % len(THEMES)]


# ---------------------------------------------------------------- checks

def x_length(text: str) -> int:
    """X counts every link as 23 characters."""
    return len(platforms.URL_RE.sub("x" * 23, text))


def private_words() -> list[str]:
    """Names that must never appear (kept in a secret so they aren't published here)."""
    raw = os.environ.get("SOCIAL_BANNED_WORDS", "")
    return [w.strip() for w in raw.split(",") if w.strip()]


def problems(d: Draft, link_ok_on_x: bool) -> list[str]:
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
    if BETA_LINK in d.x_text and not link_ok_on_x:
        found.append("X post has a link but links on X are rationed (say 'link in bio')")
    if len(re.findall(r"#\w", d.x_text)) > 1:
        found.append("X post has more than one hashtag")
    return found


def too_similar(d: Draft, log: list[dict]) -> bool:
    words = set(re.findall(r"[a-z']+", d.bluesky_text.lower()))
    for e in log[-20:]:
        old = set(re.findall(r"[a-z']+", e.get("bluesky_text", "").lower()))
        if words and old and len(words & old) / len(words | old) > 0.6:
            return True
    return False


# ---------------------------------------------------------------- drafting

def draft(log: list[dict], theme: str, link_ok_on_x: bool,
          feedback: Optional[str] = None, client=None) -> Draft:
    import anthropic

    client = client or anthropic.Anthropic()
    brief = (HERE / "brand.md").read_text()
    recent = "\n".join(f"- [{e.get('date')}] {e.get('bluesky_text', '')}" for e in log[-15:]) or "(none yet)"
    changes = "\n".join(f"- {t}" for t in recent_changelog()) or "(none fetched; use Recent updates in the brief)"
    images = "\n".join(f"- {name}: {a['shows']}" for name, a in ASSETS.items())
    ask = (
        f"Write today's Hush post. Theme: {theme}.\n\n"
        f"Posts already published (don't repeat their idea or wording):\n{recent}\n\n"
        f"Hush pull requests merged this week (internal titles; only use for 'build in public', "
        f"in plain user words, and skip anything that names Instagram features):\n{changes}\n\n"
        f"Screenshots you may attach (or 'none'):\n{images}\n\n"
        f"Link on X allowed today: {'yes' if link_ok_on_x else 'no, write link in bio if needed'}.\n"
        "Write one X version and one Bluesky version of the same post. They can differ a little."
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


def make_good_draft(log, theme, link_ok_on_x, client=None, tries: int = 3) -> Draft:
    feedback = None
    for _ in range(tries):
        d = draft(log, theme, link_ok_on_x, feedback, client)
        issues = problems(d, link_ok_on_x)
        if too_similar(d, log):
            issues.append("too similar to an earlier post, pick a different angle")
        if not issues:
            return d
        feedback = "; ".join(issues)
        print(f"Draft rejected: {feedback}")
    raise RuntimeError(f"No draft passed the checks after {tries} tries: {feedback}")


# ---------------------------------------------------------------- main

def summary(line: str) -> None:
    print(line)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(line + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="Draft and check, but post nothing")
    args = ap.parse_args(argv)

    data_dir = Path(os.environ.get("SOCIAL_DATA_DIR", HERE / ".data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    log = read_log(data_dir)
    today = datetime.now(timezone.utc).date().isoformat()
    if not args.dry_run and any(e.get("date") == today and (e.get("x_url") or e.get("bluesky_url")) for e in log):
        summary("Already posted today, nothing to do.")
        return 0

    link_ok = x_link_allowed(log)
    theme = next_theme(log)
    d = make_good_draft(log, theme, link_ok)
    summary(f"### Draft ({d.theme})\n\n**X:**\n\n{d.x_text}\n\n**Bluesky:**\n\n{d.bluesky_text}\n\n"
            f"Image: {d.image}\n")
    if args.dry_run:
        # Kept on the social-data branch so drafts can be reviewed without opening Actions.
        (data_dir / "last-draft.json").write_text(json.dumps(
            {"made": datetime.now(timezone.utc).isoformat(), **d.model_dump()}, indent=2, ensure_ascii=False))
        summary("Dry run: nothing posted.")
        return 0

    image = alt = aspect = None
    if d.image != "none":
        image = (HERE / "assets" / d.image).read_bytes()
        alt = ASSETS[d.image]["alt"]
        aspect = (1080, 1350)

    entry = {"date": today, "theme": d.theme, "x_text": d.x_text,
             "bluesky_text": d.bluesky_text, "image": d.image}
    failures = []

    handle, pw = os.environ.get("BSKY_HANDLE"), os.environ.get("BSKY_APP_PASSWORD")
    if handle and pw:
        try:
            entry["bluesky_url"] = platforms.bsky_post(handle, pw, d.bluesky_text, image, alt or "", aspect)
            summary(f"Bluesky: {entry['bluesky_url']}")
        except Exception as e:  # keep going so X still posts
            failures.append(str(e))
    else:
        summary("Bluesky skipped: BSKY_HANDLE / BSKY_APP_PASSWORD not set.")

    cid, csecret = os.environ.get("X_CLIENT_ID"), os.environ.get("X_CLIENT_SECRET")
    x_state = state.load(data_dir, csecret) if csecret else {}
    # First run: start from the refresh token made in the X developer console (secret
    # X_REFRESH_TOKEN). It changes on every use, so later runs use the saved one.
    if csecret and not x_state.get("refresh_token") and os.environ.get("X_REFRESH_TOKEN"):
        x_state["refresh_token"] = os.environ["X_REFRESH_TOKEN"].strip()
    if cid and csecret and x_state.get("refresh_token"):
        try:
            tokens = platforms.x_refresh(cid, csecret, x_state["refresh_token"])
            x_state["refresh_token"] = tokens["refresh_token"]
            state.save(data_dir, csecret, x_state)  # save before posting: old token is now dead
            entry["x_url"] = platforms.x_post(tokens["access_token"], d.x_text, image)
            summary(f"X: {entry['x_url']}")
        except Exception as e:
            failures.append(str(e))
    else:
        summary("X skipped: not connected yet (add the X_REFRESH_TOKEN secret).")

    append_log(data_dir, entry)
    for f in failures:
        summary(f"FAILED: {f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
