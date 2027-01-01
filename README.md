# Hush website

Public pages for the Hush app, served at https://tony-tankoy-bonki.github.io/Hush/

- `Hush/privacy/` App Store privacy policy
- `Hush/support/` support page
- `Hush/demo/` interactive sample chats, feed and Supporter icon preview. To check visitor flows with Playwright, install its WebKit and Chromium browsers and run `node --test Tests/demo.browser.js`. The demo uses the example image assets in `social/video/assets/`. Check the photo framing if those screenshots change.
- `Hush/review/` App Review demo video
- `Hush/guides/` how-to pages for search; `sitemap.xml` and `robots.txt` list the pages (add new pages to the sitemap)
- `Hush/index.html` plus `es`, `pt-br`, `de`, `fr`, `it`: the home page in six languages (change all six together; shared look in `home.css`, launch-day wording in `launch.js`)
- `Hush/rules.json`, `Hush/limits.json` remote config the app downloads (keep these URLs stable)

The app code lives in a separate private repo.
