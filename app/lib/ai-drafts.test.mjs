import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const apiSource = readFileSync(new URL("./api.ts", import.meta.url), "utf8");
const reportSource = readFileSync(new URL("../components/ReviewReport.tsx", import.meta.url), "utf8");
const filmSource = readFileSync(new URL("../components/FilmReviewPanel.tsx", import.meta.url), "utf8");

function functionBody(name) {
  const match = apiSource.match(new RegExp(`export function ${name}\\([\\s\\S]*?\\n}\\n`));
  assert.ok(match, `${name} is exported from api.ts`);
  return match[0];
}

test("AI draft requests are POSTs that are unavailable in demo mode", () => {
  const regeneration = functionBody("draftFindingRegeneration");
  assert.match(regeneration, /if \(isDemoMode\(\)\) return demoUnavailable\(\);/);
  assert.match(regeneration, /\/findings\/\$\{encodeURIComponent\(findingId\)\}\/regeneration\/draft`, "POST"/);

  const continuity = functionBody("draftFilmSceneContinuity");
  assert.match(continuity, /if \(isDemoMode\(\)\) return demoUnavailable\(\);/);
  assert.match(continuity, /\/film-scenes\/\$\{encodeURIComponent\(sceneId\)\}\/continuity\/draft`,\s*"POST"/);
});

test("drafts fill the editable fields but are saved only by the existing save actions", () => {
  const draftHandler = reportSource.match(/async function requestRegenerationDraft[\s\S]*?\n  }\n/)?.[0] ?? "";
  assert.ok(draftHandler, "requestRegenerationDraft exists");
  assert.doesNotMatch(draftHandler, /updateFindingRegeneration|saveFindingRegeneration/);
  assert.match(draftHandler, /not saved yet/);

  const continuityHandler = filmSource.match(/async function draftContinuity[\s\S]*?\n  }\n/)?.[0] ?? "";
  assert.ok(continuityHandler, "draftContinuity exists");
  assert.doesNotMatch(continuityHandler, /saveFilmScene/);
  assert.match(continuityHandler, /not saved yet/);
});

test("draft costs are shown in dollars, with tiny amounts labelled", () => {
  const body = functionBody("formatDraftCost");
  const formatDraftCost = new Function(
    "costMicros",
    body
      .replace(/^export function formatDraftCost\(costMicros: number\): string \{/, "")
      .replace(/\n}\n$/, ""),
  );
  assert.equal(formatDraftCost(0), "$0.00");
  assert.equal(formatDraftCost(180), "under $0.01");
  assert.equal(formatDraftCost(42_000), "$0.04");
});
