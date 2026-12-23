"""Upload one ready-made video as a YouTube Short, by hand (workflow "Social: upload a Short").

Usage: python social/upload_short.py --video PATH --title T --description D [--dry-run]
Env:   YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN, SOCIAL_BANNED_WORDS
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import youtube  # noqa: E402

TAGS = ["Hush", "digital minimalism", "screen time", "iPhone app", "Calm January"]


def problems(title: str, description: str) -> list[str]:
    out = []
    if not title or len(title) > 100:
        out.append("title must be 1-100 characters")
    if len(description) > 5000:
        out.append("description is too long")
    text = f"{title}\n{description}".lower()
    banned = [w.strip().lower() for w in os.environ.get("SOCIAL_BANNED_WORDS", "").split(",") if w.strip()]
    for word in banned + ["reels"]:
        if word in text:
            out.append(f"contains a banned word: {word!r}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--description", default="")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    path = Path(args.video)
    if not path.is_file():
        print(f"No video at {path}")
        return 1
    issues = problems(args.title, args.description)
    if issues:
        print("Not uploading: " + "; ".join(issues))
        return 1
    if args.dry_run:
        print(f"Dry run: would upload {path} ({path.stat().st_size} bytes) as {args.title!r}")
        return 0
    token = youtube.access_token(os.environ["YT_CLIENT_ID"], os.environ["YT_CLIENT_SECRET"],
                                 os.environ["YT_REFRESH_TOKEN"])
    desc = args.description if "#Shorts" in args.description else args.description + "\n\n#Shorts"
    res = youtube.upload(token, path, args.title, desc, TAGS)
    print(f"Uploaded: {res['url']}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(f"YouTube Short: {res['url']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
