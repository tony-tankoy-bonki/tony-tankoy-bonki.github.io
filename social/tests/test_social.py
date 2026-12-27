import json
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import autopost  # noqa: E402
import platforms  # noqa: E402
import state  # noqa: E402
import x_connect  # noqa: E402

LINK = autopost.BETA_LINK
APP = autopost.APP_STORE_DEFAULT
MON, TUE, WED, THU = date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 24)
ALL_LINKS = {"bluesky": True, "required": False}


class FakeResp:
    def __init__(self, data, status=200):
        self._d, self.status_code = data, status
        self.content = json.dumps(data).encode()
        self.text = self.content.decode()

    def json(self):
        return self._d


class FakeSession:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def post(self, url, **kw):
        self.calls.append((url, kw))
        return FakeResp(*self.replies.pop(0)) if isinstance(self.replies[0], tuple) else FakeResp(self.replies.pop(0))


def d(b="A calm post for Bluesky.", image="none", link=False):
    return autopost.Draft(theme="one feature", bluesky_text=b, image=image, include_beta_link=link)


# --- facets
def test_facets_use_utf8_byte_offsets():
    text = "Calm é 🌙 " + LINK + " #NoSurf"
    f = platforms.bsky_facets(text)
    raw = text.encode()
    link = next(x for x in f if x["features"][0]["$type"].endswith("#link"))
    tag = next(x for x in f if x["features"][0]["$type"].endswith("#tag"))
    assert raw[link["index"]["byteStart"]:link["index"]["byteEnd"]].decode() == LINK
    assert raw[tag["index"]["byteStart"]:tag["index"]["byteEnd"]].decode() == "#NoSurf"
    assert tag["features"][0]["tag"] == "NoSurf"


def test_link_trailing_full_stop_not_in_link():
    f = platforms.bsky_facets("Beta: " + LINK + ".")
    assert f[0]["features"][0]["uri"] == LINK


# --- rule checks
@pytest.mark.parametrize("text,why", [
    ("Hide your Reels today", "Reels"),
    ("Calm \u2014 really", "em dash"),
    ("Thanks @someone", "tags"),
    ("A real game-changer", "AI-sounding"),
    ("Hush removes ads", "ads"),
    ("Instagram but calm. Instagram!", "more than once"),
    ("See https://example.com", "unknown link"),
])
def test_rule_breakers_are_caught(text, why):
    issues = autopost.problems(d(b=text), ALL_LINKS)
    assert any(why.lower() in i.lower() for i in issues), issues


def test_private_words_from_secret(monkeypatch):
    monkeypatch.setenv("SOCIAL_BANNED_WORDS", "secretname, other")
    issues = autopost.problems(d(b="hi SecretName"))
    assert any("private name" in i for i in issues)


def test_clean_post_passes():
    assert autopost.problems(d(b="Friends first, short videos gone. " + LINK + " #NoSurf", link=True),
                             ALL_LINKS) == []
    assert autopost.problems(d(b="Friends first, no Explore. #NoSurf")) == []


def test_drafts_carry_no_x_post():
    # Hush dropped X: Claude is never asked for an X version, and an old saved draft
    # that still has one loads without it.
    assert autopost.PLATFORMS == ("bluesky",)
    assert "x_text" not in autopost.Draft.model_json_schema()["properties"]
    old = autopost.Draft(**{**d().model_dump(), "x_text": "Old X post."})
    assert not hasattr(old, "x_text") and old.bluesky_text == "A calm post for Bluesky."


def test_bluesky_link_rules():
    with_link = d(b="Try it " + LINK, link=True)
    assert autopost.problems(with_link, ALL_LINKS) == []
    assert any("isn't allowed" in i for i in autopost.problems(with_link, {**ALL_LINKS, "bluesky": False}))
    assert any("should include" in i for i in autopost.problems(d(link=True), ALL_LINKS))
    assert any("must be true" in i for i in autopost.problems(d(), {**ALL_LINKS, "required": True}))


