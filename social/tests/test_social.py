import json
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
MON, TUE, WED, THU = date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 24)
ALL_LINKS = {"x": True, "bluesky": True, "required": False}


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


def d(x="A calm post.", b="A calm post for Bluesky.", image="none", link=False):
    return autopost.Draft(theme="one feature", x_text=x, bluesky_text=b, image=image, include_beta_link=link)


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
    issues = autopost.problems(d(x=text, b=text), ALL_LINKS)
    assert any(why.lower() in i.lower() for i in issues), issues


def test_private_words_from_secret(monkeypatch):
    monkeypatch.setenv("SOCIAL_BANNED_WORDS", "secretname, other")
    issues = autopost.problems(d(x="hi SecretName"))
    assert any("private name" in i for i in issues)


def test_clean_post_passes():
    assert autopost.problems(d(x="Your feed can have an end.",
                               b="Your feed can have an end. " + LINK + " #NoSurf", link=True),
                             ALL_LINKS) == []
    assert autopost.problems(d(x="Your feed can have an end.", b="Your feed can end. #NoSurf")) == []


def test_x_never_has_a_link():
    issues = autopost.problems(d(x="Try it " + LINK, link=True), ALL_LINKS)
    assert any("never on X" in i for i in issues)


def test_bluesky_link_rules():
    with_link = d(b="Try it " + LINK, link=True)
    assert autopost.problems(with_link, ALL_LINKS) == []
    assert any("isn't allowed" in i for i in autopost.problems(with_link, {**ALL_LINKS, "bluesky": False}))
    assert any("should include" in i for i in autopost.problems(d(link=True), ALL_LINKS))
    assert any("must be true" in i for i in autopost.problems(d(), {**ALL_LINKS, "required": True}))


def test_hashtag_rules():
    assert any("more than one hashtag" in i for i in autopost.problems(d(x="Calm #a #b")))
    assert any("more than two" in i for i in autopost.problems(d(b="Calm #NoSurf #indiedev #iosdev")))
    assert any("#random" in i for i in autopost.problems(d(b="Calm #random")))


def test_link_rules_rolling_week():
    assert autopost.link_rules([], TUE) == {"x": False, "bluesky": False, "required": False}
    assert autopost.link_rules([], WED)["required"] is True
    two = [{"date": "2026-12-18", "x_link_url": "u", "bluesky_url": "u", "bluesky_text": LINK},
           {"date": "2026-12-20", "x_link_url": "u", "bluesky_url": "u", "bluesky_text": LINK}]
    assert autopost.links_in_week(two, MON, "x") == 2
    assert autopost.link_rules(two, MON) == {"x": False, "bluesky": False, "required": False}
    assert autopost.link_rules(two, WED)["x"] is True  # Wednesday keeps its slot
    assert autopost.link_rules(two, date(2026, 12, 25))["x"] is True  # 18th left the window
    old = [{"date": "2026-12-10", "x_link_url": "u"}] * 5
    assert autopost.link_rules(old, THU)["x"] is True


def test_wednesday_needs_caught_up_screen():
    links = autopost.link_rules([], WED)
    issues = autopost.problems(d(b="See it " + LINK, link=True), links, WED)
    assert any("1-caught-up.png" in i for i in issues)
    assert autopost.problems(d(b="See it " + LINK, link=True, image="1-caught-up.png"), links, WED) == []


def test_x_length_counts_links_as_23():
    assert autopost.x_length("a " + LINK) == 25


def test_similarity():
    log = [{"bluesky_text": "Your feed can have an end now", "theme": "one feature"}]
    assert autopost.too_similar(d(b="Your feed can have an end now!"), log)
    assert not autopost.too_similar(d(b="Your feed has an end, quietly."), log)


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
              "X_REFRESH_TOKEN", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(autopost, "datetime", FixedDate)
    return tmp_path


def test_main_posts_once_per_day_and_logs(run_env, monkeypatch):
    tmp_path = run_env
    FixedDate.day = THU
    monkeypatch.setenv("BSKY_HANDLE", "h")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "p")
    monkeypatch.setattr(autopost, "make_good_draft", lambda *a, **k: d(image="1-caught-up.png"))
    posted = []
    monkeypatch.setattr(platforms, "bsky_post", lambda *a, **k: posted.append(a) or "https://bsky.app/x")
    assert autopost.main([]) == 0
    assert len(posted) == 1 and posted[0][3]  # image bytes passed
    assert autopost.main([]) == 0  # second run same day only retries X, which isn't connected
    assert len(posted) == 1
    log = autopost.read_log(tmp_path)
    assert len(log) == 1
    assert log[0]["bluesky_url"] == "https://bsky.app/x" and "x_url" not in log[0]


