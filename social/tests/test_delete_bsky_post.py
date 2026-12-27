import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import delete_bsky_post as d  # noqa: E402

URL = "https://bsky.app/profile/hush.test/post/3abc"


class Resp:
    def __init__(self, data=None, status=200):
        self._d, self.status_code, self.text, self.content = data or {}, status, "", b"x"

    def json(self):
        return self._d


class Session:
    """A fake Bluesky holding the posts in `posts`."""

    def __init__(self, posts, sticky=False):
        self.posts, self.sticky, self.deleted = dict(posts), sticky, []

    def post(self, url, json=None, **_):
        if url.endswith("createSession"):
            return Resp({"did": "did:plc:me", "accessJwt": "t"})
        assert url.endswith("deleteRecord")
        self.deleted.append(json)
        if not self.sticky:
            self.posts.pop(json["rkey"])
        return Resp()

    def get(self, url, params=None, **_):
        text = self.posts.get(params["rkey"])
        return Resp({"value": {"text": text}}) if text else Resp(status=400)


def test_deletes_only_the_named_post():
    s = Session({"3abc": "made up", "3xyz": "keep"})
    assert d.delete(URL, "hush.test", "pw", s) == "made up"
    assert s.posts == {"3xyz": "keep"}
    assert s.deleted == [{"repo": "did:plc:me", "collection": "app.bsky.feed.post", "rkey": "3abc"}]


@pytest.mark.parametrize("url", [
    "https://bsky.app/profile/someone.else/post/3abc",
    "https://bsky.app/profile/hush.test",
    "3abc",
    "",
])
def test_refuses_other_accounts_and_partial_links(url):
    s = Session({"3abc": "made up"})
    with pytest.raises(ValueError):
        d.delete(url, "hush.test", "pw", s)
    assert not s.deleted


def test_missing_post_is_an_error():
    s = Session({})
    with pytest.raises(RuntimeError, match="Finding the post"):
        d.delete(URL, "hush.test", "pw", s)
    assert not s.deleted


def test_says_so_if_the_post_is_still_there():
    with pytest.raises(RuntimeError, match="still there"):
        d.delete(URL, "hush.test", "pw", Session({"3abc": "made up"}, sticky=True))