def test_hashtag_rules():
    assert any("more than two" in i for i in autopost.problems(d(b="Calm #NoSurf #indiedev #iosdev")))
    assert any("#random" in i for i in autopost.problems(d(b="Calm #random")))


@pytest.fixture(autouse=True)
def no_link_env(monkeypatch):
    for k in ("SOCIAL_APP_LINK", "HUSH_APP_STORE_URL", "HUSH_PREORDER_URL"):
        monkeypatch.delenv(k, raising=False)


def test_link_rules_rolling_week():
    assert autopost.link_rules([], TUE) == {"bluesky": False, "required": False, "app": True}
    assert autopost.link_rules([], WED)["required"] is True
    two = [{"date": "2026-12-18", "x_link_url": "u", "bluesky_url": "u", "bluesky_text": LINK},
           {"date": "2026-12-20", "x_link_url": "u", "bluesky_url": "u", "bluesky_text": LINK}]
    assert autopost.links_in_week(two, MON, "bluesky") == 2
    assert autopost.link_rules(two, MON) == {"bluesky": False, "required": False, "app": True}
    assert autopost.link_rules(two, WED)["bluesky"] is True  # Wednesday keeps its slot
    assert autopost.link_rules(two, date(2026, 12, 25))["bluesky"] is True  # 18th left the window
    old = [{"date": "2026-12-10", "bluesky_url": "u", "bluesky_text": LINK}] * 5
    assert autopost.link_rules(old, THU)["bluesky"] is True
    # Daily App Store replies and links don't use up the beta link's weekly cap.
    app_only = [{"date": f"2026-12-{n}", "x_link_url": "u", "x_link_text": autopost.app_line(MON),
                 "bluesky_url": "u", "bluesky_text": "Pre-order " + APP} for n in (18, 19, 20)]
    assert autopost.links_in_week(app_only, MON, "bluesky") == 0
    assert autopost.link_rules(app_only, MON)["bluesky"] is True


def test_app_store_url_env_and_off_switch(monkeypatch):
    assert autopost.app_store_url() == APP == "https://apps.apple.com/app/id6849283144"
    monkeypatch.setenv("HUSH_PREORDER_URL", "https://example.com/pre")
    assert autopost.app_store_url() == "https://example.com/pre"
    monkeypatch.setenv("HUSH_APP_STORE_URL", "https://example.com/app")
    assert autopost.app_store_url() == "https://example.com/app"  # wins over HUSH_PREORDER_URL
    monkeypatch.setenv("HUSH_APP_STORE_URL", "  ")
    assert autopost.app_store_url() == "https://example.com/pre"
    monkeypatch.setenv("SOCIAL_APP_LINK", "off")
    assert autopost.link_rules([], THU)["app"] is False and autopost.preorder_url() is None
    assert autopost.x_link_reply(THU, False, False) is None


def test_app_link_required_on_every_bluesky_post():
    on = {"bluesky": False, "required": False, "app": True}
    assert any("App Store link" in i for i in autopost.problems(d(), on, THU))
    assert autopost.problems(d(b="Pre-order it, free, coming 9 January: " + APP), on, THU) == []
    # Tuesday has no beta link but still carries the App Store link.
    assert autopost.problems(d(b="Feeds should end. Pre-order: " + APP), on, TUE) == []
    # Not allowed at all when the switch is off.
    assert any("unknown link" in i for i in autopost.problems(d(b="Pre-order " + APP), autopost.NO_LINKS, THU))


