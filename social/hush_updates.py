"""What's new in Hush, for the post drafters.

Every drafting run calls prompt_block(). It reads the private app repo (with the
read-only HUSH_READ_TOKEN) for:
  - recently merged pull requests (title, plus the first plain sentence of the body), and
  - the App Store "What's New" text for the next version, from docs/APP_STORE.md,
keeps a short list of them in hush-updates.json on the social-data branch, and gives the
newest items to the drafter, each labelled with what a post may say about it.

Reliability: if the repo can't be read (no token, network error), the last saved list is
used, so a bad day never empties the feed. Everything taken from the app repo is filtered:
internal work (CI, builds, App Store admin, tests, docs) is skipped, links and code are
stripped, and anything that breaks a house rule (Reels, notifications, ad claims, private
names, Instagram or Meta named) is dropped, never rewritten.

What a post may claim about a version comes from the "## Versions" section of brand.md,
never from the app repo: a version not marked live or pre-order is "coming soon" at most.
"""

from __future__ import annotations

import base64
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import requests

HERE = Path(__file__).parent
STORE = "hush-updates.json"
# A copy kept in this repo and refreshed by hand (or by the daily check), used when there is no
# HUSH_READ_TOKEN or the saved list is older.
SEED = HERE / "hush-updates.json"
KEEP = 12  # items kept in the store
SHOW = 6  # items shown to the drafter
MAX_AGE_DAYS = 30
TIMEOUT = 20
LAUNCH_DAY = date(2027, 1, 9)
VERSION_RE = re.compile(r"\b\d+\.\d+(?:\.\d+)?\b")

# Pull requests about the plumbing, not the app people use.
INTERNAL = re.compile(
    r"\b(ci|tests?|unit tests?|workflows?|github|build( files)?|builds|storage|testflight|"
    r"app store|listing|screenshots?|review notes|reviewer|release|submit|what's new|docs?|"
    r"readme|refactor|dependenc(y|ies)|lint|press kit|privacy page|version|"
    r"crash report|leftover|analytics|script|bump|merge|revert|wip|draft)\b",
    re.IGNORECASE)
# Never in a post, whatever the app repo says (brand.md "Hard rules").
UNSAFE = [
    (r"\breels?\b", "Reels"),
    (r"\bnotif|\balerts?\b|\bbadges?\b|\breminders?\b|messages reach you", "notifications"),
    (r"\bads?\b|\badverts?\b|\bsponsored\b", "ads"),
    (r"\binstagram|\binsta\b|\bmeta\b|\bfacebook\b", "names Instagram or Meta"),
    (r"@\w", "tags an account"),
    (r"\bthreads\b", "names a Meta app"),
    (r"\bclaude\b|\bthread\b|\bbranch\b|\bpicks?\b|\bpicked\b|\bchose\b|\bcanvas\b|"
     r"\bmock-?ups?\b|\boption [a-z0-9]\b|\brequested\b|\bowner\b", "internal wording"),
]
CODEY = re.compile(r"[`{}<>\[\]|\\/=_]|\.(swift|js|py|md|json|ya?ml|plist)\b|\b(?!iPhone|iPad|iOS)[a-z]+[A-Z]\w*|\b[A-Z][a-z]+[A-Z]\w*")


def _private_words() -> list[str]:
    raw = os.environ.get("SOCIAL_BANNED_WORDS", "")
    return [w.strip() for w in raw.split(",") if w.strip()]


def unsafe_reason(text: str, extra: tuple = ()) -> Optional[str]:
    """Why text can't go to the drafter, or None. extra: (pattern, why) pairs, e.g. BANNED."""
    low = text.lower()
    for w in _private_words():
        if w.lower() in low:
            return "private name"
    for pattern, why in list(UNSAFE) + list(extra):
        if re.search(pattern, text, re.IGNORECASE):
            return why
    return None


def first_sentence(body: str) -> str:
    """The first plain sentence of a PR body, or '' if it looks internal or technical."""
    body = re.sub(r"<!--.*?-->", " ", body or "", flags=re.DOTALL)
    for para in re.split(r"\n\s*\n", body):
        para = " ".join(para.split())
        if not para or para.startswith(("_", "#", "-", "*", ">", "|", "```")) or "requested by" in para.lower():
            continue
        para = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", para)  # markdown links -> their text
        para = re.sub(r"https?://\S+", "", para).strip()
        sentence = re.split(r"(?<=[.!?])\s", para, maxsplit=1)[0].strip()
        if (not sentence or sentence.endswith(":") or CODEY.search(sentence)
                or len(sentence) > 200):
            return ""
        return sentence
    return ""


