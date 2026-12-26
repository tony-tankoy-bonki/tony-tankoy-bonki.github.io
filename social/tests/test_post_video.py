import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import autopost  # noqa: E402
import platforms  # noqa: E402
import post_video  # noqa: E402
import state  # noqa: E402

APP = autopost.APP_STORE_DEFAULT
X_TEXT = "What if the feed just ended? Hush stops the scroll. Pre-orders are open, free, coming 9 January."
B_TEXT = f"What if the feed just ended? Pre-order Hush, free on the App Store, coming 9 January: {APP}"
REPLY = f"Pre-order Hush, free on the App Store, coming 9 January: {APP}"
DID_DOC = {"service": [{"id": "#atproto_pds", "type": "AtprotoPersonalDataServer",
                        "serviceEndpoint": "https://shimeji.us-east.host.bsky.network"}]}


class Resp:
    def __init__(self, data=None, status=200):
        self._d, self.status_code = data, status
        self.content = json.dumps(data).encode() if data is not None else b""
        self.text = self.content.decode()

    def json(self):
        return self._d


class Router:
    """Answers each call with the next reply queued for the first matching (method, part)."""

    def __init__(self, routes):
        self.routes = {k: list(v) if isinstance(v, list) else [v] for k, v in routes.items()}
        self.calls = []

    def _go(self, method, url, kw):
        self.calls.append((method, url, kw))
        for (m, part), replies in self.routes.items():
            if m == method and part in url:
                r = replies.pop(0) if len(replies) > 1 else replies[0]
                return r if isinstance(r, Resp) else Resp(r)
        raise AssertionError(f"unexpected {method} {url}")

    def post(self, url, **kw):
        return self._go("POST", url, kw)

    def get(self, url, **kw):
        return self._go("GET", url, kw)

    def urls(self, method=None):
        return [u for m, u, _ in self.calls if method in (None, m)]


def x_routes(extra=None):
    routes = {
        ("POST", "media/upload/initialize"): {"data": {"id": "77", "media_key": "7_77",
                                                       "expires_after_secs": 86400}},
        ("POST", "/append"): Resp(None, 204),
        ("POST", "/finalize"): {"data": {"id": "77", "processing_info":
                                         {"state": "pending", "check_after_secs": 3}}},
        ("GET", "media/upload"): [
            {"data": {"id": "77", "processing_info": {"state": "in_progress", "check_after_secs": 5,
                                                      "progress_percent": 40}}},
            {"data": {"id": "77", "processing_info": {"state": "succeeded", "progress_percent": 100}}},
        ],
        ("POST", "media/metadata"): {"data": {"id": "77"}},
        ("POST", "/tweets"): [{"data": {"id": "100"}}, {"data": {"id": "101"}}],
    }
    routes.update(extra or {})
    return routes


def bsky_routes(extra=None):
    routes = {
        ("POST", "createSession"): {"did": "did:plc:me", "accessJwt": "jwt", "didDoc": DID_DOC},
        ("GET", "getServiceAuth"): {"token": "svc"},
        ("POST", "app.bsky.video.uploadVideo"): {"did": "did:plc:me", "jobId": "j1",
                                                 "state": "JOB_STATE_CREATED"},
        ("GET", "getJobStatus"): [
            {"jobStatus": {"jobId": "j1", "state": "JOB_STATE_ENCODING", "progress": 50}},
            {"jobStatus": {"jobId": "j1", "state": "JOB_STATE_COMPLETED",
                           "blob": {"$type": "blob", "ref": {"$link": "bafy"},
                                    "mimeType": "video/mp4", "size": 9}}},
        ],
        ("POST", "createRecord"): {"uri": "at://did:plc:me/app.bsky.feed.post/3kvid"},
    }
    routes.update(extra or {})
    return routes


@pytest.fixture
def video(tmp_path):
    p = tmp_path / "v.mp4"
    p.write_bytes(b"0123456789")
    return p