def test_launch_day_wording_switch():
    on = {"bluesky": False, "required": False, "app": True}
    jan8, jan9 = date(2027, 1, 8), date(2027, 1, 9)
    assert not autopost.launched(jan8) and autopost.launched(jan9)
    assert autopost.app_line(jan8) == ("Pre-order Hush, free on the App Store, coming 9 January: " + APP)
    assert autopost.app_line(jan9) == "Hush is out now, free on the App Store: " + APP
    assert "pre-order" in autopost.app_wording(jan8).lower() and "download" in autopost.app_wording(jan9)
    out_now = d(image="feed.png", b="Hush is out now, free: " + APP)
    pre = d(image="feed.png", b="Pre-order it, coming 9 January: " + APP)
    download = d(image="feed.png", b="Free. Download it now. " + APP)
    assert any("out before 9 Jan" in i for i in autopost.problems(out_now, on, jan8))
    assert any("download" in i for i in autopost.problems(download, on, jan8))
    assert autopost.problems(pre, on, jan8) == []
    assert autopost.problems(out_now, on, jan9) == [] and autopost.problems(download, on, jan9) == []
    assert any("pre-order after" in i for i in autopost.problems(pre, on, jan9))


def test_x_link_reply_combines_app_and_beta_lines():
    assert autopost.x_link_reply(THU, True, False) == autopost.app_line(THU)
    both = autopost.x_link_reply(WED, True, True)
    assert both.startswith(autopost.app_line(WED)) and both.endswith(autopost.X_LINK_REPLY)
    assert autopost.x_link_reply(WED, False, True) == autopost.X_LINK_REPLY


def test_draft_prompt_asks_for_preorder_link_then_download(monkeypatch):
    monkeypatch.setattr(autopost, "recent_changelog", lambda: [])
    asks = []

    class C:
        messages = None

        def parse(self, **kw):
            asks.append(kw["messages"][0]["content"])
            return type("R", (), {"stop_reason": "end_turn", "parsed_output": d()})()
    c = C()
    c.messages = c
    on = {"bluesky": False, "required": False, "app": True}
    autopost.draft([], THU, on, client=c)
    autopost.draft([], date(2027, 1, 9), on, client=c)
    autopost.draft([], THU, autopost.NO_LINKS, client=c)
    assert APP in asks[0] and "pre-order" in asks[0] and "coming 9 January" in asks[0]
    assert APP in asks[1] and "out now" in asks[1] and "download" in asks[1]
    assert APP not in asks[2] and "No App Store link" in asks[2]
    assert not any("x_text" in a or "X version" in a for a in asks)


def test_wednesday_demo_needs_no_caught_up_screen():
    # The caught-up screen was removed from Hush (19 Dec): Wednesday may use
    # feed.png or 2-what-hush-hides.png, and the old screenshot is never offered.
    links = autopost.link_rules([], WED)
    b = f"See it {LINK} Pre-order: {APP}"
    assert any("needs a screenshot" in i for i in autopost.problems(d(b=b, link=True), links, WED))
    assert autopost.problems(d(b=b, link=True, image="2-what-hush-hides.png"), links, WED) == []
    assert autopost.problems(d(b=b, link=True, image="feed.png"), links, WED) == []
    assert "1-caught-up.png" not in autopost.ASSETS
    with pytest.raises(Exception):
        d(image="1-caught-up.png")
    assert "caught up" not in autopost.WEEKLY_MIX[2][1].lower()


def test_every_post_picture_is_there_and_fits_bluesky():
    names = set(autopost.PostImage.__args__) - {"none"}
    assert names == set(autopost.ASSETS)
    for name, a in autopost.ASSETS.items():
        assert (autopost.HERE / "assets" / name).stat().st_size < 1_000_000, name
        assert a["shows"] and a["alt"]


@pytest.mark.parametrize("text", [
    "Then you're all caught up.", "Your feed has an end.", "Friends' posts, then it stops.",
    "Give your feed an end.", "Two minutes and you're caught up.", "Then you're done.",
    "A feed that ends.", "The feed runs out of posts."])
def test_feed_end_claims_are_caught(text):
    assert any("feed ends" in i for i in autopost.problems(d(b=text)))


def test_saved_draft_with_retired_image_is_written_again(tmp_path, monkeypatch):
    saved = {"date": WED.isoformat(), "links": {"app": True, "bluesky": True, "required": True},
             "draft": {"theme": "demo", "bluesky_text": "old", "image": "1-caught-up.png",
                       "include_beta_link": True}}
    (tmp_path / "today-draft.json").write_text(json.dumps(saved))
    assert autopost.saved_main_draft(tmp_path, WED) is None
    monkeypatch.setattr(autopost, "make_good_draft", lambda *a, **k: d(b="new"))
    assert autopost.todays_draft(tmp_path, [], WED)[0].bluesky_text == "new"


