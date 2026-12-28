import base64
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parents[1]))
import autopost  # noqa: E402
import hush_updates as hu  # noqa: E402

NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
BRAND = """# brief

## Versions (what a post may claim)
- 1.1.0: approved by Apple, the pre-order version people get on Saturday 9 January
- 1.1.1: in Apple review, not live

## Weekly content mix
"""
APP_STORE_MD = """# listing

## What's New (next version)
Written for 1.1.1, for people coming from 1.1.0.

<!-- listing en whatsnew -->
```text
Swipe right to go back: lists close as the page follows your finger.

Refreshing a page is softer, with no more flashes.
```

## App Privacy answers
"""
EXTRA = tuple(autopost.BANNED) + (autopost.NO_ALERTS,)


@pytest.fixture(autouse=True)
def no_repo_copy(request, tmp_path, monkeypatch):
    """Tests start from an empty list, not the copy kept in this repo."""
    if "repo_copy" not in request.node.name:
        monkeypatch.setattr(hu, "SEED", tmp_path / "no-seed.json")


def pr(n, title, body="", merged="2026-12-25T12:00:00Z", ref="claude/x"):
    return {"number": n, "title": title, "body": body, "merged_at": merged, "head": {"ref": ref}}


class Resp:
    def __init__(self, data, status=200):
        self._d, self.status_code = data, status

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 300:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class Session:
    def __init__(self, prs=None, md=APP_STORE_MD, fail=False):
        self.prs, self.md, self.fail, self.calls = prs or [], md, fail, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, headers))
        if self.fail:
            raise requests.ConnectionError("down")
        if url.endswith("/pulls"):
            return Resp(self.prs)
        if url.endswith("APP_STORE.md"):
            return Resp({"content": base64.b64encode(self.md.encode()).decode()})
        return Resp({}, 404)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("HUSH_READ_TOKEN", "tok")
    monkeypatch.setenv("SOCIAL_BANNED_WORDS", "secretname,Other Person")
    hu.reset_cache()
    yield
    hu.reset_cache()


# --- filtering
@pytest.mark.parametrize("title", [
    "CI: unit tests no longer get stuck on the test video",
    "Keep build files for days, not 90, to save GitHub storage",
    "App Store: new screenshots, and set up and submit a version from GitHub",
    "What's New for 1.1.1, in every language",
    "Release an approved version into the pre-order",
    "Instagram's boxes always have a way out",
    "No more Reels in the feed",
    "Message notifications are back",
    "Daily reminders at 9pm",
    "Hush now blocks ads",
    "secretname's tweak to the header",
    "Threads link on profiles",
    "Fix FeedViewController layout",
    "Update docs/RULES.md",
])
def test_internal_or_unsafe_titles_are_dropped(title):
    assert hu.clean_item(title, "", EXTRA) is None


def test_user_facing_title_kept_with_a_plain_first_sentence():
    body = ("<!-- attribution -->\n_Requested by **Other Person** · [project thread](https://x)_\n\n"
            "Reaching the top corner on a big iPhone is annoying. More detail here.\n\n---\n_Generated_")
    out = hu.clean_item("Swipe right to go back, with the page following your finger", body, EXTRA)
    assert out == ("Swipe right to go back, with the page following your finger. "
                   "Reaching the top corner on a big iPhone is annoying.")
    assert "Other Person" not in out and "http" not in out


@pytest.mark.parametrize("body", [
    "Changes `HomeView.swift` to centre it.",
    "Two changes to the top of your own profile:",
    '"Quiet months", the owner\'s pick for the archive page.',
    "Other Person asked for this.",
    "See the Threads link.",
])
def test_technical_or_internal_bodies_fall_back_to_the_title(body):
    assert hu.clean_item("Your profile: name centred", body, EXTRA) == "Your profile: name centred"


def test_whats_new_parsed_from_app_store_listing():
    assert hu.parse_whats_new(APP_STORE_MD, EXTRA) == {
        "version": "1.1.1",
        "text": "Swipe right to go back: lists close as the page follows your finger. "
                "Refreshing a page is softer, with no more flashes."}
    unsafe = APP_STORE_MD.replace("Refreshing a page", "Reminders now arrive and refreshing a page")
    assert "Reminders" not in hu.parse_whats_new(unsafe, EXTRA)["text"]
    assert hu.parse_whats_new("no block here") is None


