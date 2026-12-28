import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import autopost  # noqa: E402
import shorts  # noqa: E402
import youtube  # noqa: E402

NOW = datetime(2026, 12, 21, 16, 0, tzinfo=timezone.utc)  # a Monday
REPO = "owner/repo"


class Resp:
    def __init__(self, data, status=200, headers=None):
        self._d, self.status_code, self.headers = data, status, headers or {}
        self.content = json.dumps(data).encode()
        self.text = self.content.decode()

    def json(self):
        return self._d


class Router:
    """Fake requests session: routes (METHOD, url substring) to data or a callable."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def _go(self, method, url, **kw):
        self.calls.append((method, url, kw))
        for (m, part), out in self.routes.items():
            if m == method and part in url:
                out = out(kw) if callable(out) else out
                return out if isinstance(out, Resp) else Resp(out)
        raise AssertionError(f"unexpected {method} {url}")

    def get(self, url, **kw):
        return self._go("GET", url, **kw)

    def post(self, url, **kw):
        return self._go("POST", url, **kw)

    def put(self, url, **kw):
        return self._go("PUT", url, **kw)

    def patch(self, url, **kw):
        return self._go("PATCH", url, **kw)

    def sent(self, method, part):
        return [(u, kw) for m, u, kw in self.calls if m == method and part in u]


class FakeMaker:
    """Stands in for video_maker (VideoSpec, render, draft_spec)."""

    def __init__(self):
        self.themes, self.rendered = [], []

    def draft_spec(self, log, theme, client, on_app_store=False):
        self.prompt_live = on_app_store
        self.themes.append(theme)
        hook = "Your friends, minus the short videos."
        return SimpleNamespace(hook=hook,
                               spec=lambda on_app_store=False: SimpleNamespace(hook=hook, live=on_app_store),
                               youtube_title="Friends first, no short videos #Shorts",
                               youtube_description="Hush shows friends' posts, newest first.")

    def render(self, spec, out_path, music_seed=None):
        self.card_live = spec.live
        self.rendered.append(out_path)
        Path(out_path).write_bytes(b"fake mp4")
        return Path(out_path)


def routes(stats=None):
    return {
        ("POST", "/comments"): {"id": 1},
        ("POST", "oauth2.googleapis.com/token"): {"access_token": "AT", "expires_in": 3599},
        ("POST", "upload/youtube/v3/videos"): Resp({}, headers={"Location": "https://up.example/session1"}),
        ("PUT", "up.example/session1"): {"id": "vid123"},
        ("GET", "youtube/v3/videos"): {"items": [{"id": k, "statistics": v} for k, v in (stats or {}).items()]},
        ("GET", f"repos/{REPO}/issues"): [],
        ("POST", f"repos/{REPO}/issues"): lambda kw: {"number": 7},
    }


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in {"SOCIAL_DATA_DIR": str(tmp_path / "data"), "YT_CLIENT_ID": "cid",
                 "YT_CLIENT_SECRET": "cs", "YT_REFRESH_TOKEN": "rt", "GITHUB_TOKEN": "gt",
                 "GITHUB_REPOSITORY": REPO, "GITHUB_RUN_ID": "999"}.items():
        monkeypatch.setenv(k, v)
    for k in ("SOCIAL_AUTOPOST", "SOCIAL_SHORTS", "SOCIAL_BANNED_WORDS", "GITHUB_STEP_SUMMARY",
              "SOCIAL_APP_LINK", "HUSH_APP_STORE_URL", "HUSH_PREORDER_URL"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path


def run(env, session, maker, *args):
    return shorts.main(["--out", str(env / "out"), *args], session=session, client=object(),
                       maker=maker, now=NOW)


def test_token_refresh_request():
    s = Router(routes())
    assert youtube.access_token("cid", "cs", "rt", s) == "AT"
    (_, kw), = s.sent("POST", "oauth2")
    assert kw["data"] == {"grant_type": "refresh_token", "refresh_token": "rt",
                          "client_id": "cid", "client_secret": "cs"}


def test_upload_request_shape(tmp_path):
    s = Router(routes())
    f = tmp_path / "v.mp4"
    f.write_bytes(b"12345")
    out = youtube.upload("AT", f, "Title <b>", "Desc", ["a"], session=s)
    assert out == {"id": "vid123", "url": "https://youtube.com/shorts/vid123"}
    (url, kw), = s.sent("POST", "upload/youtube")
    assert kw["params"] == {"uploadType": "resumable", "part": "snippet,status"}
    assert kw["headers"]["X-Upload-Content-Type"] == "video/mp4"
    assert kw["headers"]["X-Upload-Content-Length"] == "5"
    body = kw["json"]
    assert body["snippet"]["categoryId"] == "28"
    assert body["snippet"]["defaultLanguage"] == "en"
    assert body["snippet"]["title"] == "Title b"
    assert body["status"] == {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
                              "containsSyntheticMedia": False}
    (_, put), = s.sent("PUT", "up.example")
    assert put["data"] == b"12345"


def test_video_stats():
    s = Router(routes({"v1": {"viewCount": "12", "likeCount": "3", "commentCount": "1"}}))
    assert youtube.video_stats("AT", ["v1"], s) == {"v1": {"views": 12, "likes": 3, "comments": 1}}


def test_daily_run_uploads_and_logs(env):
    s, maker = Router(routes()), FakeMaker()
    assert run(env, s, maker) == 0
    assert maker.themes == ["build in public"]  # Monday in autopost's weekly mix
    pre = "Pre-order Hush, free on the App Store, coming 9 January: " + autopost.APP_STORE_DEFAULT
    assert (env / "out" / "short.mp4").exists()
    assert not (env / "out" / "caption.txt").exists()
    log = shorts.read_log(env / "data")
    assert log[0]["youtube_url"] == "https://youtube.com/shorts/vid123"
    assert log[0]["hook"] == "Your friends, minus the short videos."
    assert set(log[0]) >= {"date", "hook", "title", "youtube_url"}
    assert not any("tiktok" in k for k in log[0])
    assert not s.sent("POST", f"repos/{REPO}/issues")  # no hand-off issue
    (_, up), = s.sent("POST", "upload/youtube/v3/videos")
    assert pre in up["json"]["snippet"]["description"]
    assert not list((env / "data").glob("*.mp4"))  # video never lands in the data branch


def test_once_a_day(env):
    s, maker = Router(routes()), FakeMaker()
    run(env, s, maker)
    s2 = Router(routes())
    assert run(env, s2, maker) == 0
    assert not s2.sent("POST", "upload/youtube") and len(maker.rendered) == 1
    assert run(env, s2, maker, "--force") == 0
    assert len(s2.sent("POST", "upload/youtube")) == 1


def test_no_tiktok_issue_even_if_one_is_open(env):
    r = routes()
    r[("GET", f"repos/{REPO}/issues")] = [{"number": 3, "title": "TikTok video ready 2026-12-20"}]
    s = Router(r)
    assert run(env, s, FakeMaker()) == 0
    assert not s.sent("POST", f"repos/{REPO}/issues")


def test_dry_run_uploads_nothing(env):
    s, maker = Router(routes()), FakeMaker()
    assert run(env, s, maker, "--dry-run") == 0
    assert (env / "out" / "short.mp4").exists()
    assert not s.sent("POST", "upload/youtube") and not s.sent("PUT", "")
    assert not s.sent("POST", "api.github.com")
    assert shorts.read_log(env / "data") == []


@pytest.mark.parametrize("var", ["SOCIAL_AUTOPOST", "SOCIAL_SHORTS"])
def test_switch_off_uploads_nothing(env, monkeypatch, var):
    monkeypatch.setenv(var, "off")
    s = Router(routes())
    assert run(env, s, FakeMaker()) == 0
    assert not s.sent("POST", "upload/youtube")


def test_private_name_is_rejected(env, monkeypatch):
    monkeypatch.setenv("SOCIAL_BANNED_WORDS", "Friends")
    with pytest.raises(RuntimeError, match="private name"):
        run(env, Router(routes()), FakeMaker())


def test_engagement_fires_once(env):
    data = env / "data"
    data.mkdir()
    shorts.append_log(data, {"date": "2026-12-19", "title": "Old one", "hook": "h",
                             "youtube_id": "v1", "youtube_url": "https://youtube.com/shorts/v1"})
    shorts.append_log(data, {"date": "2026-12-01", "title": "Too old", "youtube_id": "v0"})
    stats = {"v1": {"viewCount": "1500", "likeCount": "2", "commentCount": "0"}}
    s = Router(routes(stats))
    run(env, s, FakeMaker(), "--dry-run")
    (_, get), = s.sent("GET", "youtube/v3/videos")
    assert get["params"]["id"] == "v1"
    issues = [kw["json"] for _, kw in s.sent("POST", f"repos/{REPO}/issues")]
    assert [i["title"] for i in issues] == ["Engagement: Short Old one"]
    assert "@tony-tankoy-bonki" not in issues[0]["body"] and "1,500 views" in issues[0]["body"]
    s2 = Router(routes(stats))
    run(env, s2, FakeMaker(), "--dry-run")
    assert not s2.sent("POST", f"repos/{REPO}/issues")


def test_below_thresholds_no_alert(env):
    data = env / "data"
    data.mkdir()
    shorts.append_log(data, {"date": "2026-12-20", "title": "Quiet", "youtube_id": "v1"})
    s = Router(routes({"v1": {"viewCount": "999", "likeCount": "49", "commentCount": "4"}}))
    run(env, s, FakeMaker(), "--dry-run")
    assert not s.sent("POST", f"repos/{REPO}/issues")


def test_real_video_maker_interface():
    vm = pytest.importorskip("video_maker")
    assert callable(vm.render) and callable(vm.draft_spec) and hasattr(vm, "VideoSpec")


def test_app_line_goes_above_shorts_tag_and_switches_on_launch_day():
    desc = "Friends' posts, newest first.\n\n" + autopost.BETA_LINK + "\n\n#Shorts"
    pre_d = shorts.with_app_line(desc, datetime(2027, 1, 8).date())
    assert pre_d.endswith(autopost.app_line(datetime(2027, 1, 8).date()) + "\n\n#Shorts")
    assert "Pre-order Hush" in pre_d and autopost.APP_STORE_DEFAULT in pre_d
    jan9 = datetime(2027, 1, 9).date()
    post_d = shorts.with_app_line(desc, jan9)
    assert "Hush is out now, free on the App Store: " + autopost.APP_STORE_DEFAULT in post_d
    assert "Pre-order" not in post_d
    assert shorts.with_app_line("No tag here", jan9).endswith(autopost.app_line(jan9))


def test_app_line_off_switch(env, monkeypatch):
    monkeypatch.setenv("SOCIAL_APP_LINK", "off")
    assert shorts.with_app_line("d\n#Shorts", NOW.date()) == "d\n#Shorts"
    s = Router(routes())
    assert run(env, s, FakeMaker()) == 0
    (_, up), = s.sent("POST", "upload/youtube/v3/videos")
    assert "apps.apple.com" not in up["json"]["snippet"]["description"]


@pytest.mark.parametrize("hour,live", [(23, False), (0, True)])
def test_end_card_matches_irish_launch_in_draft_and_render(env, hour, live):
    maker = FakeMaker()
    now = datetime(2027, 1, 9 if live else 8, hour, tzinfo=timezone.utc)
    assert shorts.main(["--dry-run", "--out", str(env / "out")], session=Router(routes()),
                       client=object(), maker=maker, now=now) == 0
    assert maker.card_live == live
    assert maker.prompt_live == live
    description = json.loads((env / "data/last-short-draft.json").read_text())["youtube_description"]
    assert "Hush: Calm Social" in description
    assert ("Pre-order" in description) != live
