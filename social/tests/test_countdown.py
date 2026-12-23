import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import autopost  # noqa: E402
import platforms  # noqa: E402

PRE = "https://example.com/hush-preorder"
APP = autopost.APP_STORE_DEFAULT
DEC23, XMAS, JAN8 = date(2026, 12, 23), date(2026, 12, 25), date(2027, 1, 8)


def c(x="17 days until Hush is on the App Store.", b="17 days until Hush is on the App Store. #NoSurf",
      image="none", link=False):
    return autopost.CountdownDraft(angle="a", x_text=x, bluesky_text=b, image=image, include_link=link)


def main_draft():
    return autopost.Draft(theme="demo", x_text="Your feed can have an end.",
                          bluesky_text="Your feed can have an end. #NoSurf", image="none",
                          include_beta_link=False)


# --- dates
def test_window():
    assert not autopost.in_countdown(date(2026, 12, 22))
    assert autopost.in_countdown(DEC23) and autopost.in_countdown(JAN8)
    assert not autopost.in_countdown(date(2027, 1, 9))


def test_day_counting_and_tomorrow():
    assert autopost.days_to_launch(DEC23) == 17
    assert autopost.countdown_phrase(DEC23) == "17 days"
    assert autopost.countdown_phrase(date(2027, 1, 7)) == "2 days"
    assert autopost.countdown_phrase(JAN8) == "tomorrow"


def test_counts_in_dublin_time():
    # 23:30 UTC on 22 Dec is still 22 Dec in Dublin (GMT in winter); 00:10 UTC 23 Dec is 23 Dec.
    assert autopost.dublin_today(datetime(2026, 12, 22, 23, 30, tzinfo=timezone.utc)) == date(2026, 12, 22)
    assert autopost.dublin_today(datetime(2026, 12, 23, 0, 10, tzinfo=timezone.utc)) == DEC23


def test_angles_vary_and_seasonal_days():
    assert autopost.countdown_angle(XMAS)[0] == "seasonal note" and "Christmas Day" in autopost.countdown_angle(XMAS)[1]
    assert "St Stephen's Day" in autopost.countdown_angle(date(2026, 12, 26))[1]
    assert "New Year's Day" in autopost.countdown_angle(date(2027, 1, 1))[1]
    plain = [autopost.countdown_angle(date(2026, 12, d))[0] for d in (27, 28, 29, 30)]
    assert len(set(plain)) == 4


# --- checks
def test_clean_countdown_passes():
    assert autopost.countdown_problems(c(), DEC23, None) == []
    assert autopost.countdown_problems(c(x="Seventeen days to go.", b="Seventeen days to go."), DEC23, None) == []
    assert autopost.countdown_problems(c(x="Hush lands tomorrow.", b="Tomorrow."), JAN8, None) == []


def test_must_say_the_right_count():
    issues = autopost.countdown_problems(c(), JAN8, None)
    assert any("'tomorrow'" in i for i in issues)
    assert any("'16 days'" in i for i in autopost.countdown_problems(c(), date(2026, 12, 24), None))


@pytest.mark.parametrize("text,why", [
    ("17 days. Hush is live now", "out before"),
    ("17 days. Out now on the App Store", "out before"),
    ("17 days and it's downloadable", "downloaded"),
    ("17 days. https://apps.apple.com/app/hush/id1", "App Store link"),
    ("17 days. Message alerts too", "notifications"),
    ("17 days. Never see notifications", "notifications"),
    ("17 days until no Reels", "Reels"),
    ("17 days. Hush blocks ads", "ads"),
    ("17 days \u2014 nearly", "em dash"),
])
def test_rule_breakers_are_caught(text, why):
    issues = autopost.countdown_problems(c(x=text, b=text), DEC23, None)
    assert any(why.lower() in i.lower() for i in issues), issues


def test_x_under_200():
    long = "17 days. " + "calm " * 40
    assert any("under 200" in i for i in autopost.countdown_problems(c(x=long), DEC23, None))


def test_link_only_when_preorder_url_set():
    with_link = c(b="17 days. " + PRE, link=True)
    assert any("no link" in i for i in autopost.countdown_problems(with_link, DEC23, None))
    assert any("isn't allowed" in i for i in autopost.countdown_problems(with_link, DEC23, None))
    assert autopost.countdown_problems(with_link, DEC23, PRE) == []
    # With a link to share, every countdown post carries it.
    assert any("must be true" in i for i in autopost.countdown_problems(c(), DEC23, PRE))
    beta = c(b="17 days. " + autopost.BETA_LINK)
    assert any("isn't allowed" in i for i in autopost.countdown_problems(beta, DEC23, PRE))
    assert any("never on X" in i for i in autopost.countdown_problems(c(x="17 days " + PRE, link=True,
                                                                        b="17 days " + PRE), DEC23, PRE))


def test_preorder_link_may_be_an_app_store_address():
    url = "https://apps.apple.com/app/hush/id123"
    assert autopost.countdown_problems(c(b="17 days. " + url, link=True), DEC23, url) == []