# --- fetching and the saved list
def test_fetch_skips_old_unmerged_and_social_prs():
    s = Session([pr(1, "Lists: tap the whole row"),
                 pr(2, "Old change", merged="2026-11-01T00:00:00Z"),
                 pr(3, "Never merged", merged=None),
                 pr(4, "Calmer header", ref="social/bot")])
    items = hu.fetch_prs("tok", "o/r", s, NOW)
    assert [i["id"] for i in items] == ["pr-1"]
    assert s.calls[0][1]["Authorization"] == "Bearer tok"


def test_refresh_saves_and_keeps_old_list_when_the_repo_cannot_be_read(tmp_path):
    store = hu.refresh(tmp_path, Session([pr(7, "Lists: tap the whole row")]), NOW, EXTRA)
    assert store["items"][0]["id"] == "pr-7" and store["whats_new"]["version"] == "1.1.1"
    saved = json.loads((tmp_path / hu.STORE).read_text())
    assert saved["items"][0]["text"] == "Lists: tap the whole row"
    again = hu.refresh(tmp_path, Session(fail=True), NOW, EXTRA)
    assert again["items"][0]["id"] == "pr-7" and "saved list" in again["note"]


def test_no_token_uses_saved_list(tmp_path, monkeypatch):
    hu.refresh(tmp_path, Session([pr(7, "Lists: tap the whole row")]), NOW, EXTRA)
    monkeypatch.delenv("HUSH_READ_TOKEN")
    s = Session(fail=True)
    store = hu.refresh(tmp_path, s, NOW, EXTRA)
    assert store["items"][0]["id"] == "pr-7" and not s.calls


def test_merge_keeps_newest_and_limits_size():
    old = {"items": [{"id": f"pr-{i}", "date": "2026-12-20", "text": "x"} for i in range(20)]}
    new = [{"id": "pr-99", "date": "2026-12-26", "text": "new"}]
    out = hu.merge(old, new, NOW)
    assert len(out) == hu.KEEP and out[0]["id"] == "pr-99"
    stale = {"items": [{"id": "pr-1", "date": "2026-10-01", "text": "x"}]}
    assert hu.merge(stale, [], NOW) == []


# --- what a post may claim
def test_versions_and_claims_before_and_after_launch():
    st = hu.version_statuses(BRAND)
    assert set(st) == {"1.1.0", "1.1.1"}
    assert "9 January" in hu.claim_for("1.1.0", st, date(2026, 12, 27))
    assert "never 'out now'" in hu.claim_for("1.1.0", st, date(2026, 12, 27))
    assert hu.claim_for("1.1.0", st, date(2027, 1, 9)).startswith("out now")
    for day in (date(2026, 12, 27), date(2027, 1, 9)):
        assert "coming soon" in hu.claim_for("1.1.1", st, day)
        assert "NOT live" in hu.claim_for("1.1.1", st, day)
    assert "NOT live" in hu.claim_for("9.9", st, date(2027, 2, 1))


def test_real_brand_md_lists_current_versions():
    st = hu.version_statuses((hu.HERE / "brand.md").read_text())
    for v in ("1.1.0", "1.1.1"):
        assert "9 January" in hu.claim_for(v, st, date(2026, 12, 28))
        assert hu.claim_for(v, st, date(2027, 1, 9)).startswith("out now")
    assert "coming soon" in hu.claim_for("1.1.2", st, date(2026, 12, 28))


def test_prompt_block_labels_everything(tmp_path):
    s = Session([pr(5, "Lists: tap the whole row"), pr(6, "Instagram tweak")])
    text = hu.prompt_block(date(2026, 12, 27), tmp_path, BRAND, s, EXTRA)
    assert "Next version 1.1.1, NOT live" in text and "Swipe right" in text
    assert "- [2026-12-25] Lists: tap the whole row" in text
    assert "Instagram" not in text and "never available now" in text
    # read once per run
    hu.prompt_block(date(2026, 12, 27), tmp_path, BRAND, s, EXTRA)
    assert len([c for c in s.calls if c[0].endswith("/pulls")]) == 1


