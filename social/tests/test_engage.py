import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import engage  # noqa: E402
import engage_api as api  # noqa: E402
import platforms  # noqa: E402
import state  # noqa: E402

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)  # a Monday
ME = "did:plc:me"


class Resp:
    def __init__(self, data, status=200):
        self._d, self.status_code = data, status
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
        return [kw for m, u, kw in self.calls if m == method and part in u]


class FakeClient:
    def __init__(self, decisions):
        self.decisions, self.asks = list(decisions), []
        self.messages = self

    def parse(self, **kw):
        self.asks.append(kw)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=self.decisions.pop(0))


def reply(text):
    return engage.ReplyDecision(action="reply", reason="ok", text=text)


def notif(n, reason="reply", did="did:plc:a", text="Does it work on iPad?", at="2026-12-21T10:0{}:00.000Z",
          root=None):
    rec = {"text": text}
    if root:
        rec["reply"] = {"root": root, "parent": root}
    return {"uri": f"at://{did}/app.bsky.feed.post/p{n}", "cid": f"c{n}", "reason": reason,
            "author": {"did": did, "handle": "a.bsky.social"}, "record": rec,
            "indexedAt": at.format(n)}


def bsky_routes(notifs, profile=None, followers=10):
    prof = profile if profile is not None else {
        "uri": "at://x", "cid": "pc", "value": {"$type": "app.bsky.actor.profile", "displayName": "Hush"}}
    return {
        ("POST", "createSession"): {"did": ME, "accessJwt": "j"},
        ("GET", "getRecord"): prof,
        ("POST", "putRecord"): {"uri": "u", "cid": "c"},
        ("GET", "listNotifications"): {"notifications": notifs},
        ("GET", "getProfiles"): lambda kw: {"profiles": [{"did": d, "followersCount": followers}
                                                         for d in kw["params"]["actors"]]},
        ("GET", "getPostThread"): {"thread": {"post": {}, "parent": {
            "post": {"author": {"did": ME, "handle": "hush"}, "record": {"text": "Hush is calm."}}}}},
        ("POST", "createRecord"): {"uri": f"at://{ME}/app.bsky.feed.post/r1", "cid": "rc"},
        ("POST", "updateSeen"): {},
    }


@pytest.fixture
def env(monkeypatch, tmp_path):
    for k in ("GITHUB_STEP_SUMMARY", "SOCIAL_AUTOPOST", "SOCIAL_REPLIES", "X_CLIENT_ID",
              "X_CLIENT_SECRET", "X_REFRESH_TOKEN", "GITHUB_TOKEN", "SOCIAL_BANNED_WORDS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BSKY_HANDLE", "hush.bsky.social")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "pw")
    monkeypatch.setenv("SOCIAL_DATA_DIR", str(tmp_path))
    return tmp_path


# --- Bluesky

def test_notification_filtering_and_cursor(env):
    notifs = [notif(3), notif(1, reason="like"), notif(2, did=ME), notif(4, reason="mention"),
              notif(5, at="2026-12-19T10:0{}:00.000Z")]  # older than 24h on first run
    sess = Router(bsky_routes(notifs))
    st = engage.load_state(env)
    client = FakeClient([reply("Thanks!"), reply("Not yet, iPhone only for now.")])
    engage.run_bluesky(st, client, True, [], sess, NOW)
    posted = sess.sent("POST", "createRecord")
    assert len(posted) == 2  # p3 and p4 only, oldest first
    assert posted[0]["json"]["record"]["reply"]["parent"]["uri"].endswith("/p3")
    assert st["bsky"]["cursor"] == "2026-12-21T10:04:00.000Z"
    assert len(sess.sent("POST", "updateSeen")) == 1
    # Second run: nothing newer than the cursor, no Claude calls, no posts.
    sess2 = Router(bsky_routes(notifs))
    engage.run_bluesky(st, FakeClient([]), True, [], sess2, NOW)
    assert sess2.sent("POST", "createRecord") == []


