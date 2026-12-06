# Web development showcase

Codex-assisted research sample, manually curated during development.

On 2026-12-06 we searched for first-person ChatGPT game builds, Show HN Claude Code web apps and published Claude, Codex and Gemini HTML-tool development logs. We followed author links to public pages, GitHub files and conversations. We reviewed nine shortlisted projects, not every search hit. Six met the criteria: a specific web application, dated first-person attribution to an in-scope tool, and a linked implementation or demo. Three versions of one converter count once. Project dates are account publication dates, not today's deployment or model availability.

### Rejection log

| Candidate | Reason |
|---|---|
| [Pancaik](https://news.ycombinator.com/item?id=34897641) | A builder for other people's apps; the post does not document AI implementing the builder. |
| [Marvin](https://news.ycombinator.com/item?id=35496558) | Terminal chat interface, not web development; GPT powers the bots. |
| [Missile Command](https://missile-command-game.centminmod.com/) | The [author's account](https://news.ycombinator.com/item?id=43608377) describes Gemini and Claude, but the game's own credits also name out-of-scope assistants. Excluded rather than omit contributors. |

### Reading the evidence

Short source extracts are retained separately in [sources](sources/extracts.json); [reviewed.json](reviewed.json) contains interpretations. “Deployed demo” means publicly shared at publication, not a service guarantee. Four projects come from one developer; these are convenience examples, not independent trials or company rankings. Missing URLs mean none identified in reviewed material. No external app was run or visually tested. No logins or form submissions. Only link reachability was checked, with one anonymous HEAD per distinct reviewed URL, a five-second timeout and no redirect following.

Run `python scripts/build_showcase.py` for offline rendering; add `--check-links` to refresh the HTTP observations. The earlier collector and normalizer now write separate Step 1 and Step 2 previews. This manual research does not establish that automated workers can perform the same review.
