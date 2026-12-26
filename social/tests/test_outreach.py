import itertools
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
import engage  # noqa: E402
import engage_api as api  # noqa: E402
import outreach  # noqa: E402
from test_engage import FakeClient, Resp, Router  # noqa: E402

NOW = datetime(2026, 12, 22, 13, 47, tzinfo=timezone.utc)
ME = "did:plc:me"
OWNER = engage.OWNER


def ok(text, mentions=False):
    return outreach.OutreachDecision(action="reply", reason="ok", text=text, mentions_hush=mentions)


def skip():
    return outreach.OutreachDecision(action="skip", reason="nothing to add")


def bpost(n, text="Screen time was 6 hours yesterday. Trying a grey screen this week.",
          did=None, likes=50, hours_ago=2, liked=False):
    did = did or f"did:plc:u{n}"
    return {"uri": f"at://{did}/app.bsky.feed.post/p{n}", "cid": f"c{n}",
            "author": {"did": did, "handle": f"person{n}.bsky.social"},
            "record": {"text": text, "createdAt": (NOW - timedelta(hours=hours_ago)).isoformat()},
            "likeCount": likes, "repostCount": 2, "replyCount": 1,
            "viewer": {"like": "at://x" if liked else None}}


def profile(did, followers=1500, bio="Writer. Walks a lot.", posts=400, follows=300, bot=False,
            following=False):
    return {"did": did, "followersCount": followers, "followsCount": follows, "postsCount": posts,
            "description": bio, "displayName": "Someone",
            "labels": [{"val": "bot"}] if bot else [], "viewer": {"following": "x" if following else None}}


def gh_routes(reactions=None):
    return {
        ("GET", "/reactions"): reactions or [],
        ("PATCH", "/issues/comments/"): {},
        ("GET", "api.github.com/repos/o/r/issues"): [],
        ("POST", "/comments"): lambda kw, ids=itertools.count(100): {"id": next(ids)},
        ("POST", "api.github.com/repos/o/r/issues"): {"number": 7},
    }


def bsky_routes(posts, profiles=None, reactions=None):
    profiles = profiles or {}
    return {
        **gh_routes(reactions),
        ("POST", "createSession"): {"did": ME, "accessJwt": "j"},
        ("GET", "getRecord"): {"uri": "u", "cid": "c", "value": {"labels": {"values": [{"val": "bot"}]}}},
        ("GET", "searchPosts"): {"posts": posts},
        ("GET", "getProfiles"): lambda kw: {"profiles": [profiles.get(d) or profile(d)
                                                         for d in kw["params"]["actors"]]},
        ("POST", "createRecord"): {"uri": f"at://{ME}/app.bsky.feed.post/r1", "cid": "rc"},
    }


def records(sess, collection):
    return [kw["json"]["record"] for kw in sess.sent("POST", "createRecord")
            if kw["json"]["collection"] == collection]


@pytest.fixture
def env(monkeypatch, tmp_path):
    for k in ("GITHUB_STEP_SUMMARY", "SOCIAL_AUTOPOST", "SOCIAL_REPLIES", "SOCIAL_OUTREACH",
              "SOCIAL_OUTREACH_AUTO_ENGAGE", "X_CLIENT_ID", "X_CLIENT_SECRET", "X_REFRESH_TOKEN",
              "GITHUB_TOKEN", "GITHUB_REPOSITORY", "SOCIAL_BANNED_WORDS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BSKY_HANDLE", "hush.bsky.social")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "pw")
    monkeypatch.setenv("SOCIAL_OUTREACH_AUTO_REPLY", "off")  # tests opt in to auto replies
    monkeypatch.setenv("SOCIAL_DATA_DIR", str(tmp_path))
    return tmp_path


def run_bsky(env, sess, client, st=None, post=True, auto=False):
    st = st or outreach.load_state(env)
    gh = api.GitHub("t", "o/r", sess)
    outreach.run_bluesky(st, env, gh, client, post, False, auto, sess, NOW)
    return st


# --- skip rules

@pytest.mark.parametrize("text,why", [
    ("The election made my screen time explode", "political"),
    ("Doomscrolling since my dad passed away", "grief"),
    ("Screen time while in hospital is all I have", "health crisis"),
    ("How much screen time should my kids get?", "kids"),
    ("Instagram changed the feed again, unreal", "Meta/Instagram"),
    ("Zuckerberg wants all your screen time", "Meta/Instagram"),
    ("Swapped my phone for a paperback after dinner.", None),
])
def test_skip_topics(text, why):
    assert outreach.skip_reason(text) == why


