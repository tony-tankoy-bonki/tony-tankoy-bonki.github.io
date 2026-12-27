# Hush social auto-poster

Hush is on **Bluesky** and **YouTube** (Shorts, below). TikTok is posted by hand, from the
video the Shorts job makes. Hush dropped X in Dec 2026: no workflow passes X secrets or posts
there, and the old X code (`x_connect.py`, `x_token`, `run_x`) is kept unused in case it comes back.
The X secrets (`X_CLIENT_ID`, `X_CLIENT_SECRET`, `X_REFRESH_TOKEN`) can be deleted.

GitHub Actions asks Claude for one Bluesky post a day, checks it against the rules in `brand.md`,
and posts it every day at ~14:07 UTC, with a backup run at ~15:37 UTC. GitHub usually starts
scheduled runs 4-6 hours late, so posts tend to land around 18:30-20:00 UTC: afternoon in the US,
evening in Ireland and the UK, and always before midnight UTC (the post's date).

The day's draft is written by the first run and saved as `today-draft.json` on the `social-data`
branch; the backup run reuses it. Each day has one line in `log.jsonl`. TikTok and Reddit stay manual.

**What it writes each weekday (UTC):** Mon build in public, Tue an opinion on attention (no beta link),
Wed a demo of what Hush hides and what stays, with the beta link, Thu a decision or mistake and
the lesson, Fri a real question to the audience, Sat behind the scenes, Sun a small honest story.

**Links:** every daily and countdown post carries the App Store link
(https://apps.apple.com/app/id6849283144): "Pre-order ..., coming 9 January" until 8 Jan, then
"out now, free on the App Store" from 9 Jan (Dublin date). Override the link with the variable
`HUSH_PREORDER_URL` (or env `HUSH_APP_STORE_URL`); turn it off with the variable `SOCIAL_APP_LINK` =
`off`. The beta link keeps its cap: at most 3 a week (rolling 7 days; Wednesday always gets one).
Bluesky has the links in the post. Shorts get the App Store line in the YouTube description and the
TikTok caption. Outreach and engage replies stay link-free.

It lives in this public website repo because public repos run GitHub Actions for free; the app
repo is private. Secrets stay secret either way (forks and pull requests never see them).

- **Change what it writes:** edit `brand.md` (voice, facts it may claim, banned words, themes).
- **Screenshots it may attach:** `assets/` + `assets.json` (all cleaned: no real account names, no Instagram logo). The people and photos are invented, made with AI. A new picture also needs its name in `PostImage` in `autopost.py`.
- **Pause it:** repo Settings > Secrets and variables > Actions > Variables > add `SOCIAL_AUTOPOST` = `off`.
  It keeps drafting (see the run summary) but posts nothing. Delete the variable to restart.
- **Test it:** Actions > "Social: daily post" > Run workflow (the "Only draft" box is ticked by default;
  Bluesky is the only platform).
- **Preview the week:** Run workflow with "Draft the next 7 days" ticked. It posts nothing and
  writes `preview.md` (date, theme, Bluesky text, image, link or not) to the `social-data`
  branch. Locally: `python social/autopost.py --preview 7`.
- **What was posted:** `log.jsonl` on the `social-data` branch, plus links in each run's summary.
- **How Bluesky posts are doing:** Actions > "Social: Bluesky metrics" > Run workflow. It prints
  likes, reposts, replies and quotes for every post and reply, averages by kind, media, hashtag,
  hour and length, and the follower count, to the run summary (`social/bsky_metrics.py`).
- **Delete a Bluesky post:** Actions > "Social: delete a Bluesky post" > Run workflow, with the full
  link to the post. It only works on Hush's own posts and can't be undone (`social/delete_bsky_post.py`).
- **Hush updates reach the posts:** every drafting run reads the private app repo with
  `HUSH_READ_TOKEN` (merged pull requests and the App Store "What's New" text), keeps a short
  filtered list in `hush-updates.json` on `social-data` (reused if the repo can't be read), and
  gives it to the drafter (`social/hush_updates.py`). What a post may claim about a version comes
  only from "Versions" in `brand.md`: update that list when Apple approves or releases a version.
- **Launch countdown** ("Social: launch countdown", `autopost.py --countdown`): a second, short post
  on Bluesky each day from 23 Dec 2026 to 8 Jan 2027 (Dublin dates), ~11:37 UTC with a backup at
  ~13:37 UTC. Logged as `countdown_bluesky_url` in the day's entry, so it posts once. It writes the day's main draft early (the main runs reuse it) so the two don't
  repeat. Every countdown post carries the App Store pre-order link. Pause:
  variable `SOCIAL_COUNTDOWN` = `off`. It stops by itself after 8 Jan.

Safety checks before anything posts: no "Reels", no private names (from the `SOCIAL_BANNED_WORDS` secret), no tagging accounts, Instagram named at
most once, no claims about ads or Meta, no em dashes, AI buzzwords or engagement bait, only the beta
link allowed, link limits per week, hashtags (one or two
from #buildinpublic #indiedev #iosdev #DigitalMinimalism #ScreenTime #NoSurf), length limits, not too
similar to the last 20 posts, one post a day at most. A draft that fails is
rewritten up to 3 times, then the day is skipped.

Costs: Claude about 4 cents a day. Bluesky is free.

## Outreach (getting the new accounts seen)

Three times a day (09:41, 13:41, 20:41 UTC), "Social: outreach" (`outreach.py`) looks for popular
posts from the last 24 hours on Bluesky about screen time, doomscrolling, digital minimalism,
phone habits, social media breaks and new year phone resolutions, and drafts a short, useful reply
to the best few (in the voice of `outreach.md` + `brand.md`).

- **Replies post by themselves** (the owner's choice, 22 Dec 2026, knowing Bluesky's guidelines count
  unsolicited automated replies as spam). Each one is also recorded in the issue "Bluesky replies to
  approve"; a 👎 there stops one that hasn't gone out. To go back to approving each with a 👍, set the
  variable `SOCIAL_OUTREACH_AUTO_REPLY` = `off`.
- **Caps:** 5 drafts a day. Hush is named in at most 1 of every 4 drafts, never with a
  link. Authors get at most one draft per 14 days.
- **Skips:** opted-out people (the reply bot's do-not-reply list), our own posts, bots, brands, and
  anything about politics, grief, health crises, kids or Meta/Instagram.
- **Bluesky likes and follows:** up to 10 likes and 5 follows a day of real people posting on the
  topic. On by default (the owner's choice, same date and risk); set the variable
  `SOCIAL_OUTREACH_AUTO_ENGAGE` = `off` to stop them.
- **Pause it:** variable `SOCIAL_OUTREACH` = `off`. `SOCIAL_AUTOPOST`/`SOCIAL_REPLIES` = `off` keep it
  drafting but approved replies wait.
- **Test it:** Actions > "Social: outreach" > Run workflow ("Only draft" is ticked by default).

## Posting a video by hand (Bluesky)

Actions > "Social: post a video" > Run workflow. Fill in the Bluesky text (may carry the App Store
link).
It starts as a dry run (checks the texts and the video, posts nothing); untick "dry run" to post.
`social/post_video.py` uploads the video (default `social/media/launch-video.mp4`) with alt
text, and logs `video_bluesky_url` in today's entry on social-data, so running it again the same
day posts nothing.

## One-time setup (repo Settings > Secrets and variables > Actions > New repository secret)

| Secret | Where to get it |
|---|---|
| `ANTHROPIC_API_KEY` | console.anthropic.com > API keys > Create key. Add $5 of credit under Billing. |
| `BSKY_HANDLE` | The Hush Bluesky handle, e.g. `hushcalm.bsky.social` |
| `BSKY_APP_PASSWORD` | Bluesky app > Settings > Privacy and security > App passwords > Add. Not the real password. |
| `SOCIAL_BANNED_WORDS` | Comma-separated names that must never be posted (personal accounts). |

## YouTube Shorts (and TikTok by hand)

Every day at 16:00 UTC, "Social: YouTube Short" (`shorts.py`) asks Claude for a short vertical
video on the day's theme from the weekly mix (`video_maker.py` writes and renders it: screen
recordings and graphics, no realistic synthetic people), uploads it to YouTube as a public Short
(category Science & Technology, not made for kids), and logs it in `shorts-log.jsonl` on the
`social-data` branch. One Short a day at most. The video itself is never committed.

**TikTok:** the same video and a caption are kept as the run's `short` artifact for 14 days, and
the bot opens an issue "TikTok video ready <date>" that @mentions you (so you get an email) with the
caption and a link to the run. Download, unzip, post `short.mp4` in TikTok with the caption: about 30
seconds.

**Alerts:** each run checks the last 7 days of Shorts and opens one "Engagement: Short ..." issue per
video once it reaches 1,000 views, 50 likes or 5 comments.

- **Test it:** Actions > "Social: YouTube Short" > Run workflow (the "Only render" box is ticked by
  default): the video lands in the run's artifacts, nothing is uploaded and no issue is opened.
- **Pause it:** repo variable `SOCIAL_SHORTS` = `off` (or `SOCIAL_AUTOPOST` = `off` for all posting).
- Without the `YT_*` secrets it still makes the video and the TikTok issue, and skips YouTube.

### One-time setup

1. **Channel:** signed in to the Google account that will own it, open YouTube > your profile
   picture > Create a channel (use a brand name such as Hush, not a personal name).
2. **Google Cloud project:** console.cloud.google.com > project picker > New project (e.g. `hush-shorts`).
3. **API:** APIs & Services > Library > "YouTube Data API v3" > Enable.
4. **Google Auth Platform** (left menu, or search "Google Auth Platform"; click Get started if asked):
   - **Branding:** app name (Hush), support email, developer contact email. Save.
   - **Audience:** User type **External**. Then, under Publishing status, click **Publish app** so it
     says **In production**. (In "Testing", Google refresh tokens die after 7 days and uploads stop.)
     You don't need Google's verification for your own channel; you will just see a "Google hasn't
     verified this app" screen once: click Advanced > Go to ... (unsafe) to continue.
   - **Clients:** Create client > Application type **Web application** > under Authorised redirect
     URIs add `https://developers.google.com/oauthplayground` > Create. Copy the Client ID and
     Client secret (the secret is only shown in full once; download the JSON to be safe).
5. **Refresh token:** open https://developers.google.com/oauthplayground, click the gear (top right),
   tick **Use your own OAuth credentials**, paste the Client ID and Client secret. In "Input your own
   scopes" paste
   `https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly`,
   click **Authorize APIs**, sign in as the channel's account and pick the Hush channel, allow. Then
   click **Exchange authorization code for tokens** and copy the **Refresh token**.
6. **Secrets** (repo Settings > Secrets and variables > Actions > New repository secret):
   `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`. This token doesn't change on use, so
   it stays valid unless you revoke it or it goes unused for 6 months.

Quota: an upload uses the separate "Video Uploads" quota (100 a day by default) and the stats check
1 unit of the normal 10,000 a day, so one Short a day is well inside the free limits.