def test_x_length_counts_links_as_23():
    assert autopost.x_length("a " + LINK) == 25


def test_similarity():
    log = [{"bluesky_text": "Friends first, short videos gone now", "theme": "one feature"}]
    assert autopost.too_similar(d(b="Friends first, short videos gone now!"), log)
    assert not autopost.too_similar(d(b="Hush hides Explore, quietly."), log)


def test_theme_by_weekday_and_in_brief():
    assert autopost.theme_for(MON)[0] == "build in public"
    assert autopost.theme_for(TUE)[0] == "opinion"
    assert autopost.theme_for(WED)[0] == "demo"
    assert autopost.theme_for(date(2026, 12, 27))[0] == "story"  # Sunday
    brief = (autopost.HERE / "brand.md").read_text().lower()
    for day, (theme, _) in zip(autopost.WEEKDAYS, autopost.WEEKLY_MIX):
        assert f"{day.lower()}, {theme}" in brief


# --- state
def test_state_round_trip_and_wrong_key(tmp_path):
    state.save(tmp_path, "s1", {"refresh_token": "r"})
    assert state.load(tmp_path, "s1") == {"refresh_token": "r"}
    assert state.load(tmp_path, "other") == {}
    assert b"refresh_token" not in (tmp_path / state.FILE).read_bytes()


# --- X connect
def test_x_connect_start_then_finish(tmp_path):
    url = x_connect.start(tmp_path, "cid", "sec")
    q = parse_qs(urlparse(url).query)
    assert q["code_challenge_method"] == ["S256"] and "offline.access" in q["scope"][0]
    back = f"http://127.0.0.1:8080/callback?state={q['state'][0]}&code=abc"
    sess = FakeSession([{"access_token": "a", "refresh_token": "r1"}])
    x_connect.finish(tmp_path, "cid", "sec", back, session=sess)
    assert state.load(tmp_path, "sec") == {"refresh_token": "r1"}
    sent = sess.calls[0][1]["data"]
    assert sent["code"] == "abc" and sent["code_verifier"]


def test_x_connect_rejects_wrong_state(tmp_path):
    x_connect.start(tmp_path, "cid", "sec")
    with pytest.raises(SystemExit):
        x_connect.finish(tmp_path, "cid", "sec", "http://127.0.0.1:8080/callback?state=bad&code=x")


# --- posting
def test_bsky_post_with_image():
    sess = FakeSession([{"accessJwt": "j", "did": "did:plc:1"}, {"blob": {"ref": "b"}},
                        {"uri": "at://did:plc:1/app.bsky.feed.post/3abc"}])
    url = platforms.bsky_post("hush.bsky.social", "pw", "Hi #NoSurf", b"png", "alt", (1080, 1350), session=sess)
    assert url.endswith("/post/3abc")
    rec = sess.calls[2][1]["json"]["record"]
    assert rec["embed"]["images"][0]["alt"] == "alt" and rec["facets"]


def test_x_post_with_image():
    sess = FakeSession([{"data": {"id": "m1"}}, {"data": {"id": "t1"}}])
    url = platforms.x_post("tok", "hi", b"png", session=sess)
    assert url.endswith("/t1")
    assert sess.calls[1][1]["json"]["media"]["media_ids"] == ["m1"]


def test_x_post_reply():
    sess = FakeSession([{"data": {"id": "t2"}}])
    platforms.x_post("tok", "link", session=sess, reply_to="t1")
    assert sess.calls[0][1]["json"]["reply"] == {"in_reply_to_tweet_id": "t1"}


def test_http_error_raises():
    with pytest.raises(RuntimeError):
        platforms.x_post("tok", "hi", session=FakeSession([({"e": 1}, 402)]))


