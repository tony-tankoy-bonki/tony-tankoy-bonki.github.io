# Hush social auto-poster

GitHub Actions asks Claude for one post a day, checks it against the rules in `brand.md`, and
posts it to X (@HushCalmSocial) and Bluesky at different times:

- **X:** every day at 14:00 UTC.
- **Bluesky:** 19:00 UTC Monday to Friday, 17:00 UTC Saturday and Sunday.

The day's draft (an X version and a Bluesky version) is written by whichever run comes first and
saved as `today-draft.json` on the `social-data` branch; the later run reuses it. Each day has one
line in `log.jsonl`, updated when the second platform posts. TikTok and Reddit stay manual.

**What it writes each weekday (UTC):** Mon build in public, Tue an opinion on attention (no link),
Wed a demo of the "You're all caught up" screen with the beta link, Thu a decision or mistake and
the lesson, Fri a real question to the audience, Sat behind the scenes, Sun a small honest story.

**Links:** at most 3 beta links a week on each platform (rolling 7 days; Wednesday always gets
one). X shows link posts to fewer people, so the X post never has a link: the bot replies to its
own post with "Free beta on TestFlight: <link>". Bluesky has the link in the post.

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

Safety checks before anything posts: no "Reels", no private names (from the `SOCIAL_BANNED_WORDS` secret), no tagging accounts, Instagram named at
most once, no claims about ads or Meta, no em dashes, AI buzzwords or engagement bait, only the beta
link allowed and never in the X post, link limits per week, hashtags (X none or one; Bluesky one or two
from #buildinpublic #indiedev #iosdev #DigitalMinimalism #ScreenTime #NoSurf), length limits, not too
similar to the last 20 posts, one post a day per platform at most. A draft that fails is
rewritten up to 3 times, then the day is skipped.

Costs: Claude about 4 cents a day. X charges $0.015 a post, or $0.20 if it has a link; the link reply
goes out at most 3 times a week, so X costs roughly $0.70 a week. Bluesky is free.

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
