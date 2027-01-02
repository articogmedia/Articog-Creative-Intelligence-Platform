# Changes on 29 December 2026 (main_14)

Built on main_13. See `CHANGES_2026-12-29_main13.md` for the earlier changes made the same day.

## 1. Google's detailed YouTube ABCD checklist

- 11 items for every YouTube ad, plus 18 more for Shorts (29 in total). They are adapted from Google's ABCDs Detector, which is Apache-2.0 licensed. Only the criteria were adapted, not the code; the notice is in `NOTICE`.
- **Measured locally (seven items):** sound, on-screen text, text matching what is said, brand name on screen before 5 seconds, brand name said aloud, and 9:16 format for Shorts.
- **Answered by the AI:** everything else, inside the same single AI call the YouTube check already made, so there is no extra cost per review. The AI may also confirm a measured item the measurement could not answer, such as a logo with no text in it.
- Missing evidence is shown as "Not verified", never as "No".
- The report shows the checklist folded under the four ABCD letters, with a count of items present, missing and not verified. Each item has a button that jumps the video to its evidence frame.

## 2. Hindi and Telugu: romanised text and brand matching

- Whisper writes Hindi and Telugu speech in the native script. The brand check compared that with an English-letter brand name, so a Hindi or Telugu ad that did say the brand was reported as not saying it. Brand matching now works in either script.
- Transcripts and on-screen text in Hindi or Telugu now get a "Reads as" line in everyday Latin spelling for reviewers. It updates when a reviewer corrects the text.

## 3. Moving the storage folder no longer breaks videos

- The database used to store each video's full folder path, so moving the storage folder (a new server, or a Docker volume mounted somewhere else) made every old video unplayable. New files are stored relative to the storage folder. Old paths still work and are found again if the folder has moved. Paths that point outside the folder are still refused.

## 4. Screen fixes from a page-by-page check at 1280 px and 390 px

- Every check now has a readable name, for example "YouTube ABCD" instead of "Youtube abcd" and "Lip sync" instead of "Speech lip sync".
- "Evidence class A/B" is replaced with "Measured" or "AI judgement".
- Button icons ("+ New review", "View all ›") sit beside their text instead of on a line above it.
- All text boxes have a border and background, like other inputs. Before, several boxes in the film panel and the AI draft panel were invisible until you clicked in them.
- Buttons in a row are spaced apart (for example Discuss and Fix in the continuity record).
- The delivery profiles table becomes cards on phones instead of cutting its text off.
- Objective names and genre names start with a capital letter.
- When Gemini is not set up, the report says so ("API key or model prices missing") instead of "paid-call usage could not be verified".

## Tests

- New test files: `test_abcd_features.py` (14), `test_transliteration.py` (5), `test_storage_keys.py` (4), and `app/reviews/abcd.test.mjs` (3).
