"""Hush vertical video maker (YouTube Shorts / TikTok).

A short VideoSpec (hook, 2-4 screenshot scenes with captions, end line) is rendered into a
1080x1920 30 fps H.264 MP4 with a original music track. The look lives in
social/video/template.html: a 3D phone on white, soft fades, an original chill
background track from social/music.py (no licensed music). The page exposes
window.setTime(t), so every frame is deterministic; Chromium (Playwright) screenshots each
frame and ffmpeg encodes them.

Run:  python social/video_maker.py --sample out.mp4        (built-in sample, no Claude)
      python social/video_maker.py --spec spec.json out.mp4
Needs: playwright + chromium (`playwright install --with-deps chromium`), ffmpeg, and for a
      clean look the Inter font (`apt-get install fonts-inter` on Ubuntu).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Literal, Optional, get_args

from pydantic import BaseModel, Field, ValidationError

sys.path.insert(0, str(Path(__file__).parent))
import autopost  # noqa: E402
from autopost import BANNED, BETA_LINK, MODEL, POST_RULES, private_words  # noqa: E402

HERE = Path(__file__).parent
TEMPLATE = HERE / "video" / "template.html"
FPS = 30
W, H = 1080, 1920
FALLBACK_CHROMIUM = "/opt/pw-browsers/chromium"

# Pictures with a bare screen for the phone in video/assets/ (screen-<name>).
Screenshot = Literal["feed.png", "profile.png", "chat.png", "inbox.png", "story.png",
                     "comments.png", "2-what-hush-hides.png"]


class Scene(BaseModel):
    screenshot: Screenshot
    caption: str = Field(min_length=1, max_length=60)


class VideoSpec(BaseModel):
    hook: str = Field(min_length=1, max_length=70)
    scenes: list[Scene] = Field(min_length=2, max_length=4)
    end_line: str = Field(min_length=1, max_length=60)
    duration_s: float = Field(ge=15, le=30)
    on_app_store: bool = False  # end card says "On the App Store" instead of the beta


# What Claude fills in. No length limits in the schema (structured outputs drop them);
# the code checks them and sends the problems back.
class DraftScene(BaseModel):
    screenshot: Screenshot
    caption: str = Field(description="One short line shown above the phone, 60 characters at most. "
                         "Wrap one or two words in *asterisks* to colour them indigo (optional).")


class VideoSpecDraft(BaseModel):
    hook: str = Field(description="The first thing on screen, 1-2 short lines, 45 characters or less "
                      "is best, 70 at most. Must stop the scroll in 1.5 seconds. May wrap one or two "
                      "words in *asterisks* for the indigo accent.")
    scenes: list[DraftScene] = Field(description="2 to 4 scenes, each one screenshot on the phone "
                                     "with one caption line")
    end_line: str = Field(description="One calm line under the Hush name on the end card, "
                          "60 characters at most")
    duration_s: float = Field(description="Length in seconds, 15 to 30. About 4 seconds per scene "
                              "plus 6.5 for the hook and end card")
    youtube_title: str = Field(description="YouTube Shorts title, 90 characters at most, plain "
                               "and specific, no clickbait")
    youtube_description: str = Field(description="2-4 short lines, then the beta link on its own "
                                     "line, then #Shorts on the last line")
    tiktok_caption: str = Field(description="TikTok caption, under 300 characters, no links, "
                                "at most 3 hashtags at the end")

    def spec(self, on_app_store: bool = False) -> VideoSpec:
        return VideoSpec(hook=self.hook, scenes=[s.model_dump() for s in self.scenes],
                         end_line=self.end_line, duration_s=self.duration_s,
                         on_app_store=on_app_store)


SAMPLE = VideoSpec(
    hook="Your friends, without the *short video feed.*",
    scenes=[
        Scene(screenshot="2-what-hush-hides.png", caption="Hush hides the short video feed and Explore."),
        Scene(screenshot="feed.png", caption="Just the people you *follow.*"),
    ],
    end_line="Keep your friends. Lose the scroll.",
    duration_s=18,
)


# ---------------------------------------------------------------- checks

def text_problems(label: str, text: str) -> list[str]:
    found = []
    plain = text.replace("*", "")  # *emphasis* marks would hide words from the patterns
    for pattern, why in BANNED + POST_RULES:
        if re.search(pattern, plain, re.IGNORECASE):
            found.append(f"{label} {why}")
    for word in private_words():
        if word.lower() in text.lower():
            found.append(f"{label} mentions a private name")
    if len(re.findall(r"instagram", text, re.IGNORECASE)) > 1:
        found.append(f"{label} names Instagram more than once")
    for url in re.findall(r"https?://\S+", text):
        if url.rstrip(".,)") != BETA_LINK:
            found.append(f"{label} has an unknown link {url}")
    return found


def _words(s: str) -> set[str]:
    return set(re.findall(r"[a-z']+", s.lower()))


def hook_repeats(hook: str, recent_hooks: list[str]) -> bool:
    new = _words(hook)
    for old in recent_hooks:
        o = _words(old)
        if new and o and (new == o or len(new & o) / len(new | o) > 0.6):
            return True
    return False


def draft_problems(d: VideoSpecDraft, recent_hooks: Optional[list[str]] = None) -> list[str]:
    found = []
    try:
        d.spec()
    except ValidationError as e:
        for err in e.errors():
            where = ".".join(str(x) for x in err["loc"])
            found.append(f"{where}: {err['msg']}")
    on_screen = [("hook", d.hook), ("end_line", d.end_line)] + [
        (f"scene {i + 1} caption", s.caption) for i, s in enumerate(d.scenes)]
    for label, text in on_screen + [("youtube_title", d.youtube_title),
                                    ("youtube_description", d.youtube_description),
                                    ("tiktok_caption", d.tiktok_caption)]:
        found += text_problems(label, text)
    for label, text in on_screen:
        if "http" in text or "#" in text:
            found.append(f"{label} is on screen: no links or hashtags")
    if len(d.youtube_title) > 90:
        found.append("youtube_title is over 90 characters")
    if "#shorts" in d.youtube_title.lower():
        found.append("youtube_title should not carry #Shorts (it goes in the description)")
    if BETA_LINK not in d.youtube_description:
        found.append(f"youtube_description must include the beta link {BETA_LINK}")
    if "#shorts" not in d.youtube_description.lower():
        found.append("youtube_description must end with #Shorts")
    lines = [ln for ln in d.youtube_description.splitlines()
             if ln.strip() and BETA_LINK not in ln and ln.strip().lower() != "#shorts"]
    if not 2 <= len(lines) <= 4:
        found.append("youtube_description needs 2-4 lines of text besides the link and #Shorts")
    if re.search(r"https?://", d.tiktok_caption):
        found.append("tiktok_caption must not contain a link")
    if len(d.tiktok_caption) > 300:
        found.append("tiktok_caption is over 300 characters")
    if len(re.findall(r"#\w", d.tiktok_caption)) > 3:
        found.append("tiktok_caption has more than 3 hashtags")
    if recent_hooks and hook_repeats(d.hook, recent_hooks):
        found.append("hook repeats a recent video's hook, pick a different angle")
    return found


# ---------------------------------------------------------------- drafting

def _ask(theme: str, recent_hooks: list[str], feedback: Optional[str], on_app_store: bool) -> str:
    shots = "\n".join(f"- {name}: {a['shows']}" for name, a in autopost.ASSETS.items()
                      if name in get_args(Screenshot))
    recent = "\n".join(f"- {h}" for h in recent_hooks[-20:]) or "(none yet)"
    end = "On the App Store" if on_app_store else "Free beta on TestFlight"
    ask = (
        f"Plan a 15-30 second vertical video (YouTube Shorts and TikTok) for Hush. Theme: {theme}.\n\n"
        "How the video looks: white background, a 3D iPhone showing one real Hush screenshot per "
        "scene, one caption line above it, soft fades, a calm original lo-fi track underneath, no voice. It opens with a big "
        "hook line, then 2-4 scenes, then an end card with the app icon, the name Hush, your "
        f"end_line and a button that says \"{end}\".\n\n"
        "The hook does all the work: a concrete moment or a clear claim that makes someone stop "
        "in the first 1.5 seconds. Calm, a little dry, never shouty, no question opener. "
        "Captions are what the viewer reads while looking at the screenshot, so each one must "
        "match its screenshot. Only claim what the brief says Hush does. Never tell a made-up "
        "story about the maker or a friend, in the video, title, description or caption.\n\n"
        f"Screenshots you can use (each at most once, so plan as many scenes as there are screenshots, at least 2):\n{shots}\n\n"
        f"Hooks of recent videos (don't repeat their idea or wording):\n{recent}\n\n"
        "Also write: youtube_title (90 characters at most, specific, no clickbait, no all caps), "
        "youtube_description (2-4 short lines, then the beta link "
        f"{BETA_LINK} on its own line, then #Shorts), tiktok_caption (no link, TikTok has none "
        "in captions; say 'link in bio' only if it fits; at most 3 hashtags).\n"
        "Never say Reels; say short videos. Name Instagram at most once in each text."
    )
    if feedback:
        ask += f"\n\nYour last plan broke these rules, fix them: {feedback}"
    return ask


def draft_spec(log: list[dict], theme: str, client=None, tries: int = 3,
               on_app_store: bool = False) -> VideoSpecDraft:
    """Ask Claude for a video plan plus titles and captions, checked against the house rules.

    log: the shorts log (list of dicts); entries' "hook" values are passed as recent hooks.
    Call .spec(on_app_store) on the result to get the VideoSpec to render.
    """
    if client is None:
        import anthropic
        client = anthropic.Anthropic()
    brief = (HERE / "brand.md").read_text()
    recent_hooks = [e["hook"] for e in log if e.get("hook")]
    feedback = None
    for _ in range(tries):
        resp = client.messages.parse(
            model=MODEL,
            max_tokens=16000,
            system=brief,
            output_config={"effort": "medium"},
            messages=[{"role": "user", "content": _ask(theme, recent_hooks, feedback, on_app_store)}],
            output_format=VideoSpecDraft,
        )
        d = resp.parsed_output
        if resp.stop_reason == "refusal" or d is None:
            feedback = "you gave no plan; return one"
            print(f"Video plan missing (stop reason {resp.stop_reason})")
            continue
        issues = draft_problems(d, recent_hooks)
        if not issues:
            return d
        feedback = "; ".join(issues)
        print(f"Video plan rejected: {feedback}")
    raise RuntimeError(f"No video plan passed the checks after {tries} tries: {feedback}")


# ---------------------------------------------------------------- rendering

def _launch(pw):
    try:
        return pw.chromium.launch()
    except Exception:
        if os.path.exists(FALLBACK_CHROMIUM):
            return pw.chromium.launch(executable_path=FALLBACK_CHROMIUM)
        raise


def render(spec: VideoSpec, out_path, fps: int = FPS, quality: int = 90,
           music_seed: str | None = "hush") -> Path:
    """Render spec to a vertical MP4 (H.264 yuv420p, 1080x1920, AAC). Returns out_path.

    The sound is an original chill track from music.py, seeded by music_seed (a new track
    per seed). music_seed=None gives a silent track.
    """
    from playwright.sync_api import sync_playwright

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found")
    frames = round(spec.duration_s * fps)
    with tempfile.TemporaryDirectory(prefix="hush-frames-") as tmp:
        tmp = Path(tmp)
        with sync_playwright() as pw:
            browser = _launch(pw)
            page = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script(f"window.SPEC = {json.dumps(spec.model_dump())};")
            page.goto(TEMPLATE.resolve().as_uri())
            page.wait_for_function("window.READY === true", timeout=30000)
            if errors:
                browser.close()
                raise RuntimeError(f"template error: {errors[0]}")
            for i in range(frames):
                page.evaluate("t => window.setTime(t)", i / fps)
                page.screenshot(path=str(tmp / f"f{i:05d}.jpg"), type="jpeg", quality=quality)
            browser.close()
            if errors:
                raise RuntimeError(f"template error: {errors[0]}")
        if music_seed is None:
            audio_in = ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        else:
            import music
            wav = music.write_wav(tmp / "music.wav", music.make_track(spec.duration_s, music_seed))
            audio_in = ["-i", str(wav)]
        subprocess.run([
            ffmpeg, "-y", "-loglevel", "error",
            "-framerate", str(fps), "-i", str(tmp / "f%05d.jpg"),
            *audio_in,
            "-map", "0:v", "-map", "1:a", "-shortest",
            "-vf", f"scale={W}:{H},format=yuv420p",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-profile:v", "high",
            "-r", str(fps), "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart", str(out_path),
        ], check=True)
    return out_path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out", nargs="?", help="output .mp4 path")
    ap.add_argument("--sample", metavar="OUT", help="render the built-in sample spec (no Claude)")
    ap.add_argument("--spec", help="JSON file with a VideoSpec")
    args = ap.parse_args(argv)
    if args.sample:
        spec, out = SAMPLE, args.sample
    elif args.spec and args.out:
        spec, out = VideoSpec(**json.loads(Path(args.spec).read_text())), args.out
    else:
        ap.error("use --sample OUT or --spec FILE OUT")
    start = time.time()
    path = render(spec, out)
    print(f"Rendered {path} ({spec.duration_s:.0f} s) in {time.time() - start:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