def clean_item(title: str, body: str = "", extra: tuple = ()) -> Optional[str]:
    """User-facing text for one merged PR, or None if it is internal or breaks a rule."""
    title = " ".join((title or "").split()).rstrip(".")
    if not title or INTERNAL.search(title) or CODEY.search(title) or unsafe_reason(title, extra):
        return None
    text = title
    detail = first_sentence(body)
    if detail and not INTERNAL.search(detail) and not unsafe_reason(detail, extra):
        text = f"{title}. {detail}"
    return text[:260]


def _get(url: str, token: str, session, params: Optional[dict] = None) -> requests.Response:
    r = session.get(url, params=params or {}, timeout=TIMEOUT,
                    headers={"Authorization": f"Bearer {token}",
                             "Accept": "application/vnd.github+json"})
    r.raise_for_status()
    return r


def fetch_prs(token: str, repo: str, session=requests, now: Optional[datetime] = None,
              days: int = 14, extra: tuple = ()) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    r = _get(f"https://api.github.com/repos/{repo}/pulls", token, session,
             {"state": "closed", "per_page": 50, "sort": "updated", "direction": "desc"})
    since = now - timedelta(days=days)
    out = []
    for pr in r.json():
        merged = pr.get("merged_at")
        if not merged or (pr.get("head") or {}).get("ref", "").startswith("social"):
            continue
        when = datetime.fromisoformat(merged.replace("Z", "+00:00"))
        if when < since:
            continue
        text = clean_item(pr.get("title", ""), pr.get("body") or "", extra)
        if text:
            out.append({"id": f"pr-{pr['number']}", "date": when.date().isoformat(),
                        "kind": "change", "text": text})
    return out


def parse_whats_new(md: str, extra: tuple = ()) -> Optional[dict]:
    """{'version', 'text'} from docs/APP_STORE.md's English What's New block, or None."""
    m = re.search(r"<!--\s*listing en whatsnew\s*-->\s*```[a-z]*\n(.*?)```", md, re.DOTALL)
    if not m:
        return None
    head = md[:m.start()].rsplit("## ", 1)[-1]
    v = re.search(r"\bfor (\d+\.\d+(?:\.\d+)?)", head)
    lines = [" ".join(p.split()) for p in m.group(1).split("\n\n") if p.strip()]
    kept = [p for p in lines if not unsafe_reason(p, extra) and not CODEY.search(p)]
    if not v or not kept:
        return None
    return {"version": v.group(1), "text": " ".join(kept)[:400]}


def fetch_whats_new(token: str, repo: str, session=requests, extra: tuple = ()) -> Optional[dict]:
    r = _get(f"https://api.github.com/repos/{repo}/contents/docs/APP_STORE.md", token, session)
    md = base64.b64decode(r.json().get("content", "")).decode("utf-8", "replace")
    return parse_whats_new(md, extra)


# ---------------------------------------------------------------- store

def load(data_dir: Path) -> dict:
    """The newer of the saved list (social-data branch) and the copy in this repo."""
    best = {"items": [], "whats_new": None, "updated": None}
    for path in (Path(data_dir) / STORE, SEED):
        try:
            store = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if (store.get("updated") or "") > (best.get("updated") or "") or not best["items"]:
            best = store
    return best


def merge(store: dict, items: list[dict], now: datetime) -> list[dict]:
    """Newest first, one per id (fresh text wins), at most KEEP, none older than MAX_AGE_DAYS."""
    by_id = {i["id"]: i for i in store.get("items", [])}
    by_id.update({i["id"]: i for i in items})
    cutoff = (now - timedelta(days=MAX_AGE_DAYS)).date().isoformat()
    keep = [i for i in by_id.values() if i.get("date", "") >= cutoff]
    keep.sort(key=lambda i: (i["date"], i["id"]), reverse=True)
    return keep[:KEEP]


