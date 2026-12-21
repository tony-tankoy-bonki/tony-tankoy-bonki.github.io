# Hush social auto-poster

Every day at 17:00 UTC (5 PM Dublin in winter), GitHub Actions asks Claude for one post,
checks it against the rules in `brand.md`, and posts it to Bluesky and X (@HushCalmSocial).
TikTok and Reddit stay manual.

It lives in this public website repo because public repos run GitHub Actions for free; the app
repo is private. Secrets stay secret either way (forks and pull requests never see them).

- **Change what it writes:** edit `brand.md` (voice, facts it may claim, banned words, themes).
- **Screenshots it may attach:** `assets/` + `assets.json` (all cleaned: no real account names, no Instagram logo).
- **Pause it:** repo Settings > Secrets and variables > Actions > Variables > add `SOCIAL_AUTOPOST` = `off`.
  It keeps drafting (see the run summary) but posts nothing. Delete the variable to restart.
- **Test it:** Actions > "Social: daily post" > Run workflow (the "Only draft" box is ticked by default).
- **What was posted:** `log.jsonl` on the `social-data` branch, plus links in each run's summary.

Safety checks before anything posts: no "Reels", no private names (from the `SOCIAL_BANNED_WORDS` secret), no tagging accounts, Instagram named at
most once, no claims about ads or Meta, no em dashes or AI buzzwords, only the beta link allowed,
length limits, not too similar to the last 20 posts, one post a day at most. A draft that fails is
rewritten up to 3 times, then the day is skipped.

Costs: Claude about 4 cents a day. X charges $0.015 a post, or $0.20 if it has a link, so X gets the
beta link in at most 1 of every 4 posts (the bio has it). Bluesky is free.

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