def test_skip_rules_filter_candidates(env):
    (env / engage.STATE_FILE).write_text(json.dumps({"do_not_reply": ["did:plc:u2", "x:9"]}))
    posts = [bpost(1), bpost(2), bpost(3, did=ME), bpost(4), bpost(5), bpost(6, hours_ago=30),
             bpost(7, text="Doomscrolling about the election again"), bpost(8)]
    profiles = {"did:plc:u4": profile("did:plc:u4", bot=True),
                "did:plc:u5": profile("did:plc:u5", bio="Official app for focus. Link in bio")}
    st = outreach.load_state(env)
    st["authors"]["did:plc:u8"] = "2026-12-15T10:00:00+00:00"  # 7 days ago: still cooling down
    cands = outreach.bsky_candidates(posts, profiles)
    keep = outreach.usable(cands, st, outreach.opt_out_list(st, env), ME, NOW)
    reasons = {c["key"].rsplit("/", 1)[-1]: c.get("skip") for c in cands}
    assert reasons["p2"] == "opted out" and reasons["p3"] == "our own post"
    assert reasons["p4"] == "a bot" and reasons["p5"] == "looks like a brand"
    assert reasons["p6"] == "older than a day" and reasons["p7"] == "political"
    assert [c["key"].rsplit("/", 1)[-1] for c in keep] == ["p1", "p8"]
    assert [c["cooling"] for c in keep] == [False, True]
    # Only p1 is drafted: p8's author was drafted to 7 days ago.
    sess = Router(bsky_routes(posts, profiles))
    (env / engage.STATE_FILE).write_text(json.dumps({"do_not_reply": ["did:plc:u2"]}))
    st = run_bsky(env, sess, FakeClient([ok("A grey screen helped me too, the colour does a lot.")]), st)
    comments = sess.sent("POST", "/comments")
    assert len(comments) == 1 and "/post/p1" in comments[0]["json"]["body"]
    # 15 days later the author can be drafted to again.
    assert not outreach.cooling_down({"authors": {"k": "2026-12-07T10:00:00+00:00"}}, "k", NOW)


def test_ranking_favours_real_audiences():
    small = {"likes": 30, "reposts": 0, "replies": 0, "followers": 10}
    big = {"likes": 30, "reposts": 0, "replies": 0, "followers": 20000}
    assert outreach.score(big) > outreach.score(small)


# --- drafts, approval, nothing posts without 👍

def test_bluesky_drafts_go_to_issue_and_post_only_after_owner_thumbs_up(env):
    sess = Router(bsky_routes([bpost(1, likes=80)]))
    st = run_bsky(env, sess, FakeClient([ok("Grey screen plus charging it in the hall works for me.")]))
    assert records(sess, "app.bsky.feed.post") == []  # not posted
    issue = sess.sent("POST", "repos/o/r/issues")[0]["json"]
    assert issue["title"] == outreach.BSKY_TITLE and f"@{OWNER}" in issue["body"]
    body = sess.sent("POST", "/comments")[0]["json"]["body"]
    assert "https://bsky.app/profile/person1.bsky.social/post/p1" in body
    assert "person1.bsky.social" in body and "1,500 followers" in body and "80 likes" in body
    assert "React 👍" in body
    key = "at://did:plc:u1/app.bsky.feed.post/p1"
    assert key in st["bsky"]["pending"] and st["bsky"]["days"]["2026-12-22"]["drafts"] == 1

    # A stranger's 👍 does nothing.
    sess = Router(bsky_routes([], reactions=[{"content": "+1", "user": {"login": "stranger"}}]))
    run_bsky(env, sess, FakeClient([]), st)
    assert records(sess, "app.bsky.feed.post") == [] and key in st["bsky"]["pending"]
    # Owner's 👍 while posting is off: still waits.
    sess = Router(bsky_routes([], reactions=[{"content": "+1", "user": {"login": OWNER}}]))
    run_bsky(env, sess, FakeClient([]), st, post=False)
    assert records(sess, "app.bsky.feed.post") == [] and key in st["bsky"]["pending"]
    # Owner's 👍: posted as a reply to the original post.
    sess = Router(bsky_routes([], reactions=[{"content": "+1", "user": {"login": OWNER}}]))
    run_bsky(env, sess, FakeClient([]), st)
    rec = records(sess, "app.bsky.feed.post")
    assert len(rec) == 1 and rec[0]["reply"]["parent"] == {"uri": key, "cid": "c1"}
    assert rec[0]["text"].startswith("Grey screen") and st["bsky"]["pending"] == {}
    assert sess.sent("PATCH", "/issues/comments/")[0]["json"]["body"].startswith("Posted: ")