# --- whole run
class FixedDate(autopost.datetime):
    day = WED

    @classmethod
    def now(cls, tz=None):
        return cls(cls.day.year, cls.day.month, cls.day.day, 14, tzinfo=tz)


@pytest.fixture
def run_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SOCIAL_DATA_DIR", str(tmp_path))
    for k in ("BSKY_HANDLE", "BSKY_APP_PASSWORD", "X_CLIENT_ID", "X_CLIENT_SECRET",
              "X_REFRESH_TOKEN", "GITHUB_STEP_SUMMARY", "SOCIAL_APP_LINK", "HUSH_APP_STORE_URL",
              "HUSH_PREORDER_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(autopost, "datetime", FixedDate)
    return tmp_path


def test_main_posts_once_per_day_and_logs(run_env, monkeypatch):
    tmp_path = run_env
    FixedDate.day = THU
    monkeypatch.setenv("BSKY_HANDLE", "h")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "p")
    monkeypatch.setattr(autopost, "make_good_draft", lambda *a, **k: d(image="2-what-hush-hides.png"))
    posted = []
    monkeypatch.setattr(platforms, "bsky_post", lambda *a, **k: posted.append(a) or "https://bsky.app/x")
    assert autopost.main([]) == 0
    assert len(posted) == 1 and posted[0][3]  # image bytes passed
    assert autopost.main([]) == 0  # the backup run finds today's post already up
    assert len(posted) == 1
    log = autopost.read_log(tmp_path)
    assert len(log) == 1
    assert log[0]["bluesky_url"] == "https://bsky.app/x" and "x_url" not in log[0]


def test_backup_run_reuses_the_draft_and_never_touches_x(run_env, monkeypatch):
    tmp_path = run_env
    FixedDate.day = WED
    monkeypatch.setenv("BSKY_HANDLE", "h")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "p")
    drafts = []

    def fake_draft(log, day, links, client=None):
        drafts.append(links)
        return d(b=f"See it {LINK} Pre-order: {APP}", link=True, image="2-what-hush-hides.png")
    monkeypatch.setattr(autopost, "make_good_draft", fake_draft)
    monkeypatch.setattr(platforms, "x_refresh", lambda *a, **k: pytest.fail("X token refreshed"))
    monkeypatch.setattr(platforms, "x_post", lambda *a, **k: pytest.fail("posted on X"))
    bsky_calls = []
    monkeypatch.setattr(platforms, "bsky_post", lambda *a, **k: bsky_calls.append(a) or "https://bsky.app/b")

    assert autopost.main(["--platform", "bluesky"]) == 0
    assert drafts[0]["app"] is True and "x" not in drafts[0]
    assert json.loads((tmp_path / "today-draft.json").read_text())["date"] == WED.isoformat()
    assert autopost.main(["--platform", "bluesky"]) == 0  # backup: already posted today
    assert autopost.main([]) == 0  # "both" means every platform, which is just Bluesky
    assert len(bsky_calls) == 1 and len(drafts) == 1
    log = autopost.read_log(tmp_path)
    assert len(log) == 1
    e = log[0]
    assert e["bluesky_url"] and not any(k.startswith("x_") for k in e)
    assert autopost.links_in_week(log, WED, "bluesky") == 1


def test_off_switch_drops_the_app_store_link(run_env, monkeypatch):
    FixedDate.day = THU
    monkeypatch.setenv("SOCIAL_APP_LINK", "off")
    monkeypatch.setenv("BSKY_HANDLE", "h")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "p")
    seen = []
    monkeypatch.setattr(autopost, "make_good_draft", lambda log, day, links, client=None: seen.append(links) or d())
    posted = []
    monkeypatch.setattr(platforms, "bsky_post", lambda h, p, text, *a, **k: posted.append(text) or "https://bsky.app/b")
    assert autopost.main([]) == 0
    assert posted == ["A calm post for Bluesky."] and seen[0]["app"] is False