def test_root_and_parent_refs(env):
    root = {"uri": "at://did:plc:me/app.bsky.feed.post/root", "cid": "rootcid"}
    parent, r = engage.bsky_refs(notif(1, root=root))
    assert parent == {"uri": "at://did:plc:a/app.bsky.feed.post/p1", "cid": "c1"} and r == root
    parent, r = engage.bsky_refs(notif(1))
    assert r == parent
    sess = Router(bsky_routes([notif(1, root=root)]))
    engage.run_bluesky(engage.load_state(env), FakeClient([reply("Try " + engage.BETA_LINK)]),
                       True, [], sess, NOW)
    rec = sess.sent("POST", "createRecord")[0]["json"]["record"]
    assert rec["reply"]["root"] == root and rec["reply"]["parent"]["cid"] == "c1"
    assert rec["facets"][0]["features"][0]["uri"] == engage.BETA_LINK


def test_do_not_reply(env):
    st = engage.load_state(env)
    sess = Router(bsky_routes([notif(1, text="@hush.bsky.social stop"), notif(2)]))
    engage.run_bluesky(st, FakeClient([]), True, [], sess, NOW)
    assert st["do_not_reply"] == ["did:plc:a"]
    assert sess.sent("POST", "createRecord") == []  # p2 is from the same person
    assert engage.wants_out("please unsubscribe me")
    assert not engage.wants_out("I can't stop scrolling, this helps")


def test_replies_off_posts_nothing(env):
    sess = Router(bsky_routes([notif(1)]))
    engage.run_bluesky(engage.load_state(env), FakeClient([reply("Hi")]), False, [], sess, NOW)
    assert sess.sent("POST", "createRecord") == [] and sess.sent("POST", "updateSeen") == []


def test_bot_label_added_only_if_missing(env):
    sess = Router(bsky_routes([]))
    engage.run_bluesky(engage.load_state(env), FakeClient([]), True, [], sess, NOW)
    rec = sess.sent("POST", "putRecord")[0]["json"]["record"]
    assert rec["displayName"] == "Hush" and rec["labels"]["values"] == [{"val": "bot"}]
    labelled = {"uri": "u", "cid": "c", "value": {"labels": {"values": [{"val": "bot"}]}}}
    sess = Router(bsky_routes([], profile=labelled))
    engage.run_bluesky(engage.load_state(env), FakeClient([]), True, [], sess, NOW)
    assert sess.sent("POST", "putRecord") == []


def test_reply_checks_retry_then_skip(env, monkeypatch):
    monkeypatch.setenv("SOCIAL_BANNED_WORDS", "secretname")
    assert engage.reply_problems("Calm \u2014 yes", "bluesky")
    assert engage.reply_problems("hi secretname", "bluesky")
    assert engage.reply_problems("See " + engage.BETA_LINK, "x")
    assert not engage.reply_problems("See " + engage.BETA_LINK, "bluesky")
    c = FakeClient([reply("A game-changer"), reply("x" * 300)])
    d = engage.decide_reply("ctx", "bluesky", c)
    assert d.action == "skip" and "feedback" not in c.asks[0]["messages"][0]["content"]
    assert "AI-sounding" in c.asks[1]["messages"][0]["content"]


def test_big_account_becomes_notable(env):
    notable = []
    sess = Router(bsky_routes([notif(1)], followers=9000))
    engage.run_bluesky(engage.load_state(env), FakeClient([reply("Thanks")]), True, notable, sess, NOW)
    assert notable[0]["followers"] == 9000


# --- X

def test_x_token_saved_before_use(env, monkeypatch):
    monkeypatch.setenv("X_CLIENT_ID", "cid")
    monkeypatch.setenv("X_CLIENT_SECRET", "sec")
    monkeypatch.setenv("X_REFRESH_TOKEN", "seed ")
    monkeypatch.setattr(platforms, "x_refresh",
                        lambda c, s, rt: {"access_token": "a", "refresh_token": "next-" + rt})
    assert engage.x_access_token(env) == "a"
    assert state.load(env, "sec")["refresh_token"] == "next-seed"
    engage.x_access_token(env)  # saved token wins over the seed secret
    assert state.load(env, "sec")["refresh_token"] == "next-next-seed"



