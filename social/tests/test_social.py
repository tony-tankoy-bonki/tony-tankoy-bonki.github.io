import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import autopost  # noqa: E402
import platforms  # noqa: E402
import state  # noqa: E402
import x_connect  # noqa: E402

LINK = autopost.BETA_LINK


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
    issues = autopost.problems(d(x=text, b=text), link_ok_on_x=True)
    assert any(why.lower() in i.lower() for i in issues), issues


def test_private_words_from_secret(monkeypatch):
    monkeypatch.setenv("SOCIAL_BANNED_WORDS", "secretname, other")
    issues = autopost.problems(d(x="hi SecretName"), True)
    assert any("private name" in i for i in issues)


def test_clean_post_passes():
    assert autopost.problems(d(x="Your feed can have an end. Link in bio.",
                               b="Your feed can have an end. " + LINK + " #NoSurf"), False) == []


def test_x_link_rationed():
    issues = autopost.problems(d(x="Try it " + LINK), link_ok_on_x=False)
    assert any("rationed" in i for i in issues)
    log = [{"x_url": "u", "x_text": "a"}, {"x_url": "u", "x_text": "b " + LINK}]
    assert autopost.x_link_allowed(log) is False
    assert autopost.x_link_allowed(log + [{"x_url": "u", "x_text": "c"}] * 3) is True


def test_x_length_counts_links_as_23():
    assert autopost.x_length("a " + LINK) == 25


def test_similarity_and_theme_rotation():
    log = [{"bluesky_text": "Your feed can have an end now", "theme": "one feature"}]
    assert autopost.too_similar(d(b="Your feed can have an end now!"), log)
    assert not autopost.too_similar(d(b="Messages still reach you, quietly."), log)
    assert autopost.next_theme(log) == "relatable moment"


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


def test_http_error_raises():
    with pytest.raises(RuntimeError):
        platforms.x_post("tok", "hi", session=FakeSession([({"e": 1}, 402)]))


# --- whole run
def test_main_posts_once_per_day_and_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("SOCIAL_DATA_DIR", str(tmp_path))
    for k in ("BSKY_HANDLE", "BSKY_APP_PASSWORD", "X_CLIENT_ID", "X_CLIENT_SECRET", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BSKY_HANDLE", "h")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "p")
    monkeypatch.setattr(autopost, "make_good_draft", lambda *a, **k: d(image="1-caught-up.png"))
    posted = []
    monkeypatch.setattr(platforms, "bsky_post", lambda *a, **k: posted.append(a) or "https://bsky.app/x")
    assert autopost.main([]) == 0
    assert len(posted) == 1 and posted[0][3]  # image bytes passed
    assert autopost.main([]) == 0  # second run same day does nothing
    assert len(posted) == 1
    log = autopost.read_log(tmp_path)
    assert log[0]["bluesky_url"] == "https://bsky.app/x" and "x_url" not in log[0]


def test_main_dry_run_posts_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("SOCIAL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(autopost, "make_good_draft", lambda *a, **k: d())
    monkeypatch.setattr(platforms, "bsky_post", lambda *a, **k: pytest.fail("posted"))
    assert autopost.main(["--dry-run"]) == 0
    assert autopost.read_log(tmp_path) == []
    assert json.loads((tmp_path / "last-draft.json").read_text())["x_text"] == "A calm post."


def test_make_good_draft_retries_with_feedback(monkeypatch):
    drafts = [d(x="Reels gone"), d(x="Calm and quiet.")]
    seen = []
    monkeypatch.setattr(autopost, "draft", lambda log, t, l, fb, c: seen.append(fb) or drafts.pop(0))
    out = autopost.make_good_draft([], "one feature", False)
    assert out.x_text == "Calm and quiet." and seen[1] and "Reels" in seen[1]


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


def test_relay_flow(tmp_path):
    url = x_connect.start(tmp_path, "cid", "sec", x_connect.RELAY_REDIRECT_URI)
    q = parse_qs(urlparse(url).query)
    assert q["redirect_uri"] == [x_connect.RELAY_REDIRECT_URI]
    nonce = q["state"][0]
    back = f"{x_connect.RELAY_REDIRECT_URI}?state={nonce}&code=zz"

    class G:
        def get(self, u, **k):
            assert u == x_connect.RELAY + nonce + "/json"
            return type("R", (), {"text": json.dumps({"event": "open"}) + "\n" +
                                  json.dumps({"event": "message", "message": back}) + "\n"})()
    assert x_connect.wait_for_relay(nonce, session=G()) == back
    sess = FakeSession([{"access_token": "a", "refresh_token": "r2"}])
    x_connect.finish(tmp_path, "cid", "sec", back, session=sess)
    assert sess.calls[0][1]["data"]["redirect_uri"] == x_connect.RELAY_REDIRECT_URI
    assert state.load(tmp_path, "sec")["refresh_token"] == "r2"