def test_missing_x_secrets_are_a_quiet_skip(run_env, monkeypatch):
    # The X secrets are gone: the Bluesky post still goes out and the run passes.
    FixedDate.day = THU
    monkeypatch.setenv("BSKY_HANDLE", "h")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "p")
    monkeypatch.setattr(autopost, "make_good_draft", lambda *a, **k: d(b="Pre-order " + APP))
    monkeypatch.setattr(platforms, "x_refresh", lambda *a, **k: pytest.fail("X token refreshed"))
    monkeypatch.setattr(platforms, "bsky_post", lambda *a, **k: "https://bsky.app/b")
    assert autopost.main([]) == 0
    assert autopost.read_log(run_env)[0]["bluesky_url"] == "https://bsky.app/b"
    assert autopost.x_token(run_env) is None


def test_old_saved_draft_without_app_link_is_redrafted(run_env, monkeypatch):
    FixedDate.day = THU
    (run_env / "today-draft.json").write_text(json.dumps(
        {"date": THU.isoformat(), "links": {"x": True, "bluesky": True, "required": False},
         "draft": d().model_dump()}))
    monkeypatch.setattr(autopost, "make_good_draft", lambda *a, **k: d(b="Pre-order " + APP))
    out, links = autopost.todays_draft(run_env, [], THU)
    assert APP in out.bluesky_text and links["app"] is True


def test_main_dry_run_posts_nothing(run_env, monkeypatch):
    monkeypatch.setattr(autopost, "make_good_draft", lambda *a, **k: d())
    monkeypatch.setattr(platforms, "bsky_post", lambda *a, **k: pytest.fail("posted"))
    assert autopost.main(["--dry-run"]) == 0
    assert autopost.read_log(run_env) == []
    saved = json.loads((run_env / "last-draft.json").read_text())
    assert saved["bluesky_text"] == "A calm post for Bluesky." and "x_text" not in saved


class FakeClient:
    """Stands in for anthropic.Anthropic: returns a different good draft each call."""

    def __init__(self):
        self.messages, self.asks, self.n = self, [], 0

    def parse(self, **kw):
        self.asks.append(kw["messages"][0]["content"])
        self.n += 1
        texts = ["Opened the app for one message.", "Friends first, then the kettle.",
                 "Apple said no twice.", "Shipped bigger text this week.",
                 "What keeps you scrolling at night?", "Solo, in Ireland, with a kettle.",
                 "My friend asked where Explore went.", "Spare draft one.", "Spare draft two."]
        link = "must carry the beta link" in self.asks[-1]
        app = "App Store link, on every post" in self.asks[-1]
        text = texts[self.n - 1]
        out = autopost.Draft(theme="x", bluesky_text=text + (" " + LINK if link else "")
                             + (" Pre-order: " + APP if app else "") + " #NoSurf",
                             image="2-what-hush-hides.png", include_beta_link=link)

        class R:
            stop_reason, parsed_output = "end_turn", out
        return R()


def test_preview_writes_week(run_env, monkeypatch):
    FixedDate.day = date(2026, 12, 20)  # Sunday, so the preview runs Monday to Sunday
    monkeypatch.setattr(autopost, "recent_changelog", lambda: [])
    import anthropic
    client = FakeClient()
    monkeypatch.setattr(anthropic, "Anthropic", lambda: client)
    monkeypatch.setattr(platforms, "bsky_post", lambda *a, **k: pytest.fail("posted"))
    monkeypatch.setattr(platforms, "x_post", lambda *a, **k: pytest.fail("posted"))
    assert autopost.main(["--preview", "7"]) == 0
    md = (run_env / "preview.md").read_text()
    assert md.count("## 2026-12-") == 7
    assert "(Monday): build in public" in md and "(Sunday): story" in md
    assert "X:" not in md and "X reply" not in md
    assert md.count("Beta link: yes") == 1  # the beta link only on Wednesday
    assert md.count("App Store link: yes") == 7 and md.count(APP) == 7
    assert autopost.read_log(run_env) == [] and not (run_env / "today-draft.json").exists()
    assert "Opened the app for one message." in client.asks[-1]  # later days see earlier previews