def test_full_run_never_touches_x(env, monkeypatch):
    # Hush dropped X: even with old X secrets set, a full run never refreshes the X token
    # or calls the X API, and the Bluesky and alert sections still run.
    monkeypatch.setenv("X_CLIENT_ID", "cid")
    monkeypatch.setenv("X_CLIENT_SECRET", "sec")
    monkeypatch.setenv("X_REFRESH_TOKEN", "seed")
    monkeypatch.setattr(platforms, "x_refresh", lambda *a, **k: pytest.fail("X token refreshed"))
    monkeypatch.setattr(engage, "run_x", lambda *a, **k: pytest.fail("X section ran"))
    calls = []
    monkeypatch.setattr(engage, "run_bluesky", lambda *a, **k: calls.append("bluesky"))
    monkeypatch.setattr(engage, "run_alerts", lambda st, d, gh, x_token, *a, **k: calls.append(("alerts", x_token)))
    assert engage.main([], session=Router({}), client=FakeClient([])) == 0
    assert calls == ["bluesky", ("alerts", None)]


def gh_routes():
    return {
        ("GET", "/reactions"): [],
        ("GET", "api.github.com/repos/o/r/issues"): [],
        ("POST", "/issues/7/comments"): {"id": 99},
        ("POST", "api.github.com/repos/o/r/issues"): {"number": 7},
        ("PATCH", "/issues/comments/"): {},
    }


def test_x_mentions_drafted_into_issue_not_posted(env):
    routes = {
        ("GET", "users/me"): {"data": {"id": "42"}},
        ("GET", "users/42/mentions"): {"data": [
            {"id": "11", "author_id": "5", "text": "@HushCalmSocial is it free?"},
            {"id": "10", "author_id": "42", "text": "own"}],
            "includes": {"users": [{"id": "5", "username": "fan", "public_metrics": {"followers_count": 6000}}]}},
        **gh_routes(),
    }
    sess = Router(routes)
    st, notable = engage.load_state(env), []
    gh = api.GitHub("t", "o/r", sess)
    engage.run_x(st, "tok", gh, FakeClient([reply("Yes, it's free.")]), True, notable, sess, NOW)
    assert sess.sent("POST", "/tweets") == []
    issue = sess.sent("POST", "repos/o/r/issues")[0]["json"]
    assert issue["title"] == engage.APPROVAL_TITLE and "@tony-tankoy-bonki" in issue["body"]
    body = sess.sent("POST", "/issues/7/comments")[0]["json"]["body"]
    assert "https://x.com/i/status/11" in body and "Yes, it's free." in body and "React 👍" in body
    assert st["x"]["pending"]["11"]["comment_id"] == 99 and st["x"]["since_id"] == "11"
    assert notable[0]["key"] == "x:11"


@pytest.mark.parametrize("votes,posted,label", [
    ([("+1", "tony-tankoy-bonki")], True, "Posted: "),
    ([("+1", "stranger")], False, None),
    ([("-1", "tony-tankoy-bonki")], False, "Dropped"),
])
def test_approval_reactions(env, votes, posted, label):
    xs = {"pending": {"11": {"comment_id": 99, "text": "Yes, free.", "created": NOW.isoformat()}}}
    routes = {
        ("GET", "comments/99/reactions"): [{"content": c, "user": {"login": u}} for c, u in votes],
        ("PATCH", "comments/99"): {},
        ("POST", "/tweets"): {"data": {"id": "500"}},
    }
    sess = Router(routes)
    engage.handle_approvals(xs, "tok", api.GitHub("t", "o/r", sess), True, NOW, sess)
    tweets = sess.sent("POST", "/tweets")
    assert bool(tweets) == posted
    if posted:
        assert tweets[0]["json"]["reply"] == {"in_reply_to_tweet_id": "11"}
    if label:
        assert sess.sent("PATCH", "comments/99")[0]["json"]["body"].startswith(label)
        assert xs["pending"] == {} and xs["handled"] == ["11"]
    else:
        assert "11" in xs["pending"]


def test_approval_waits_when_off_and_expires(env):
    xs = {"pending": {"11": {"comment_id": 99, "text": "t", "created": "2026-12-01T00:00:00+00:00"}}}
    sess = Router({("GET", "reactions"): [{"content": "+1", "user": {"login": "tony-tankoy-bonki"}}]})
    engage.handle_approvals(xs, "tok", api.GitHub("t", "o/r", sess), False, NOW, sess)
    assert "11" in xs["pending"]
    sess = Router({("GET", "reactions"): [], ("PATCH", "comments/99"): {}})
    engage.handle_approvals(xs, "tok", api.GitHub("t", "o/r", sess), True, NOW, sess)
    assert xs["pending"] == {} and sess.sent("PATCH", "comments/99")[0]["json"]["body"].startswith("Expired")


