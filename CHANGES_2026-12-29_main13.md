# Changes on 29 December 2026 (main_13)

Built on main_12. These are the parts of the plan that were still missing, plus one bug found while testing.

## Bug fix: watching videos could lock everyone out

- `GET /assets/{id}/download` held a database connection for as long as a video was streaming. With about 15 players open (a few people, or one person with several tabs), every other request failed, including sign-in. The connection is now released before streaming starts.
- Checked on a running server: with 40 videos streaming at once, other requests still answered immediately. Before the fix, 16 streams made sign-in fail after 30 seconds.
- Test: `test_upload_validation_signed_access_and_deletion` now checks that no connection is held while a file streams.

## 1. Severity rules for every video type

- All 14 video types now map to a severity column. Before, 7 types (trailer, D2C commercial, corporate/B2B, education/training, documentary/testimonial, vertical episodic fiction, recruitment/real estate) kept the AI's own severity.
- The added mappings are listed in a comment in `backend/app/services/finding_severity.py`, for the creative lead to change.

## 2. AI-drafted regeneration prompt ("Draft with AI")

- New `POST /findings/{finding_id}/regeneration/draft`, for admins and creative directors only.
- It sends the finding and up to 3 frames from it to the AI, plus the original prompt if one is pasted in. It returns an editable prompt, an "avoid" list and a "keep unchanged" list.
- Nothing is saved until a person chooses **Save prompt**. The audit log records that a draft was made, but not the prompt text.
- Each draft is capped by `AI_DRAFT_COST_LIMIT_USD` (default $0.10) and added to the review job's cost. It will not run without pricing or a Gemini key.

## 3. AI-drafted film continuity record ("Draft start and end from frames")

- New `POST /projects/{project_id}/film-scenes/{scene_id}/continuity/draft`.
- It needs written film consent; without it, nothing is sent to the AI. It also needs saved scene times.
- It uses one frame near each end of the scene, fills both continuity boxes, and lists anything it is unsure of. Nothing is saved automatically.

## 4. The last two pilot pass marks

- **Run-to-run steadiness** is now a pass mark: 80% agreement, needing at least 3 complete runs of every video (`--runs 3`).
- **`good_vs_bad_ranking`** checks whether videos with better real posted results got higher creative scores. Pairs are compared within the same account. It needs 10 or more pairs and a 60% mark. It decides only whether the creative score is shown to clients; it is never a release gate.

## Settings

- `AI_DRAFT_COST_LIMIT_USD` (default 0.10) has been added to `backend/.env.example` and `docker-compose.yml`.

## Not verified

- No live Gemini call, real Seedance regeneration, real film footage or real pilot set has been run.
- The browser check covered the regeneration draft panel and its "Gemini is not configured" message. The film draft button was checked through API tests only.
