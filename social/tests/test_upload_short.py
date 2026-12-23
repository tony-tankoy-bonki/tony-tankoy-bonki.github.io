import upload_short


def test_problems_flags_banned_and_length(monkeypatch):
    monkeypatch.setenv("SOCIAL_BANNED_WORDS", "secretname")
    assert upload_short.problems("ok", "fine") == []
    assert upload_short.problems("", "x")
    assert upload_short.problems("x" * 101, "")
    assert upload_short.problems("Hush", "no Reels here")
    assert upload_short.problems("Hush secretname", "")


def test_dry_run_uploads_nothing(tmp_path, monkeypatch):
    v = tmp_path / "v.mp4"
    v.write_bytes(b"0000ftyp")
    called = []
    monkeypatch.setattr(upload_short.youtube, "upload", lambda *a, **k: called.append(1))
    assert upload_short.main(["--video", str(v), "--title", "Hush", "--dry-run"]) == 0
    assert called == []


def test_missing_video(tmp_path):
    assert upload_short.main(["--video", str(tmp_path / "no.mp4"), "--title", "Hush"]) == 1


def test_upload_adds_shorts_tag(tmp_path, monkeypatch):
    v = tmp_path / "v.mp4"
    v.write_bytes(b"0000ftyp")
    for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setattr(upload_short.youtube, "access_token", lambda *a, **k: "tok")
    seen = {}
    def fake_upload(token, path, title, desc, tags, **k):
        seen["desc"] = desc
        return {"id": "abc", "url": "https://youtube.com/shorts/abc"}
    monkeypatch.setattr(upload_short.youtube, "upload", fake_upload)
    assert upload_short.main(["--video", str(v), "--title", "Hush", "--description", "Hi"]) == 0
    assert seen["desc"].endswith("#Shorts")