def test_platforms_post_separately_from_one_draft(run_env, monkeypatch):
    tmp_path = run_env
    FixedDate.day = WED
    monkeypatch.setenv("BSKY_HANDLE", "h")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "p")
    monkeypatch.setenv("X_CLIENT_ID", "cid")
    monkeypatch.setenv("X_CLIENT_SECRET", "sec")
    monkeypatch.setenv("X_REFRESH_TOKEN", "seed")
    drafts = []

    def fake_draft(log, day, links, client=None):
        drafts.append(links)
        return d(b="See it " + LINK, link=True, image="1-caught-up.png")
    monkeypatch.setattr(autopost, "make_good_draft", fake_draft)
    monkeypatch.setattr(platforms, "x_refresh", lambda *a: {"access_token": "a", "refresh_token": "n"})
    x_calls, bsky_calls = [], []
    monkeypatch.setattr(platforms, "x_post", lambda tok, text, img=None, reply_to=None:
                        x_calls.append((text, reply_to)) or f"https://x.com/HushCalmSocial/status/{len(x_calls)}")
    monkeypatch.setattr(platforms, "bsky_post", lambda *a, **k: bsky_calls.append(a) or "https://bsky.app/b")

    assert autopost.main(["--platform", "x"]) == 0
    assert x_calls == [("A calm post.", None), (autopost.X_LINK_REPLY, "1")]
    assert bsky_calls == [] and json.loads((tmp_path / "today-draft.json").read_text())["date"] == WED.isoformat()
    assert autopost.main(["--platform", "x"]) == 0  # already posted on X today
    assert len(x_calls) == 2
    assert autopost.main(["--platform", "bluesky"]) == 0
    assert len(bsky_calls) == 1 and len(drafts) == 1  # reused the morning's draft
    log = autopost.read_log(tmp_path)
    assert len(log) == 1
    e = log[0]
    assert e["x_url"].endswith("/1") and e["x_link_url"].endswith("/2") and e["bluesky_url"]
    assert autopost.links_in_week(log, WED, "x") == 1 and autopost.links_in_week(log, WED, "bluesky") == 1


def test_main_dry_run_posts_nothing(run_env, monkeypatch):
    monkeypatch.setattr(autopost, "make_good_draft", lambda *a, **k: d())
    monkeypatch.setattr(platforms, "bsky_post", lambda *a, **k: pytest.fail("posted"))
    assert autopost.main(["--dry-run"]) == 0
    assert autopost.read_log(run_env) == []
    assert json.loads((run_env / "last-draft.json").read_text())["x_text"] == "A calm post."


class FakeClient:
    """Stands in for anthropic.Anthropic: returns a different good draft each call."""

    def __init__(self):
        self.messages, self.asks, self.n = self, [], 0

    def parse(self, **kw):
        self.asks.append(kw["messages"][0]["content"])
        self.n += 1
        texts = ["Opened the app for one message.", "Feeds should have an ending.",
                 "Apple said no twice.", "Shipped bigger text this week.",
                 "What keeps you scrolling at night?", "Solo, in Ireland, with a kettle.",
                 "My friend asked why it stops.", "Spare draft one.", "Spare draft two."]
        link = "must carry the beta link" in self.asks[-1]
        text = texts[self.n - 1]
        out = autopost.Draft(theme="x", x_text=text, bluesky_text=text + (" " + LINK if link else "") + " #NoSurf",
                             image="1-caught-up.png" if link else "none", include_beta_link=link)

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
    assert md.count("X reply:") == 1  # only Wednesday's
    assert "Link: X yes (as a reply), Bluesky yes" in md
    assert autopost.read_log(run_env) == [] and not (run_env / "today-draft.json").exists()
    assert "Opened the app for one message." in client.asks[-1]  # later days see earlier previews


def test_make_good_draft_retries_with_feedback(monkeypatch):
    drafts = [d(x="Reels gone"), d(x="Calm and quiet.")]
    seen = []
    monkeypatch.setattr(autopost, "draft", lambda log, day, links, fb, c: seen.append(fb) or drafts.pop(0))
    out = autopost.make_good_draft([], THU, autopost.NO_LINKS)
    assert out.x_text == "Calm and quiet." and out.theme == "lesson" and seen[1] and "Reels" in seen[1]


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
    monkeypatch.setattr(autopost, "make_good_draft", lambda *a, **k: d())
    seen = []
    monkeypatch.setattr(platforms, "x_refresh", lambda c, s_, rt: seen.append(rt) or {"access_token": "a", "refresh_token": "next"})
    monkeypatch.setattr(platforms, "x_post", lambda *a, **k: "https://x.com/HushCalmSocial/status/1")
    assert autopost.main(["--platform", "x"]) == 0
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