def x_search(n=3, followers=2000):
    return {"data": [{"id": str(100 + i), "author_id": str(i), "text": f"Screen time habit {i}: grey screen",
                      "created_at": "2026-12-22T09:00:00.000Z",
                      "public_metrics": {"like_count": 40 + i, "retweet_count": 3}} for i in range(n)],
            "includes": {"users": [{"id": str(i), "username": f"writer{i}", "description": "Novelist",
                                    "public_metrics": {"followers_count": followers}} for i in range(n)]}}


def test_x_drafts_need_thumbs_up_and_reads_are_capped(env):
    routes = {**gh_routes(), ("GET", "users/me"): {"data": {"id": "42"}},
              ("GET", "tweets/search/recent"): x_search(10)}
    sess = Router(routes)
    st = outreach.load_state(env)
    gh = api.GitHub("t", "o/r", sess)
    client = FakeClient([ok(f"Useful thought {i}.") for i in range(10)])
    outreach.run_x(st, env, "tok", gh, client, True, False, sess, NOW)
    assert sess.sent("POST", "/tweets") == []  # nothing posted
    assert len(sess.sent("POST", "/comments")) == outreach.DRAFT_CAP
    assert sess.sent("POST", "repos/o/r/issues")[0]["json"]["title"] == "X replies to approve"
    q = sess.sent("GET", "search/recent")[0]["params"]
    assert q["max_results"] == 10 and "-from:HushCalmSocial" in q["query"]
    day = st["x"]["days"]["2026-12-22"]
    assert day["searches"] == 1 and day["usd"] <= outreach.X_DAILY_USD
    # Second run the same day: no second search (cost cap), no new drafts.
    sess2 = Router({**gh_routes()})
    outreach.run_x(st, env, "tok", api.GitHub("t", "o/r", sess2), FakeClient([]), True, False, sess2, NOW)
    assert sess2.sent("GET", "search/recent") == [] and sess2.sent("POST", "/tweets") == []
    # Owner approves one: only that one is posted, as a reply, with no likes or follows on X.
    first = next(iter(st["x"]["pending"]))
    routes3 = {("GET", f"/comments/{st['x']['pending'][first]['comment_id']}/reactions"):
               [{"content": "+1", "user": {"login": OWNER}}],
               **gh_routes(), ("POST", "/tweets"): {"data": {"id": "900"}}}
    sess3 = Router(routes3)
    outreach.run_x(st, env, "tok", api.GitHub("t", "o/r", sess3), FakeClient([]), True, False, sess3, NOW)
    tweets = sess3.sent("POST", "/tweets")
    assert len(tweets) == 1 and tweets[0]["json"]["reply"] == {"in_reply_to_tweet_id": first}
    assert all("likes" not in u and "following" not in u for _, u, _ in sess3.calls)


def test_x_cost_estimate():
    assert outreach.x_cost({"posts_read": 10, "users_read": 10}) == 0.15
    assert outreach.x_can_search({}) and not outreach.x_can_search({"searches": 1})
    assert not outreach.x_can_search({"posts_read": 10, "users_read": 10})


def test_bluesky_draft_cap_per_day(env):
    posts = [bpost(i) for i in range(1, 12)]
    st = outreach.load_state(env)
    for _ in range(4):  # four runs in a day: 2 + 2 + 1 + 0
        sess = Router(bsky_routes(posts))
        run_bsky(env, sess, FakeClient([ok(f"Helpful idea {i}.") for i in range(10)]), st)
    assert len(st["bsky"]["pending"]) == outreach.DRAFT_CAP
    assert st["bsky"]["days"]["2026-12-22"]["drafts"] == outreach.DRAFT_CAP


# --- Hush mentions: at most 1 in 4

