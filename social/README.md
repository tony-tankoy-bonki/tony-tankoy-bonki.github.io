# Hush social auto-poster

GitHub Actions asks Claude for one post a day, checks it against the rules in `brand.md`, and
posts it to X (@HushCalmSocial) and Bluesky at different times:

- **X:** every day at 14:00 UTC.
- **Bluesky:** 19:00 UTC Monday to Friday, 17:00 UTC Saturday and Sunday.

The day's draft (an X version and a Bluesky version) is written by whichever run comes first and
saved as `today-draft.json` on the `social-data` branch; the later run reuses it. Each day has one
line in `log.jsonl`, updated when the second platform posts. TikTok and Reddit stay manual.

**What it writes each weekday (UTC):** Mon build in public, Tue an opinion on attention (no beta link),
Wed a demo of the "You're all caught up" screen with the beta link, Thu a decision or mistake and
the lesson, Fri a real question to the audience, Sat behind the scenes, Sun a small honest story.

**Links:** every daily and countdown post carries the App Store link
(https://apps.apple.com/app/id6849283144): "Pre-order ..., coming 9 January" until 8 Jan, then
"out now, free on the App Store" from 9 Jan (Dublin date). Override the link with the variable
`HUSH_PREORDER_URL` (or env `HUSH_APP_STORE_URL`); turn it off with the variable `SOCIAL_APP_LINK` =
`off`. The beta link keeps its cap: at most 3 a week on each platform (rolling 7 days; Wednesday
always gets one). X shows link posts to fewer people, so the X post never has a link: the bot
replies to its own post with the App Store line (plus "Free beta on TestFlight: <link>" when the
post has the beta link). Bluesky has the links in the post. Shorts get the App Store line in the
YouTube description and the TikTok caption. Outreach and engage replies stay link-free.

It lives in this public website repo because public repos run GitHub Actions for free; the app
repo is private. Secrets stay secret either way (forks and pull requests never see them).

- **Change what it writes:** edit `brand.md` (voice, facts it may claim, banned words, themes).
- **Screenshots it may attach:** `assets/` + `assets.json` (all cleaned: no real account names, no Instagram logo).
- **Pause it:** repo Settings > Secrets and variables > Actions > Variables > add `SOCIAL_AUTOPOST` = `off`.
  It keeps drafting (see the run summary) but posts nothing. Delete the variable to restart.
- **Test it:** Actions > "Social: daily post" > Run workflow (the "Only draft" box is ticked by default;
  pick both, x or bluesky).
- **Preview the week:** Run workflow with "Draft the next 7 days" ticked. It posts nothing and
  writes `preview.md` (date, theme, X and Bluesky text, image, link or not) to the `social-data`
  branch. Locally: `python social/autopost.py --preview 7`.
- **What was posted:** `log.jsonl` on the `social-data` branch, plus links in each run's summary.
- **How Bluesky posts are doing:** Actions > "Social: Bluesky metrics" > Run workflow. It prints
  likes, reposts, replies and quotes for every post and reply, averages by kind, media, hashtag,
  hour and length, and the follower count, to the run summary (`social/bsky_metrics.py`).
- **Hush updates reach the posts:** every drafting run reads the private app repo with
  `HUSH_READ_TOKEN` (merged pull requests and the App Store "What's New" text), keeps a short
  filtered list in `hush-updates.json` on `social-data` (reused if the repo can't be read), and
  gives it to the drafter (`social/hush_updates.py`). What a post may claim about a version comes
  only from "Versions" in `brand.md`: update that list when Apple approves or releases a version.
- **Launch countdown** ("Social: launch countdown", `autopost.py --countdown`): a second, short post
  each day from 23 Dec 2026 to 8 Jan 2027 (Dublin dates), X ~09:37 UTC and Bluesky ~11:37 UTC, one
  backup each. Logged as `countdown_x_url` / `countdown_bluesky_url` in the day's entry, so each
  slot posts once. It writes the day's main draft early (the main runs reuse it) so the two don't
  repeat. Every countdown post carries the App Store pre-order link (X gets it as a reply). Pause:
  variable `SOCIAL_COUNTDOWN` = `off`. It stops by itself after 8 Jan.

Safety checks before anything posts: no "Reels", no private names (from the `SOCIAL_BANNED_WORDS` secret), no tagging accounts, Instagram named at
most once, no claims about ads or Meta, no em dashes, AI buzzwords or engagement bait, only the beta
link allowed and never in the X post, link limits per week, hashtags (X none or one; Bluesky one or two
from #buildinpublic #indiedev #iosdev #DigitalMinimalism #ScreenTime #NoSurf), length limits, not too
similar to the last 20 posts, one post a day per platform at most. A draft that fails is
rewritten up to 3 times, then the day is skipped.

Costs: Claude about 4 cents a day. X charges $0.015 a post, or $0.20 if it has a link; the link reply
goes out at most 3 times a week, so X costs roughly $0.70 a week. Bluesky is free.

## Outreach (getting the new accounts seen)

Three times a day (09:41, 13:41, 20:41 UTC), "Social: outreach" (`outreach.py`) looks for popular
posts from the last 24 hours on Bluesky and X about screen time, doomscrolling, digital minimalism,
phone habits, social media breaks and new year phone resolutions, and drafts a short, useful reply
to the best few (in the voice of `outreach.md` + `brand.md`).

- **Nothing is posted without you.** Drafts go into the issues "X replies to approve" and
  "Bluesky replies to approve", with the original post's link, author, followers and likes. React
  👍 to post one, 👎 to drop it; they expire after 2 days. Unsolicited automated replies are spam
  under both X's automation rules and Bluesky's guidelines, so this never changes.
- **Caps:** 5 drafts per platform a day. Hush is named in at most 1 of every 4 drafts, never with a
  link. Authors get at most one draft per 14 days.
- **Skips:** opted-out people (the reply bot's do-not-reply list), our own posts, bots, brands, and
  anything about politics, grief, health crises, kids or Meta/Instagram.
- **X cost:** one search a day of 10 posts and their authors: at most about $0.15 (X charges $0.005
  a post and $0.010 a user read). Logged per day in `outreach-state.json` on `social-data`.
- **Bluesky likes and follows:** up to 15 likes and 5 follows a day of real people posting on the
  topic, only if you set the variable `SOCIAL_OUTREACH_AUTO_ENGAGE` = `on`. It is off by default
  because Bluesky's developer guidelines count automated likes and follows as spam; while off, the
  run summary lists the posts and people worth a like or follow by hand. Never on X (its rules
  forbid automated likes and aggressive following).
- **Pause it:** variable `SOCIAL_OUTREACH` = `off`. `SOCIAL_AUTOPOST`/`SOCIAL_REPLIES` = `off` keep it
  drafting but approved replies wait.
- **Test it:** Actions > "Social: outreach" > Run workflow ("Only draft" is ticked by default).

## Posting a video by hand (X and Bluesky)

Actions > "Social: post a video" > Run workflow. Fill in the X text (no links), the Bluesky
text (may carry the App Store link) and, optionally, an X reply (the place for the link on X).
It starts as a dry run (checks the texts and the video, posts nothing); untick "dry run" to post.
`social/post_video.py` uploads the video (default `social/media/launch-video.mp4`) with alt
text, and logs `video_x_url` / `video_bluesky_url` in today's entry on social-data, so running
it again the same day skips any platform that already has it.

## One-time setup (repo Settings > Secrets and variables > Actions > New repository secret)

| Secret | Where to get it |
|---|---|
| `ANTHROPIC_API_KEY` | console.anthropic.com > API keys > Create key. Add $5 of credit under Billing. |
| `BSKY_HANDLE` | The Hush Bluesky handle, e.g. `hushcalm.bsky.social` |
| `BSKY_APP_PASSWORD` | Bluesky app > Settings > Privacy and security > App passwords > Add. Not the real password. |
| `X_CLIENT_ID`, `X_CLIENT_SECRET` | See below |
| `SOCIAL_BANNED_WORDS` | Comma-separated names that must never be posted (personal accounts). |

**X:** signed in as @HushCalmSocial, go to console.x.com, accept the developer agreement, buy $5 of
credits, create an app. In its User authentication settings: OAuth 2.0 on, app type
"Web App, Automated App or Bot", permissions Read and write, callback URL
`http://127.0.0.1:8080/callback`, website `https://tony-tankoy-bonki.github.io/Hush/`. Copy the
OAuth 2.0 Client ID and Client Secret into the two secrets. Then, on the app's Keys and tokens page, under "Access Token", generate an access token and
refresh token for @HushCalmSocial and save the **refresh token** as the secret `X_REFRESH_TOKEN`
(the access token isn't needed). The first post uses it; after that the job keeps its own
updated copy, encrypted, on the social-data branch.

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