def test_similar_to_main_post_is_caught():
    assert autopost.countdown_too_similar(c(x="Your feed can have an end.", b="Your feed can have an end. #NoSurf"),
                                          autopost.countdown_context([], main_draft()))
    assert not autopost.countdown_too_similar(c(), autopost.countdown_context([], main_draft()))


# --- whole run
class Clock(autopost.datetime):
    day, hour = DEC23, 9

    @classmethod
    def now(cls, tz=None):
        return cls(cls.day.year, cls.day.month, cls.day.day, cls.hour, 37, tzinfo=tz)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SOCIAL_DATA_DIR", str(tmp_path))
    for k in ("BSKY_HANDLE", "BSKY_APP_PASSWORD", "X_CLIENT_ID", "X_CLIENT_SECRET", "X_REFRESH_TOKEN",
              "GITHUB_STEP_SUMMARY", "HUSH_PREORDER_URL", "SOCIAL_COUNTDOWN", "SOCIAL_APP_LINK",
              "HUSH_APP_STORE_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(autopost, "datetime", Clock)
    Clock.day, Clock.hour = DEC23, 9
    monkeypatch.setenv("BSKY_HANDLE", "h")
    monkeypatch.setenv("BSKY_APP_PASSWORD", "p")
    monkeypatch.setenv("X_CLIENT_ID", "cid")
    monkeypatch.setenv("X_CLIENT_SECRET", "sec")
    monkeypatch.setenv("X_REFRESH_TOKEN", "seed")
    monkeypatch.setattr(platforms, "x_refresh", lambda *a: {"access_token": "a", "refresh_token": "n"})
    calls = {"x": [], "bsky": [], "main": [], "countdown": []}
    monkeypatch.setattr(platforms, "x_post", lambda tok, text, img=None, reply_to=None:
                        calls["x"].append((text, reply_to)) or f"https://x.com/HushCalmSocial/status/{len(calls['x'])}")
    monkeypatch.setattr(platforms, "bsky_post", lambda h, p, text, *a, **k:
                        calls["bsky"].append(text) or "https://bsky.app/b")
    monkeypatch.setattr(autopost, "make_good_draft",
                        lambda log, day, links, client=None: calls["main"].append(day) or main_draft())
    return tmp_path, calls


def fake_countdown(calls, draft):
    def f(log, day, main, url, client=None):
        calls["countdown"].append((day, main, url))
        return draft
    return f


def test_per_slot_guard_and_shared_draft(env, monkeypatch):
    tmp, calls = env
    monkeypatch.setattr(autopost, "make_good_countdown", fake_countdown(calls, c(b="17 days. " + APP, link=True)))
    assert autopost.main(["--countdown", "--platform", "x"]) == 0
    assert calls["x"] == [("17 days until Hush is on the App Store.", None),
                          (autopost.app_line(DEC23), "1")]  # the App Store link as a reply
    assert autopost.main(["--countdown", "--platform", "x"]) == 0  # X backup: nothing
    assert len(calls["x"]) == 2
    Clock.hour = 11
    assert autopost.main(["--countdown", "--platform", "bluesky"]) == 0
    assert autopost.main(["--countdown", "--platform", "bluesky"]) == 0  # Bluesky backup
    assert len(calls["bsky"]) == 1 and len(calls["countdown"]) == 1  # one draft for both
    # The countdown saw today's main draft (written early, and kept for the main runs).
    assert calls["countdown"][0][1].x_text == "Your feed can have an end." and len(calls["main"]) == 1
    log = autopost.read_log(tmp)
    assert len(log) == 1
    e = log[0]
    assert e["date"] == "2026-12-23" and e["countdown_x_url"].endswith("/1") and e["countdown_bluesky_url"]
    assert "x_url" not in e and "bluesky_url" not in e  # main post slots untouched


def test_main_post_still_posts_after_countdown(env, monkeypatch):
    tmp, calls = env
    Clock.day = date(2026, 12, 24)  # Thursday: the main post has no required link
    monkeypatch.setattr(autopost, "make_good_countdown", fake_countdown(calls, c(x="16 days.", b="16 days.")))
    assert autopost.main(["--countdown"]) == 0
    Clock.hour = 14
    assert autopost.main(["--platform", "x"]) == 0
    assert calls["x"][-2:] == [("Your feed can have an end.", None),
                               (autopost.app_line(date(2026, 12, 24)), "3")]
    assert len(calls["main"]) == 1
    e = autopost.read_log(tmp)[0]
    assert e["x_url"] and e["countdown_x_url"] and e["countdown_bluesky_url"]
    # Countdown backups still see their slot as done.
    assert autopost.main(["--countdown"]) == 0
    assert len(calls["bsky"]) == 1


def test_x_link_goes_in_reply_when_preorder_url_set(env, monkeypatch):
    tmp, calls = env
    monkeypatch.setenv("HUSH_PREORDER_URL", PRE)
    monkeypatch.setattr(autopost, "make_good_countdown",
                        fake_countdown(calls, c(b="17 days. " + PRE, link=True)))
    assert autopost.main(["--countdown"]) == 0
    assert calls["countdown"][0][2] == PRE
    assert calls["x"][0] == ("17 days until Hush is on the App Store.", None)
    assert calls["x"][1] == (autopost.countdown_link_reply(PRE, DEC23), "1")
    assert calls["x"][1][0] == "Pre-order Hush, free on the App Store, coming 9 January: " + PRE
    assert PRE in calls["bsky"][0]
    assert autopost.read_log(tmp)[0]["countdown_x_link_url"].endswith("/2")


def test_app_store_link_by_default_when_url_unset(env, monkeypatch):
    tmp, calls = env
    monkeypatch.setattr(autopost, "make_good_countdown", fake_countdown(calls, c(b="17 days. " + APP, link=True)))
    assert autopost.main(["--countdown"]) == 0
    assert calls["countdown"][0][2] == APP == "https://apps.apple.com/app/id6849283144"
    assert calls["x"][1] == (autopost.app_line(DEC23), "1") and APP in calls["bsky"][0]


def test_no_link_when_switched_off(env, monkeypatch):
    tmp, calls = env
    monkeypatch.setenv("SOCIAL_APP_LINK", "off")
    monkeypatch.setattr(autopost, "make_good_countdown", fake_countdown(calls, c()))
    assert autopost.main(["--countdown"]) == 0
    assert calls["countdown"][0][2] is None and len(calls["x"]) == 1  # no reply


def test_countdown_prompt_asks_for_preorder_with_the_link():
    client = FakeClient([c(b="17 days. Pre-order: " + APP, link=True)])
    autopost.make_good_countdown([], DEC23, None, APP, client=client)
    ask = client.kw[0]["messages"][0]["content"]
    assert APP in ask and "pre-order" in ask and "include_link true" in ask


def test_outside_window_and_pause_do_nothing(env, monkeypatch):
    tmp, calls = env
    monkeypatch.setattr(autopost, "make_good_countdown", lambda *a, **k: pytest.fail("drafted"))
    for day in (date(2026, 12, 22), date(2027, 1, 9), date(2027, 1, 20)):
        Clock.day = day
        assert autopost.main(["--countdown"]) == 0
    Clock.day = DEC23
    monkeypatch.setenv("SOCIAL_COUNTDOWN", "off")
    assert autopost.main(["--countdown"]) == 0
    assert calls["x"] == calls["bsky"] == [] and autopost.read_log(tmp) == []


def test_dry_run_posts_nothing(env, monkeypatch):
    tmp, calls = env
    monkeypatch.setattr(autopost, "make_good_countdown", fake_countdown(calls, c()))
    assert autopost.main(["--countdown", "--dry-run"]) == 0
    assert calls["x"] == calls["bsky"] == [] and autopost.read_log(tmp) == []
    assert not (tmp / "today-draft.json").exists()


class FakeClient:
    def __init__(self, outs):
        self.messages, self.outs, self.kw = self, list(outs), []

    def parse(self, **kw):
        self.kw.append(kw)
        out = self.outs.pop(0)

        class R:
            stop_reason, parsed_output = "end_turn", out
        return R()


def test_drafting_retries_with_feedback_and_says_tomorrow():
    client = FakeClient([c(x="Hush is live now, tomorrow", b="Tomorrow."), c(x="Tomorrow.", b="Tomorrow, calmly.")])
    out = autopost.make_good_countdown([], JAN8, main_draft(), None, client=client)
    assert out.x_text == "Tomorrow."
    first, second = (k["messages"][0]["content"] for k in client.kw)
    assert "tomorrow" in first.lower() and "Your feed can have an end." in first
    assert "No link of any kind" in first and "out before 9 Jan" in second
    assert client.kw[0]["model"] == autopost.MODEL and client.kw[0]["output_format"] is autopost.CountdownDraft


def test_workflow_maps_every_cron():
    wf = (autopost.HERE.parent / ".github" / "workflows" / "social-countdown.yml").read_text()
    crons = re.findall(r'cron: "([^"]+)"', wf)
    assert len(crons) == 4
    for cron in crons:
        assert wf.count(f'"{cron}"') == 2, cron  # listed once and mapped once in the case statement
    assert "group: social" in wf and "--countdown" in wf and "vars.HUSH_PREORDER_URL" in wf
    assert "vars.SOCIAL_COUNTDOWN" in wf


def test_workflows_default_to_the_app_store_link():
    wf_dir = autopost.HERE.parent / ".github" / "workflows"
    for name in ("social-countdown.yml", "social-post.yml", "social-shorts.yml"):
        wf = (wf_dir / name).read_text()
        assert f"vars.HUSH_PREORDER_URL || '{APP}'" in wf, name
        assert "SOCIAL_APP_LINK: ${{ vars.SOCIAL_APP_LINK }}" in wf, name