def test_mention_limit_one_in_four(env):
    posts = [bpost(i) for i in range(1, 12)]
    st = outreach.load_state(env)
    texts = []
    for run in range(4):
        sess = Router(bsky_routes(posts))
        # Claude tries to mention Hush every time; when not allowed the check rejects it twice.
        client = FakeClient([ok("I built Hush so my feed just ends.", True)] * 20)
        run_bsky(env, sess, client, st)
        for ask in client.asks:
            content = ask["messages"][0]["content"]
            assert ("IS allowed" in content) or ("NOT allowed" in content)
        texts += [kw["json"]["body"] for kw in sess.sent("POST", "/comments")]
        st["bsky"]["days"] = {}  # pretend a new day so the daily cap doesn't stop the test
    assert sum("Hush so my feed" in t for t in texts) == 1
    assert outreach.mention_allowed({"mentions": [True, False, False, False]})
    assert not outreach.mention_allowed({"mentions": [True, False, False]})
    assert outreach.mention_allowed({"mentions": []})


def test_outreach_checks(env, monkeypatch):
    monkeypatch.setenv("SOCIAL_BANNED_WORDS", "privatename")
    P = outreach.outreach_problems
    assert P("Try " + engage.BETA_LINK, "bluesky", True)  # no links, even the beta link
    assert P("hush.app has it", "bluesky", True)
    assert P("Link in bio if you want it", "bluesky", True)
    assert P("Hush helps, short videos gone", "bluesky", False)
    assert P("Hush keeps your message notifications", "bluesky", True)
    assert P("Instagram is fine, Instagram is loud", "bluesky", True)
    assert P("No more Reels for me", "x", False)
    assert P("Hush removes ads", "x", True)
    assert P("hi privatename", "x", False)
    assert P("Approved by Meta", "x", True)
    assert not P("Turning off non-human notifications helped me most.", "x", False)
    assert P("I built Hush so the feed ends. Messages still work.", "x", True)  # it doesn't end
    assert P("Hush shows friends' posts, then you're all caught up.", "bluesky", True)
    assert not P("I built Hush to hide the short videos. Messages still work.", "x", True)
    assert not P("The feed ends when I put the phone in a drawer.", "bluesky", False)


# --- automatic likes and follows (Bluesky only, behind a switch)

def test_likes_and_follows_off_by_default(env):
    sess = Router(bsky_routes([bpost(1)]))
    run_bsky(env, sess, FakeClient([skip()]))
    assert records(sess, "app.bsky.feed.like") == [] and records(sess, "app.bsky.graph.follow") == []


def test_likes_and_follows_capped_and_filtered(env, monkeypatch):
    # Pretend Claude read every post and judged it worth joining.
    def approve_all(st, section, cands, *a, **k):
        for c in cands:
            c["approved_by_claude"] = True
        return 0
    monkeypatch.setattr(outreach, "draft_replies", approve_all)
    posts = [bpost(i, likes=10 + i) for i in range(1, 25)] + [bpost(30, liked=True)]
    profiles = {f"did:plc:u{i}": profile(f"did:plc:u{i}", followers=100000) for i in range(1, 15)}
    profiles["did:plc:u20"] = profile("did:plc:u20", following=True)
    profiles["did:plc:u21"] = profile("did:plc:u21", posts=3)
    profiles["did:plc:u22"] = profile("did:plc:u22", follows=9000, followers=200)
    st = outreach.load_state(env)
    sess = Router(bsky_routes(posts, profiles))
    run_bsky(env, sess, FakeClient([skip()] * 20), st, auto=True)
    likes, follows = records(sess, "app.bsky.feed.like"), records(sess, "app.bsky.graph.follow")
    assert len(likes) == outreach.LIKE_CAP and len(follows) == outreach.FOLLOW_CAP
    assert "at://did:plc:u30/app.bsky.feed.post/p30" not in {r["subject"]["uri"] for r in likes}
    followed = {r["subject"] for r in follows}
    assert not followed & {"did:plc:u20", "did:plc:u21", "did:plc:u22"}
    assert not followed & {f"did:plc:u{i}" for i in range(1, 15)}  # too big: likely not a person
    # Same day again: caps already used.
    sess = Router(bsky_routes(posts, profiles))
    run_bsky(env, sess, FakeClient([skip()] * 20), st, auto=True)
    assert records(sess, "app.bsky.feed.like") == [] and records(sess, "app.bsky.graph.follow") == []
    assert {e["action"] for e in st["log"]} == {"like", "follow"}


def test_no_likes_or_follows_when_posting_off(env):
    sess = Router(bsky_routes([bpost(1)]))
    run_bsky(env, sess, FakeClient([skip()]), post=False, auto=True)
    assert records(sess, "app.bsky.feed.like") == []


# --- switches and state