def refresh(data_dir: Path, session=requests, now: Optional[datetime] = None,
            extra: tuple = ()) -> dict:
    """Read the app repo, update and save the store. Keeps the old store on any failure."""
    now = now or datetime.now(timezone.utc)
    store = load(data_dir)
    token = os.environ.get("HUSH_READ_TOKEN", "").strip()
    repo = os.environ.get("HUSH_REPO", "tony-tankoy-bonki/Hush")
    if not token:
        store["note"] = "no HUSH_READ_TOKEN; using the saved list"
        return store
    try:
        items = fetch_prs(token, repo, session, now, extra=extra)
        store["items"] = merge(store, items, now)
        store["updated"] = now.isoformat()
        store.pop("note", None)
    except (requests.RequestException, ValueError, KeyError) as e:
        store["note"] = f"app repo not read ({type(e).__name__}); using the saved list"
    try:
        wn = fetch_whats_new(token, repo, session, extra)
        if wn:
            store["whats_new"] = wn
    except (requests.RequestException, ValueError, KeyError):
        pass
    try:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        (Path(data_dir) / STORE).write_text(json.dumps(store, indent=2, ensure_ascii=False))
    except OSError:
        pass
    return store


# ---------------------------------------------------------------- versions and prompt

def version_statuses(brand_text: str) -> dict[str, str]:
    """{'1.1.0': 'approved, the pre-order version ...'} from brand.md's '## Versions' list."""
    m = re.search(r"^## Versions[^\n]*\n(.*?)(?=^## |\Z)", brand_text, re.DOTALL | re.MULTILINE)
    out = {}
    for line in (m.group(1) if m else "").splitlines():
        v = re.match(r"\s*-\s*(\d+\.\d+(?:\.\d+)?)\s*:\s*(.+)", line)
        if v:
            out[v.group(1)] = v.group(2).strip()
    return out


def claim_for(version: str, statuses: dict[str, str], day: date) -> str:
    """What a post may say about a version on `day`."""
    s = statuses.get(version, "").lower()
    if not s or re.search(r"\bnot (yet )?(live|out|released)|\breview|\bcoming soon|\bunreleased|"
                          r"\bpending|\brejected", s):
        return "NOT live (in Apple review or unreleased): say 'coming soon' or 'next update' at most"
    if re.search(r"\blive\b|\bout now\b|\breleased\b", s) or ("pre-order" in s and day >= LAUNCH_DAY):
        return "out now: may be described as in Hush today"
    if "pre-order" in s:
        return "the version people get on 9 January (pre-order now); never 'out now' before then"
    return "NOT live (in Apple review or unreleased): say 'coming soon' or 'next update' at most"


_cache: dict[str, dict] = {}


def prompt_block(day: date, data_dir: Optional[Path] = None, brand_text: Optional[str] = None,
                 session=requests, extra: tuple = ()) -> str:
    """The 'what's new in Hush' text for a drafting prompt (reads the repo once per run)."""
    data_dir = Path(data_dir or os.environ.get("SOCIAL_DATA_DIR", HERE / ".data"))
    key = str(data_dir)
    if key not in _cache:
        _cache[key] = refresh(data_dir, session, extra=extra)
    store = _cache[key]
    brand_text = brand_text if brand_text is not None else (HERE / "brand.md").read_text()
    statuses = version_statuses(brand_text)
    lines = []
    if statuses:
        lines.append("Versions (what a post may claim about each):")
        lines += [f"- {v}: {claim_for(v, statuses, day)}." for v in statuses]
    wn = store.get("whats_new")
    if wn and not unsafe_reason(wn["text"], extra):
        lines.append(f"Next version {wn['version']}, {claim_for(wn['version'], statuses, day)}. "
                     f"Its App Store notes: {wn['text']}")
    items = [i for i in store.get("items", []) if not unsafe_reason(i["text"], extra)][:SHOW]
    if items:
        lines.append("Changes recently merged into the app's code, newest first. None of them is "
                     "in a version people have unless the list above says that version is out: "
                     "call them 'coming soon' or 'what I'm working on', never available now.")
        lines += [f"- [{i['date']}] {i['text']}" for i in items]
    if not lines:
        return "(none fetched; use Recent updates in the brief)"
    return "\n".join(lines)


def reset_cache() -> None:
    _cache.clear()