# --- alerts

def test_threshold_fires_once(env):
    (env / "log.jsonl").write_text(json.dumps({
        "date": "2026-12-20", "bluesky_text": "Friends first, no Explore.", "x_text": "Friends first.",
        "bluesky_url": "https://bsky.app/profile/hush.bsky.social/post/abc",
        "x_url": "https://x.com/HushCalmSocial/status/77"}) + "\n")
    likes = {"n": 4}
    routes = {
        ("GET", "resolveHandle"): {"did": "did:plc:me"},
        ("GET", "getPosts"): lambda kw: {"posts": [{"uri": "at://did:plc:me/app.bsky.feed.post/abc",
                                                   "likeCount": likes["n"]}]},
        ("GET", "/2/tweets"): {"data": [{"id": "77", "public_metrics": {"like_count": 1, "quote_count": 0}}]},
        ("POST", "repos/o/r/issues"): {"number": 8},
    }
    sess = Router(routes)
    gh = api.GitHub("t", "o/r", sess)
    st = engage.load_state(env)
    engage.run_alerts(st, env, gh, "tok", [], sess, NOW)
    assert sess.sent("POST", "issues") == []
    likes["n"] = 12
    engage.run_alerts(st, env, gh, "tok", [], sess, NOW)
    engage.run_alerts(st, env, gh, "tok", [], sess, NOW)
    issues = sess.sent("POST", "issues")
    assert len(issues) == 1
    assert issues[0]["json"]["title"].startswith("Engagement: Friends first, no Explore.")
    assert "@tony-tankoy-bonki" not in issues[0]["json"]["body"] and "12 likes" in issues[0]["json"]["body"]


def test_notable_alert_once_and_weekly_summary(env):
    sunday = datetime(2026, 12, 27, 9, 0, tzinfo=timezone.utc)
    sess = Router({("POST", "repos/o/r/issues"): {"number": 9},
                   ("GET", "getProfile"): {"followersCount": 120}})
    gh = api.GitHub("t", "o/r", sess)
    st = engage.load_state(env)
    n = [{"key": "x:1", "platform": "X", "url": "u", "who": "big", "followers": 9000, "text": "hi"}]
    engage.run_alerts(st, env, gh, None, n, sess, sunday)
    engage.run_alerts(st, env, gh, None, n, sess, sunday)
    titles = [kw["json"]["title"] for kw in sess.sent("POST", "issues")]
    assert titles == ["Engagement: big (9,000 followers) replied on X", "Weekly social summary 2026-12-27"]


def test_sections_fail_independently(env, monkeypatch):
    calls = []
    monkeypatch.setattr(engage, "run_bluesky", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(engage, "run_alerts", lambda *a, **k: calls.append("alerts"))
    assert engage.main([], session=Router({}), client=FakeClient([])) == 1
    assert calls == ["alerts"]
    assert (env / engage.STATE_FILE).exists()


def test_profile_record_keeps_avatar_and_drops_pronouns():
    import bsky_profile as prof
    cur = {"avatar": {"ref": "x"}, "pronouns": "he/him", "labels": {"values": [{"val": "bot"}]}}
    rec = prof.build_record(cur, {"ref": "b"})
    assert rec["avatar"] == {"ref": "x"} and "pronouns" not in rec
    assert rec["banner"] == {"ref": "b"} and rec["labels"]["values"][0]["val"] == "bot"
    assert len(rec["description"]) <= 256 and "\u2014" not in rec["description"]


def test_only_high_priority_alerts_ping_the_owner():
    assert not engage.high_priority({"likes": 12, "reposts": 0, "replies": 0, "quotes": 0})
    assert engage.high_priority({"likes": 50})
    assert engage.high_priority({"quotes": 5})


def test_engage_replies_never_carry_the_app_store_link():
    import autopost
    text = f"Thanks! Pre-order here: {autopost.APP_STORE_DEFAULT}"
    assert any("may not contain links" in i for i in engage.reply_problems(text, "x"))
    assert any("unknown link" in i for i in engage.reply_problems(text, "bluesky"))
