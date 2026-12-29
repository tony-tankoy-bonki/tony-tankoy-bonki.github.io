# Website regression checks

| Date | What went wrong | Check |
| --- | --- | --- |
| 2026-12-28 | Tabs opened before launch kept showing pre-order wording after midnight in Dublin. | `node --test Tests/launch.test.js` covers an open tab, a restored page and a fresh visit. |
| 28 Dec 2026 | Shorts kept the beta end card after launch. Use the same Irish date for the prompt, video and description. | social/tests/test_shorts.py, test_end_card_matches_irish_launch_in_draft_and_render |
| 29 Dec 2026 | On computers, "Follow Hush" and the line under the pre-order button sat off centre on the home pages. | `main > a.btn` and `.intro p.note` in Hush/home.css; compare centres at 1280 px |
