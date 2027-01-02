# Changes on 29 December 2026 (main_15)

Built on main_14. This release adds the **Creative intelligence** part of the platform: a new navigation group (Library, Ad sets, Script check, Brand kits, Connections) and a new **Insights** tab on every review.

Live LLM integration is deliberately left for last, as agreed. Every AI step below is optional, goes through the existing AI provider and the `AI_DRAFT_COST_LIMIT_USD` cap, is recorded in the audit log, and has been tested with fakes only. With no AI key set, everything else works.

## 1. Creative library

- Every finished review (not Delivery QC) is added to the library automatically, once, at the end of the review. A failure here never fails the review.
- Measured tags, from the review's own results: format, length, pace, speech, on-screen text and sound.
- A local visual fingerprint: 9 frames, each with a 64-bit difference hash and a 64-bin colour histogram. Blank frames are skipped so two unrelated videos with black frames do not look alike.
- Optional AI tags in 8 dimensions (hook type, persona, setting, angle, offer, style, CTA type, mood), one capped call per ad, only when someone presses **Add AI tags**. Unknown values are left empty, never guessed.
- Competitor ads: upload a video with the brand name and an https source link. They live in one hidden project per workspace, are not in the project list or the dashboard totals, and can be removed.
- Search, source and video-type filters, facet counts, and ordering by newest or best results.
- **What works for you**: tags that separate a client's best posted ads from the weakest. It needs at least 8 ads with results on the same metric.
- **Ask your library**: questions are turned into local filters. A metric named in the question (hook rate, hold rate, ThruPlays, CTR, retention) decides the ranking. If the question names something only AI tags can filter (for example "offer") and no ad has those tags yet, the answer says so instead of silently ignoring it. An AI-written answer is optional and capped.

## 2. Ad-set diversity

- Select ads in the library, save them as an ad set, and check the set before launch.
- Look-alike groups (similarity of 75% or more: the look and the content tags count half each, or the look alone until both ads have AI tags), the number of distinct ideas, variety per tag, warnings and suggestions.
- Clearly labelled as Articog's own estimate. Meta does not publish how it groups ads.

## 3. Results connectors

- Link a posted Meta ad or YouTube video to a project version (consent required) and press **Sync**. Results become normal outcome records, the same as a CSV import.
- Meta: impressions, 3-second plays, ThruPlays, 25–100% plays, link clicks, spend. YouTube: views, average percentage viewed and the audience-retention curve.
- Tokens are read from the environment only (`META_ACCESS_TOKEN`, `YOUTUBE_OAUTH_*`) and never stored or logged. **Connections** shows whether each one is set up.
- Not tried against live accounts; tested with fixtures in the platforms' response formats.

## 4. Run / Refine / Hold

- The Insights tab compares a review with the same client's posted ads (at least 8 scored on the same metric) and shows Run, Refine or Hold with reasons, confidence and the nearest winners.
- An open must-fix problem always gives Hold. It is a comparison with past winners, not a prediction of spend or return.

## 5. Script check before generating

- Paste a script: hook in the first 4 seconds (must-fix for Meta ads, Reels and UGC), story-format openings, brand in the first 5 seconds, next step, claims that need proof, required disclaimers, banned terms, length and speaking pace, and Hindi or Telugu script.
- `[0-3s]` style timestamps, VO and SUPER lines are understood. A brand kit can be applied. AI notes are optional and capped.

## 6. Brand kits and brand score

- Per client: names, colours, required disclaimers, banned terms, approved claims and tone notes. Each project can use one kit.
- The Insights tab scores the video against it: name on screen and said, colour presence in sampled frames, disclaimers, banned terms and unapproved claims.

## 7. AI-video checks, artifact labels and the India AI label

- Brightness flicker inside a shot (FFmpeg) and on-screen text that changes between frames (OCR), skipping real cuts.
- Reviewers can label AI-shot findings in 13 categories. Labels export as JSONL for a future Articog detector.
- When a video is marked as containing AI-generated content, sampled frames are checked for a visible AI label (India IT Rules). This is a check of what is on screen, not legal advice.

## 8. Second-by-second risk chart

- Risk per second from black, frozen or silent stretches, attention notes, findings, static stretches and a weak hook. Back-to-back seconds with the same reason are listed as one range.
- Real retention is drawn over it once results are synced.

## 9. Fix-and-recheck loop for AI shots

- **Re-prompt pack**: every AI-shot finding with a saved prompt, as a text download for Seedance or another tool.
- Optional send to `GENERATION_WEBHOOK_URL` (https only, or localhost for testing), signed with HMAC-SHA256 in `X-Articog-Signature`.
- After regenerating, upload the new version and run a review; the Versions tab shows which findings were fixed.

## 10. Version families

- Check a master against its cutdowns, formats and language versions: format, length, brand, end card, required disclaimers, loudness (within 1 LU of the master), language and look.

## Database

- New migration `5d2e8f1a9c37` adds 7 tables: creative profiles, creative sets, brand kits, project brand kits, ad-platform links, version families and artifact labels. It only creates tables. Run `python -m app.db.init_db` as usual.

## Permissions

- New permission `insights.manage` for admin, producer, creative director and marketer. Linking ads and syncing results use the existing results-write permission (admin and marketer). Editor, QC lead and legal reviewer can see but not change. The client role cannot reach any of the new screens or routes, and the Insights tab is hidden for it.
- Every change made through the new routes writes an audit-log entry.

## Settings

- `META_ACCESS_TOKEN`, `META_GRAPH_API_VERSION` (default `v27.0`), `YOUTUBE_OAUTH_CLIENT_ID`, `YOUTUBE_OAUTH_CLIENT_SECRET`, `YOUTUBE_OAUTH_REFRESH_TOKEN`, `GENERATION_WEBHOOK_URL`, `GENERATION_WEBHOOK_SECRET`. All optional. They are in `backend/.env.example` and `docker-compose.yml`.

## Tests and checks

- New test files: `backend/tests/test_intelligence.py` (32), `backend/tests/test_intelligence_api.py` (6, including audit entries) and `app/lib/insights-format.test.mjs` (5).
- Full backend suite: 335 passed. Frontend: type check, lint and 23 unit tests pass; production build compiles.
- The new screens were checked at 1280 px and 390 px with 13 generated vertical ads, results, a brand kit, an ad set, a version family and a competitor ad: no overflow and no console errors.

## Not verified

- Live LLM calls for the new AI steps (left for last, as agreed).
- Live Meta and YouTube syncs and a live webhook.
- The verdict, patterns and look-alike threshold on real client results.