def test_make_good_draft_retries_with_feedback(monkeypatch):
    drafts = [d(b="Reels gone"), d(b="Calm and quiet.")]
    seen = []
    monkeypatch.setattr(autopost, "draft", lambda log, day, links, fb, c: seen.append(fb) or drafts.pop(0))
    out = autopost.make_good_draft([], THU, autopost.NO_LINKS)
    assert out.bluesky_text == "Calm and quiet." and out.theme == "lesson" and seen[1] and "Reels" in seen[1]


def test_assets_exist_and_match_schema():
    names = set(autopost.Draft.model_json_schema()["properties"]["image"]["enum"]) - {"none"}
    assert names == set(autopost.ASSETS)
    for n in names:
        assert (autopost.HERE / "assets" / n).stat().st_size < 950_000  # Bluesky limit ~1 MB


def test_wait_for_code_reads_pushed_file(monkeypatch):
    class R:
        def __init__(self, rc, out=""):
            self.returncode, self.stdout = rc, out
    calls = iter([R(0), R(1), R(0), R(0, "http://127.0.0.1:8080/callback?state=s&code=c\n")])
    monkeypatch.setattr(x_connect.subprocess, "run", lambda *a, **k: next(calls))
    monkeypatch.setattr(x_connect.time, "sleep", lambda s: None)
    assert x_connect.wait_for_code("b").endswith("code=c")


def test_seed_refresh_token_from_secret(run_env, monkeypatch):
    FixedDate.day = THU
    monkeypatch.setenv("X_CLIENT_ID", "cid")
    monkeypatch.setenv("X_CLIENT_SECRET", "sec")
    monkeypatch.setenv("X_REFRESH_TOKEN", "seed ")
    seen = []
    monkeypatch.setattr(platforms, "x_refresh", lambda c, s_, rt: seen.append(rt) or {"access_token": "a", "refresh_token": "next"})
    assert autopost.x_token(run_env) == "a"  # the unused X helper still works if X comes back
    assert seen == ["seed"] and state.load(run_env, "sec")["refresh_token"] == "next"


def test_x_post_falls_back_to_text_when_image_upload_is_forbidden():
    import platforms

    class R:
        def __init__(self, code, data):
            self.status_code, self._d = code, data
            self.text, self.content = str(data), b"x"

        def json(self):
            return self._d

    class S:
        def __init__(self):
            self.bodies = []

        def post(self, url, **kw):
            if url.endswith("/media/upload"):
                return R(403, {"detail": "Forbidden"})
            self.bodies.append(kw.get("json"))
            return R(201, {"data": {"id": "42"}})

    s = S()
    url = platforms.x_post("tok", "hello", b"png", session=s)
    assert url.endswith("/42") and s.bodies == [{"text": "hello"}]


def test_no_workflow_can_reach_x():
    # Hush dropped X (Dec 2026): no X secrets, no X cron slots, no X dispatch choice.
    wf_dir = autopost.HERE.parent / ".github" / "workflows"
    assert not (wf_dir / "social-x-connect.yml").exists()
    for wf in sorted(wf_dir.glob("social-*.yml")):
        text = wf.read_text()
        for bad in ("X_CLIENT_ID", "X_CLIENT_SECRET", "X_REFRESH_TOKEN", "PLATFORM=x", "x_connect",
                    "SOCIAL_OUTREACH_X"):
            assert bad not in text, (wf.name, bad)
        assert not re.search(r"options: \[[^\]]*\bx\b", text), wf.name
    post = (wf_dir / "social-post.yml").read_text()
    crons = re.findall(r'cron: "([^"]+)"', post)
    assert crons == ["7 14 * * *", "37 15 * * *"]  # Bluesky daily ~14:07 UTC and its backup
    for cron in crons:
        assert post.count(f'"{cron}"') == 2, cron  # listed once and mapped to Bluesky once
    assert "options: [bluesky]" in post and "default: bluesky" in post
    assert 'PLATFORM="${CHOSEN:-bluesky}"' in post