def test_prompt_block_empty_without_anything(tmp_path, monkeypatch):
    monkeypatch.delenv("HUSH_READ_TOKEN")
    assert hu.prompt_block(date(2026, 12, 27), tmp_path, "# no versions", Session()).startswith("(none")


# --- the drafter gets it
class Capture:
    def __init__(self, result):
        self.asks, self.result = [], result
        self.messages = self

    def parse(self, **kw):
        self.asks.append(kw["messages"][0]["content"])
        return type("R", (), {"stop_reason": "end_turn", "parsed_output": self.result})()


def test_drafter_and_countdown_get_whats_new_and_bluesky_checklist(tmp_path, monkeypatch):
    monkeypatch.setenv("SOCIAL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(hu, "refresh", lambda d, s=None, now=None, extra=(): {
        "items": [{"id": "pr-1", "date": "2026-12-25", "text": "Lists: tap the whole row"}],
        "whats_new": {"version": "1.1.1", "text": "Swipe right to go back."}})
    d = autopost.Draft(theme="t", bluesky_text="b", image="none", include_beta_link=False)
    c = Capture(d)
    autopost.draft([], date(2026, 12, 28), autopost.NO_LINKS, client=c)
    assert "Lists: tap the whole row" in c.asks[0] and "Next version 1.1.1, the version people get on 9 January" in c.asks[0]
    assert autopost.BSKY_CRAFT in c.asks[0]
    cd = autopost.CountdownDraft(angle="a", bluesky_text="b", image="none", include_link=False)
    c2 = Capture(cd)
    autopost.draft_countdown([], date(2026, 12, 28), None, None, client=c2)
    assert "Swipe right to go back." in c2.asks[0] and autopost.BSKY_CRAFT in c2.asks[0]


def test_changelog_failure_never_stops_a_post(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bad")
    monkeypatch.setattr(hu, "prompt_block", boom)
    assert autopost.recent_changelog() == []


# --- Bluesky rules
def test_main_post_never_mentions_notifications_or_ad_removal():
    for b in ("Hush keeps your message alerts.", "Notifications stay quiet.", "Ad-free and calm.",
              "No ads, just friends."):
        d = autopost.Draft(theme="t", bluesky_text=b, image="none", include_beta_link=False)
        assert autopost.problems(d), b


def test_repeated_opening_is_caught():
    log = [{"bluesky_text": "Happy Christmas from Ireland. Real question."}]
    assert autopost.repeats_opening("Happy Christmas from a quiet kitchen", log)
    assert not autopost.repeats_opening("Swipe right to go back is coming", log)
    assert not autopost.repeats_opening("", log)


# --- the copy kept in this repo, for when the private app repo can't be read
def test_repo_copy_is_used_until_a_newer_list_is_saved(tmp_path, monkeypatch):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"items": [{"id": "a", "date": "2026-12-26", "text": "Seed"}],
                                "whats_new": None, "updated": "2026-12-26T10:00:00+00:00"}))
    monkeypatch.setattr(hu, "SEED", seed)
    data = tmp_path / "data"
    data.mkdir()
    assert hu.load(data)["items"][0]["text"] == "Seed"
    for when, text in (("2026-12-25", "Seed"), ("2026-12-27", "Saved")):
        (data / hu.STORE).write_text(json.dumps(
            {"items": [{"id": "b", "date": when, "text": "Saved"}], "updated": f"{when}T10:00:00+00:00"}))
        assert hu.load(data)["items"][0]["text"] == text


def test_repo_copy_follows_the_house_rules():
    store = json.loads(hu.SEED.read_text())
    assert store["items"] and store["updated"]
    for text in [i["text"] for i in store["items"]] + [store["whats_new"]["text"]]:
        assert hu.unsafe_reason(text, tuple(autopost.BANNED + autopost.POST_RULES)) is None, text


def test_weekend_and_maker_posts_need_a_screenshot():
    d = autopost.Draft(theme="story", bluesky_text="One true thing.", image="none", include_beta_link=False)
    why = "needs a screenshot"
    assert any(why in p for p in autopost.problems(d, day=date(2026, 12, 27)))
    assert not any(why in p for p in autopost.problems(d, day=date(2026, 12, 29)))
