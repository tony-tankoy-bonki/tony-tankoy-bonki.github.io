import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parents[1]))
import video_maker as vm  # noqa: E402

LINK = vm.BETA_LINK


def good_draft(**kw):
    data = dict(
        hook="Your friends, without the *short video feed.*",
        scenes=[{"screenshot": "2-what-hush-hides.png", "caption": "The short video feed is hidden."},
                {"screenshot": "4-settings.png", "caption": "Free, made by one person."}],
        end_line="Keep your friends. Lose the scroll.",
        duration_s=16,
        youtube_title="An iPhone app that keeps your friends and hides the short videos",
        youtube_description=f"Hush shows posts from people you follow.\nNo short video feed, no Explore.\n{LINK}\n#Shorts",
        tiktok_caption="A calmer way to check in on friends. Free beta, link in bio. #DigitalMinimalism",
    )
    data.update(kw)
    return vm.VideoSpecDraft(**data)


# ---------------------------------------------------------------- spec validation

def test_sample_spec_is_valid():
    assert 2 <= len(vm.SAMPLE.scenes) <= 4
    assert vm.draft_problems(good_draft()) == []


@pytest.mark.parametrize("change", [
    {"duration_s": 10}, {"duration_s": 31},
    {"scenes": [{"screenshot": "2-what-hush-hides.png", "caption": "One scene only"}]},
    {"scenes": [{"screenshot": "2-what-hush-hides.png", "caption": "x" * 61}] * 2},
    {"scenes": [{"screenshot": "nope.png", "caption": "Unknown screenshot"}] * 2},
    {"scenes": [{"screenshot": "1-caught-up.png", "caption": "Retired screenshot"}] * 2},
])
def test_spec_rejects_bad_values(change):
    base = vm.SAMPLE.model_dump()
    base.update(change)
    with pytest.raises(ValidationError):
        vm.VideoSpec(**base)


def test_assets_exist_for_every_screenshot():
    html = vm.TEMPLATE.read_text()
    for name in vm.Scene.model_fields["screenshot"].annotation.__args__:
        assert name in html
        assert (vm.HERE / "assets" / name).exists()
    for f in ["icon.png", "screen-1-caught-up.png", "screen-2-what-hush-hides.png",
              "screen-4-settings.png"]:
        assert (vm.TEMPLATE.parent / "assets" / f).exists()


# ---------------------------------------------------------------- rules

@pytest.mark.parametrize("change,why", [
    ({"hook": "Delete Reels forever"}, "Reels"),
    ({"hook": "Your feed \u2014 endless"}, "em dash"),
    ({"youtube_title": "This app is a game-changer"}, "AI-sounding"),
    ({"youtube_title": "x" * 91}, "90 characters"),
    ({"youtube_description": "Only one line.\n#Shorts"}, "beta link"),
    ({"youtube_description": f"One.\nTwo.\n{LINK}"}, "#Shorts"),
    ({"youtube_description": f"Just one line.\n{LINK}\n#Shorts"}, "2-4 lines"),
    ({"tiktok_caption": f"Get it {LINK}"}, "link"),
    ({"tiktok_caption": "Instagram but calm. Instagram without the feed."}, "Instagram"),
    ({"end_line": "Follow us for more"}, "engagement bait"),
    ({"scenes": [{"screenshot": "2-what-hush-hides.png", "caption": "Done #calm"}] * 2}, "hashtags"),
    ({"hook": "Your feed has an *end.*"}, "feed ends"),
    ({"youtube_description": f"Friends' posts.\nThen you're all caught up.\n{LINK}\n#Shorts"}, "feed ends"),
])
def test_draft_problems_catch_rule_breaks(change, why):
    issues = vm.draft_problems(good_draft(**change))
    assert any(why.lower() in i.lower() for i in issues), issues


def test_private_words(monkeypatch):
    monkeypatch.setenv("SOCIAL_BANNED_WORDS", "Secretname")
    issues = vm.draft_problems(good_draft(end_line="Made by secretname"))
    assert any("private name" in i for i in issues)


def test_hook_repeats():
    assert vm.hook_repeats("Your feed was built to never end", ["your feed was built to *never end.*"])
    assert not vm.hook_repeats("Free, no ads, no tracking", ["Your feed was built to never end"])
    issues = vm.draft_problems(good_draft(), ["Your friends, without the short video feed."])
    assert any("hook" in i for i in issues)


# ---------------------------------------------------------------- drafting with a fake client

class FakeMessages:
    def __init__(self, drafts):
        self.drafts, self.calls = list(drafts), []

    def parse(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=self.drafts.pop(0))


def test_draft_spec_retries_with_feedback():
    msgs = FakeMessages([good_draft(hook="Skip the Reels"), good_draft()])
    client = SimpleNamespace(messages=msgs)
    log = [{"hook": "Free, no ads, no tracking"}]
    d = vm.draft_spec(log, "demo", client)
    assert d.hook == good_draft().hook
    assert len(msgs.calls) == 2
    first, second = msgs.calls
    assert first["model"] == vm.MODEL
    assert first["output_format"] is vm.VideoSpecDraft
    assert first["output_config"] == {"effort": "medium"}
    assert "Hush social voice" in first["system"]
    assert "Free, no ads, no tracking" in first["messages"][0]["content"]
    assert "Reels" in second["messages"][0]["content"]  # feedback sent back
    spec = d.spec(on_app_store=True)
    assert spec.on_app_store and len(spec.scenes) == 2


def test_draft_spec_gives_up():
    bad = good_draft(hook="Reels are gone")
    client = SimpleNamespace(messages=FakeMessages([bad, bad, bad]))
    with pytest.raises(RuntimeError, match="No video plan"):
        vm.draft_spec([], "demo", client)


def test_draft_spec_rejects_repeated_hook():
    client = SimpleNamespace(messages=FakeMessages([good_draft(), good_draft(hook="Then the phone goes *down.*")]))
    d = vm.draft_spec([{"hook": "Your friends, without the short video feed"}], "demo", client)
    assert d.hook == "Then the phone goes *down.*"


# ---------------------------------------------------------------- real render (slow)

def _can_render():
    if not shutil.which("ffmpeg"):
        return False
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            vm._launch(pw).close()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _can_render(), reason="needs chromium and ffmpeg")
def test_render_short_video(tmp_path):
    spec = vm.SAMPLE.model_copy(update={"duration_s": 15})
    out = vm.render(spec, tmp_path / "v.mp4", fps=10)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,pix_fmt",
         "-of", "json", str(out)], capture_output=True, text=True, check=True)
    streams = {s["codec_type"]: s for s in json.loads(probe.stdout)["streams"]}
    assert streams["video"]["codec_name"] == "h264"
    assert (streams["video"]["width"], streams["video"]["height"]) == (1080, 1920)
    assert streams["video"]["pix_fmt"] == "yuv420p"
    assert streams["audio"]["codec_name"] == "aac"


def test_music_track_is_seeded_stereo_and_faded():
    import music
    a = music.make_track(6, "2026-12-21")
    b = music.make_track(6, "2026-12-21")
    c = music.make_track(6, "2026-12-22")
    assert a.shape == (6 * music.SR, 2)
    assert (a == b).all() and not (a.shape == c.shape and (a == c).all())
    assert abs(a).max() <= 0.75 and abs(a[:100]).max() < 0.01 and abs(a[-100:]).max() < 0.01