@pytest.fixture
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("SOCIAL_DATA_DIR", str(data))
    monkeypatch.setenv("BSKY_HANDLE", "hush.bsky.social")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "pw")
    monkeypatch.setenv("X_CLIENT_ID", "cid")
    monkeypatch.setenv("X_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("X_REFRESH_TOKEN", "r0")
    monkeypatch.delenv("SOCIAL_BANNED_WORDS", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(platforms, "x_refresh",
                        lambda cid, cs, rt, session=None: {"access_token": "tok", "refresh_token": "r1"})
    return data


def args(video, *more):
    return ["--video", str(video), "--x-text", X_TEXT, "--bluesky-text", B_TEXT, *more]


# --- X chunked upload
def test_x_upload_chunks_and_polls_status():
    sess, slept = Router(x_routes()), []
    data = b"a" * (post_video.X_CHUNK * 2 + 5)
    media_id = post_video.x_upload_video("tok", data, "alt", session=sess, sleep=slept.append)
    assert media_id == "77"
    init = next(kw for m, u, kw in sess.calls if u.endswith("/initialize"))
    assert init["json"] == {"media_type": "video/mp4", "total_bytes": len(data),
                            "media_category": "tweet_video"}
    appends = [kw for m, u, kw in sess.calls if u.endswith("/77/append")]
    assert [a["data"]["segment_index"] for a in appends] == ["0", "1", "2"]
    assert sum(len(a["files"]["media"][1]) for a in appends) == len(data)
    status = [kw for m, u, kw in sess.calls if m == "GET"]
    assert len(status) == 2 and status[0]["params"] == {"command": "STATUS", "media_id": "77"}
    assert slept == [3, 5]
    meta = next(kw for m, u, kw in sess.calls if u.endswith("/media/metadata"))
    assert meta["json"] == {"id": "77", "metadata": {"alt_text": {"text": "alt"}}}


def test_x_upload_ready_without_processing_info():
    sess = Router(x_routes({("POST", "/finalize"): {"data": {"id": "77"}}}))
    assert post_video.x_upload_video("tok", b"abc", session=sess, sleep=lambda s: None) == "77"
    assert not sess.urls("GET")


def test_x_upload_failed_processing_raises():
    sess = Router(x_routes({("GET", "media/upload"): {"data": {"processing_info": {"state": "failed"}}}}))
    with pytest.raises(RuntimeError, match="could not process"):
        post_video.x_upload_video("tok", b"abc", session=sess, sleep=lambda s: None)


def test_x_upload_gives_up_after_max_wait():
    stuck = {"data": {"processing_info": {"state": "in_progress", "check_after_secs": 10}}}
    sess = Router(x_routes({("GET", "media/upload"): stuck}))
    with pytest.raises(RuntimeError, match="still processing"):
        post_video.x_upload_video("tok", b"abc", session=sess, sleep=lambda s: None, max_wait=30)


# --- Bluesky video service
def test_bsky_video_service_flow():
    sess, slept = Router(bsky_routes()), []
    url = post_video.bsky_video_post("hush.bsky.social", "pw", B_TEXT, b"vid", "v.mp4",
                                     session=sess, sleep=slept.append)
    assert url == "https://bsky.app/profile/hush.bsky.social/post/3kvid"
    auth = next(kw for m, u, kw in sess.calls if "getServiceAuth" in u)
    assert auth["params"]["aud"] == "did:web:shimeji.us-east.host.bsky.network"
    assert auth["params"]["lxm"] == "com.atproto.repo.uploadBlob"
    up_url, up = next((u, kw) for m, u, kw in sess.calls if "uploadVideo" in u)
    assert up_url.startswith("https://video.bsky.app/xrpc/")
    assert up["params"] == {"did": "did:plc:me", "name": "v.mp4"}
    assert up["headers"]["Authorization"] == "Bearer svc"
    assert up["headers"]["Content-Type"] == "video/mp4" and up["data"] == b"vid"
    assert len(slept) == 2
    record = next(kw for m, u, kw in sess.calls if "createRecord" in u)["json"]["record"]
    embed = record["embed"]
    assert embed["$type"] == "app.bsky.embed.video"
    assert embed["video"]["ref"] == {"$link": "bafy"}
    assert embed["aspectRatio"] == {"width": 1080, "height": 1350}
    assert embed["alt"] == post_video.ALT
    assert record["facets"][0]["features"][0]["uri"] == APP
    assert not any("uploadBlob" in u for u in sess.urls())


def test_bsky_video_already_uploaded_409_reuses_job():
    sess = Router(bsky_routes({("POST", "app.bsky.video.uploadVideo"):
                                 Resp({"error": "already_exists", "jobId": "j1"}, 409)}))
    post_video.bsky_video_post("hush.bsky.social", "pw", B_TEXT, b"vid", "v.mp4",
                               session=sess, sleep=lambda s: None)
    assert any("createRecord" in u for u in sess.urls())


def test_bsky_falls_back_to_upload_blob():
    blob = {"$type": "blob", "ref": {"$link": "bafyfallback"}, "mimeType": "video/mp4", "size": 3}
    sess = Router(bsky_routes({("POST", "app.bsky.video.uploadVideo"): Resp({"error": "x"}, 500),
                                 ("POST", "uploadBlob"): {"blob": blob}}))
    post_video.bsky_video_post("hush.bsky.social", "pw", B_TEXT, b"vid", "v.mp4",
                               session=sess, sleep=lambda s: None)
    up = next(kw for m, u, kw in sess.calls if "uploadBlob" in u)
    assert up["headers"]["Content-Type"] == "video/mp4"
    record = next(kw for m, u, kw in sess.calls if "createRecord" in u)["json"]["record"]
    assert record["embed"]["video"] == blob and record["embed"]["$type"] == "app.bsky.embed.video"


def test_bsky_job_failed_falls_back():
    sess = Router(bsky_routes({
        ("GET", "getJobStatus"): {"jobStatus": {"jobId": "j1", "state": "JOB_STATE_FAILED", "error": "bad"}},
        ("POST", "uploadBlob"): {"blob": {"ref": {"$link": "b"}}}}))
    post_video.bsky_video_post("hush.bsky.social", "pw", B_TEXT, b"vid", "v.mp4",
                               session=sess, sleep=lambda s: None)
    assert any("uploadBlob" in u for u in sess.urls())


# --- the whole run
def test_main_posts_to_bluesky_only_and_never_touches_x(env, video, monkeypatch):
    # Hush dropped X: even with X text and old X secrets around, only Bluesky is posted.
    monkeypatch.setattr(platforms, "x_refresh", lambda *a, **k: pytest.fail("X token refreshed"))
    sess = Router({**x_routes(), **bsky_routes()})
    assert post_video.main(args(video, "--x-reply", REPLY), session=sess, sleep=lambda s: None) == 0
    assert not any("api.x.com" in u for u in sess.urls())
    entry = autopost.read_log(env)[-1]
    assert entry["video_bluesky_url"].endswith("/post/3kvid") and "video_x_url" not in entry
    assert entry["date"] == autopost.dublin_today().isoformat()
    assert not (env / state.FILE).exists()
    assert post_video.PLATFORMS == ("bluesky",)
    with pytest.raises(SystemExit):
        post_video.main(args(video, "--platform", "x"), session=sess)


def test_main_keeps_other_fields_of_todays_entry(env, video):
    today = autopost.dublin_today().isoformat()
    autopost.save_entry(env, {"date": today, "x_url": "https://x.com/a/status/1", "theme": "demo"})
    sess = Router(bsky_routes())
    assert post_video.main(args(video, "--platform", "bluesky"), session=sess, sleep=lambda s: None) == 0
    entry = autopost.read_log(env)[-1]
    assert entry["x_url"] == "https://x.com/a/status/1" and entry["theme"] == "demo"
    assert entry["video_bluesky_url"]
    assert "video_x_url" not in entry


def test_main_does_not_double_post(env, video, monkeypatch):
    today = autopost.dublin_today().isoformat()
    autopost.save_entry(env, {"date": today, "video_x_url": "https://x.com/a/status/9"})
    monkeypatch.setattr(autopost, "x_token", lambda d: pytest.fail("X token used"))
    sess = Router(bsky_routes())
    assert post_video.main(args(video), session=sess, sleep=lambda s: None) == 0
    assert not any("api.x.com" in u for u in sess.urls())
    entry = autopost.read_log(env)[-1]
    assert entry["video_x_url"] == "https://x.com/a/status/9" and entry["video_bluesky_url"]
    # A second run posts nothing at all.
    sess2 = Router({})
    assert post_video.main(args(video), session=sess2, sleep=lambda s: None) == 0
    assert sess2.calls == []


def test_dry_run_posts_nothing_and_keeps_the_token(env, video, monkeypatch):
    monkeypatch.setattr(platforms, "x_refresh", lambda *a, **k: pytest.fail("token refreshed"))
    sess = Router({})
    assert post_video.main(args(video, "--dry-run"), session=sess) == 0
    assert sess.calls == []
    assert not (env / "log.jsonl").exists() and not (env / state.FILE).exists()


def test_bluesky_failure_fails_the_run(env, video):
    sess = Router(bsky_routes({("POST", "createRecord"): Resp({"e": 1}, 500)}))
    assert post_video.main(args(video), session=sess, sleep=lambda s: None) == 1
    entry = autopost.read_log(env)[-1]
    assert "video_bluesky_url" not in entry and "video_x_url" not in entry


# --- checks
@pytest.mark.parametrize("x,b,why", [
    ("Calm \u2014 really", B_TEXT, "em dash"),
    (X_TEXT, "Stop your reels", "Reels"),
    (f"Pre-order: {APP}", B_TEXT, "X post has a link"),
    (X_TEXT, "See https://example.com", "unknown link"),
    (X_TEXT, "Hush is out now!", "out before"),
    ("", B_TEXT, "X post is empty"),
    ("a" * 281, B_TEXT, "too long"),
])
def test_text_checks(x, b, why):
    issues = post_video.text_problems(x, b, None, ["x", "bluesky"])
    assert any(why.lower() in i.lower() for i in issues), issues


def test_text_checks_only_cover_chosen_platform():
    assert post_video.text_problems("", B_TEXT, None, ["bluesky"]) == []
    assert post_video.text_problems(X_TEXT, B_TEXT, REPLY, ["x", "bluesky"]) == []


def test_private_words_block_the_run(env, video, monkeypatch):
    monkeypatch.setenv("SOCIAL_BANNED_WORDS", "secretname")
    sess = Router({})
    rc = post_video.main(["--video", str(video), "--bluesky-text", "hi SecretName " + B_TEXT],
                         session=sess)
    assert rc == 1 and sess.calls == []


def test_missing_video_fails(env, tmp_path):
    assert post_video.main(["--video", str(tmp_path / "nope.mp4"), "--x-text", X_TEXT,
                            "--bluesky-text", B_TEXT, "--dry-run"]) == 1


def test_launch_video_is_in_the_repo():
    assert post_video.DEFAULT_VIDEO.is_file()
    assert post_video.DEFAULT_VIDEO.read_bytes()[4:8] == b"ftyp"


def test_workflow_uses_social_concurrency_and_dispatch_only():
    # Plain-text checks: CI has no YAML parser installed.
    import re
    text = (Path(__file__).parents[2] / ".github/workflows/social-video.yml").read_text()
    assert re.search(r"^concurrency:\s*\n\s+group:\s*social\b", text, re.M)
    on_block = re.search(r"^on:\s*\n((?:[ \t]+.*\n|\s*\n)+)", text, re.M).group(1)
    triggers = re.findall(r"^  (\w+):", on_block, re.M)
    assert triggers == ["workflow_dispatch"]
    assert re.search(r"dry_run:(?:\n\s{8,}.*)*?\n\s+default:\s*true", text)
    assert re.search(r"video:(?:\n\s{8,}.*)*?\n\s+default:\s*\"?social/media/launch-video\.mp4\"?", text)
    assert "X_CLIENT" not in text and "X_REFRESH_TOKEN" not in text and "x_text" not in text
    assert "options: [bluesky]" in text
