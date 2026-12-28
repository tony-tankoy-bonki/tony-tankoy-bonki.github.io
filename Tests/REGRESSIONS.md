# Website regression checks

| Date | What went wrong | Check |
| --- | --- | --- |
| 2026-12-28 | Tabs opened before launch kept showing pre-order wording after midnight in Dublin. | `node --test Tests/launch.test.js` covers an open tab, a restored page and a fresh visit. |