def test_pause_switch(env, monkeypatch):
    monkeypatch.setenv("SOCIAL_OUTREACH", "off")
    assert outreach.main([], session=Router({}), client=FakeClient([])) == 0
    assert not (env / outreach.STATE_FILE).exists()


def test_dry_run_files_and_posts_nothing(env, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("SOCIAL_OUTREACH_AUTO_ENGAGE", "on")
    sess = Router(bsky_routes([bpost(1)]))
    assert outreach.main(["--dry-run"], session=sess, client=FakeClient([ok("Nice trick.")])) == 0
    assert sess.sent("POST", "/comments") == [] and sess.sent("POST", "createRecord") == []
    assert sess.sent("POST", "putRecord") == []
    st = json.loads((env / outreach.STATE_FILE).read_text())
    assert st["bsky"]["pending"] == {}


def test_sections_fail_independently(env, monkeypatch):
    monkeypatch.setattr(outreach, "run_bluesky", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert outreach.main([], session=Router({("POST", "x"): Resp({}, 500)}), client=FakeClient([])) == 1
    assert (env / outreach.STATE_FILE).exists()
def test_on_topic_filters_unrelated_posts():

    assert outreach.on_topic({"text": "Cutting my screen time for January"})
    assert outreach.on_topic({"text": "Doomscrolling again at 2am"})
    assert not outreach.on_topic({"text": "Fred Astaire in this novel is perfect"})
    assert not outreach.on_topic({"text": "Bird photos from the marsh today"})
    assert all(q.startswith('"') or " " not in q for q in outreach.BSKY_QUERIES)


def test_likes_and_follows_only_posts_claude_approved():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
    st = {"bsky": {"liked": [], "followed": [], "days": {}}}
    base = {"liked": False, "following": False, "followers": 500, "posts": 300, "follows": 200,
            "url": "u", "handle": "h", "cid": "c"}
    cands = [dict(base, key="a", author_key="A", approved_by_claude=False),
             dict(base, key="b", author_key="B")]
    lines = []
    orig = outreach.summary
    outreach.summary = lines.append
    try:
        outreach.bsky_likes_and_follows(st, None, cands, False, now)
    finally:
        outreach.summary = orig
    assert lines == []


def test_auto_reply_posts_on_same_run_unless_thumbs_down(env, monkeypatch):
    monkeypatch.setenv("SOCIAL_OUTREACH_AUTO_REPLY", "on")
    sess = Router(bsky_routes([bpost(1, likes=80)]))
    st = run_bsky(env, sess, FakeClient([ok("Grey screen plus charging it in the hall works for me.")]))
    rec = records(sess, "app.bsky.feed.post")
    assert len(rec) == 1 and rec[0]["text"].startswith("Grey screen") and st["bsky"]["pending"] == {}
    # The draft is still filed in the issue as a record.
    assert sess.sent("POST", "/comments")


def test_auto_reply_respects_owner_thumbs_down(env, monkeypatch):
    monkeypatch.setenv("SOCIAL_OUTREACH_AUTO_REPLY", "on")
    sess = Router(bsky_routes([bpost(1, likes=80)], reactions=[{"content": "-1", "user": {"login": OWNER}}]))
    st = run_bsky(env, sess, FakeClient([ok("Grey screen plus charging it in the hall works for me.")]))
    assert records(sess, "app.bsky.feed.post") == [] and st["bsky"]["pending"] == {}


@pytest.mark.parametrize("platform", ["x", "bluesky"])
def test_outreach_replies_stay_link_free_with_preorders_open(platform):
    import autopost
    for text in (f"Pre-order Hush: {autopost.APP_STORE_DEFAULT}", "Pre-order it on apps.apple.com",
                 f"Try the beta {autopost.BETA_LINK}"):
        assert any("may not contain any link" in i
                   for i in outreach.outreach_problems(text, platform, allow_mention=True))


def test_x_outreach_never_runs(env, monkeypatch):
    # Hush dropped X: no X section, even with the old SOCIAL_OUTREACH_X switch on.
    monkeypatch.setenv("SOCIAL_OUTREACH_X", "on")
    called = []
    monkeypatch.setattr(outreach, "run_x", lambda *a, **k: called.append(1))
    monkeypatch.setattr(outreach, "run_bluesky", lambda *a, **k: None)
    monkeypatch.setattr(outreach.engage, "x_access_token", lambda d: "tok")
    assert outreach.main(["--dry-run"], session=Router({}), client=FakeClient([])) == 0
    assert called == []
