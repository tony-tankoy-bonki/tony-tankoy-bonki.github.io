import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
import bsky_metrics as bm  # noqa: E402

DID = "did:plc:me"


def post(rkey, text, likes=0, reposts=0, replies=0, quotes=0, reply=False, embed=None,
         did=DID, created="2026-12-21T19:41:00Z"):
    rec = {"text": text, "createdAt": created}
    if reply:
        rec["reply"] = {"parent": {}, "root": {}}
    p = {"uri": f"at://{did}/app.bsky.feed.post/{rkey}", "author": {"did": did}, "record": rec,
         "likeCount": likes, "repostCount": reposts, "replyCount": replies, "quoteCount": quotes}
    if embed:
        p["embed"] = {"$type": embed}
    return {"post": p}


class Resp:
    def __init__(self, data):
        self._d, self.status_code, self.text = data, 200, ""

    def json(self):
        return self._d


class Session:
    def __init__(self, feed):
        self.feed, self.calls = feed, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        if url.endswith("getProfile"):
            return Resp({"did": DID, "followersCount": 1234})
        return Resp({"feed": self.feed})


def test_rows_label_rank_and_skip_reposts(tmp_path):
    (tmp_path / "log.jsonl").write_text(json.dumps({
        "date": "2026-12-21", "theme": "build in public",
        "bluesky_url": "https://bsky.app/profile/h/post/aaa",
        "countdown_bluesky_url": "https://bsky.app/profile/h/post/bbb", "countdown_angle": "a feature"}) + "\n")
    feed = [post("aaa", "Beta opened #buildinpublic https://x.y", likes=6, reposts=3, replies=1,
                 embed="app.bsky.embed.images#view"),
            post("bbb", "17 days", likes=2),
            post("ccc", "Nice detail", replies=1, reply=True),
            {**post("ddd", "someone else's", likes=50, did="did:plc:other"), "reason": {"$type": "repost"}}]
    rs = bm.rows(feed, DID, bm.log_labels(tmp_path))
    assert [r["kind"] for r in rs] == ["daily", "countdown", "reply"]
    top = rs[0]
    assert top["score"] == 6 + 2 * 4 and top["media"] == "image" and top["tags"] == "#buildinpublic"
    assert top["theme"] == "build in public" and top["link"] == "yes"
    assert top["url"] == f"https://bsky.app/profile/{DID}/post/aaa"
    assert rs[1]["theme"] == "a feature"


def test_main_prints_summary(tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("SOCIAL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    s = Session([post("aaa", "Hello #indiedev", likes=3, embed="app.bsky.embed.video#view")])
    assert bm.main(s) == 0
    text = summary.read_text()
    assert "**Followers:** 1,234" in text and "| 1 | 3 | 3 |" in text
    assert "Average score by media (own posts)" in text and "| video | 1 | 3.0 |" in text
    assert "19:00 UTC" in text
    assert s.calls[1][1]["filter"] == "posts_with_replies"
