# Changes on 30 December 2026 (main_16)

Built on main_15. This release builds everything in the product audit except live LLM integration, which is still deliberately left for last. Every AI step goes through the existing provider and cost cap and has been tested with fakes only. A creative director can score every stage by hand until the live AI is switched on.

## 1. Articog benchmark (0-10 scoring)

- New version 3 rubrics for all 14 video types, including a new **TV Commercial** type: 12 to 15 weighted parameters each, rated 0 to 10 in half points. Each parameter states what is measured, what evidence is needed, what earns 0, 2, 4, 6, 8, 9 and 10, and common deductions. Some parameters are mandatory (for example the opening hook and product accuracy on Meta ads).
- The Meta ad rubric follows the audit's weights and keeps different weights per objective (leads, sales, app installs, awareness, retargeting).
- The backend calculates the score; the AI only rates. Ratings without evidence, or not-applicable without a reason, are rejected.
- Pass rules: overall score at or above the benchmark (8.5 by default), every applicable mandatory parameter at or above it, nothing unverified, no open must-fix finding or stop rule. Levels: exceptional, excellent, passed, below benchmark, major revision, rejected.
- **Quality benchmarks** page: default benchmark, per category, per client, and whether every parameter must pass. The mode starts as **advisory** (blockers shown, approval allowed). In **enforced** mode, stage approvals and video approvals are blocked below the benchmark.
- New reviews pin version 3. Old reviews keep the 0-4 version they were run with, and their scores do not change.

## 2. Reviews for every stage

New **Creative review** navigation: Ideas, Scripts, Character sheets, Location sheets, Props & products, Images, Videos and Audio & voiceovers. Each stage has its own rubric, checks that need no AI, an optional AI review, scoring by hand, versions with a comparison, a PDF report, and approve or reject.

- **Ideas:** brief completeness (12 items, with questions for the client), similarity to past work, AI production risks, and in the AI review three alternative directions.
- **Scripts:** the script check, a scene breakdown and shot list with AI risks per shot, and in the AI review alternative hooks and line edits that keep the original. Approving a script makes it the project's approved script for video reviews. Script check moved here as **Quick check**.
- **Character, location and prop sheets:** required views (for characters: front, side, back, three-quarter, face close-up, expressions), resolution, sharpness and colour consistency between views, with a prompt for each missing view.
- **Images:** resolution, sharpness, clipped highlights and shadows, aspect against the target format, ranking of variants, image-to-video readiness, prompt quality, and in the AI review boxes drawn on problem areas.
- **Audio and voiceovers:** loudness against online (-14 LUFS), EBU R128 (-23) or ATSC A/85 (-24) targets, true peak, loudness range and silences; with local Whisper, speaking pace and match with the approved script.
- Each project shows a pipeline strip from client brief to creative director approval.

## 3. Locked references and consistency

- Approving a sheet locks it as the project reference. Unlocking needs a reason and is recorded.
- Images and video shots are compared with locked references using a built-in visual matcher (colour, layout and edges). DINOv2 can be switched on with `CONSISTENCY_EMBEDDER=dinov2` and a local model path; if it cannot load, the built-in matcher is used and the result says so.
- Once locked references exist, video reviews use only them.
- The Insights tab of a review has **Check against locked references**, shot by shot.

## 4. Correction cards and revision tasks

- Every problem becomes a card: current and required score, the gap, why it matters, the correction, and the cheapest method that should work (edit, colour, crop, inpaint, regenerate a shot, and so on).
- Generation prompts are written for the chosen tool (Seedance, Kling, Veo, Sora, Runway, Flux or other), using the locked references and stating what must stay unchanged. Negative prompts only for tools that take them.
- **Revision tasks** page: create tasks from a review or stage, assign an owner and due date, copy the prompt, mark fixed, and verify against the new version (automatically, or by eye). An optional Slack message goes to the channel on assignment.
- Regeneration cost is estimated only from the rates the team enters on the benchmark page.

## 5. Team quality and calibration

- **Team quality:** first-pass approval, first and final scores, revisions, hours to fix and recurring problems per person, with training suggestions. Producers and creative directors see the team; everyone else sees their own. For coaching, not pay or ranking.
- **Calibration:** creative directors rate past reviews; the page shows where they disagree, lets them settle agreed ratings, and measures the AI against the agreed ratings once live AI results exist (targets: must-fix recall, critical precision, false alarms, agreement within one point). Includes a self-test of the approval rules and a promptfoo export.

## 6. Other audit items

- Brand kits record directions the client approved and rejected, and other preferences; AI reviews use them.
- PDF reports for videos and stages; review markers for DaVinci Resolve (EDL), Premiere Pro (XML) and CSV.
- Meta results add outbound clicks, leads, purchases and purchase value, so cost per click, cost per lead, cost per acquisition, conversion rate and ROAS are calculated and ranked correctly (lower cost is better).
- A daily results sync can be switched on with `RESULTS_SYNC_HOUR_UTC`.
- A generation record per AI asset (tool, prompt, seed, references), reading C2PA when the optional `c2pa` package is installed.
- New upload types: idea documents, script drafts, generated images and audio tracks, with file checks and size limits.

## 7. Fixes

- The main_15 **Download pack** and labelled-dataset download links in Insights returned "not found"; they now go through the API prefix. A test checks this.
- New role permissions: submit creative work (producer, creative director, editor), manage benchmarks (creative director), manage tasks and see the team (producer, creative director), calibration (creative director, QC lead). Admin has all of them. A frontend test checks the screens match the backend.

## Checks run

- Backend: full test suite passes, including 40 new tests for the benchmark, stages, consistency, corrections, tasks, team, calibration, exports and permissions.
- Frontend: type check, lint, 33 unit tests (including a check that every new screen calls a real backend route), production build, and `npm audit` with no vulnerabilities.
- Every new screen was opened at 1280 and 390 pixels wide with sample data: no horizontal overflow and no console errors.
- Migration `7b3c9d2e4f18` applied to a copy of the main_15 data.

## Not verified

- Live LLM integration (left for last, as agreed). Stage AI reviews are tested with fakes.
- The 8.5 benchmark, parameter weights and consistency thresholds are starting values. Calibrate them with creative directors on about 30 real pieces of work before switching to enforced mode.
- DINOv2 was not run on real weights (the model download is blocked here).
- Live Meta and YouTube accounts, Slack, and C2PA reading.
- The marker files have not been imported into DaVinci Resolve or Premiere Pro yet; try one before relying on them.
- Generation prompts have not been tried in Seedance, Kling, Veo, Sora, Runway or Flux.
