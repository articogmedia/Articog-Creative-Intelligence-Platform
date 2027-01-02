import assert from "node:assert/strict";
import test from "node:test";
import { abcdStatusLabel, abcdSummaryLine, parseAbcdChecklist } from "./abcd.ts";

const row = (feature_id, group, status, extra = {}) => ({
  feature_id,
  group,
  group_label: group[0].toUpperCase() + group.slice(1),
  label: feature_id,
  question: "q",
  method: "ai",
  status,
  message: "m",
  evidence_seconds: null,
  ...extra,
});

test("parses rows, keeps ABCD group order and counts statuses", () => {
  const checklist = parseAbcdChecklist({
    features: [
      row("d_visual_cta", "direct", "fail"),
      row("a_has_audio", "attract", "pass", { method: "measured", evidence_seconds: 0.5 }),
      row("b_brand_mention", "brand", "not_verified"),
      row("shorts_video_format", "shorts", "pass"),
      { feature_id: "broken" },
    ],
    feature_summary: { met_share: 0.667 },
    feature_source: "Adapted from ABCDs Detector",
  });
  assert.ok(checklist);
  assert.deepEqual(checklist.groups.map((group) => group.group), ["attract", "brand", "direct", "shorts"]);
  assert.equal(checklist.total, 4);
  assert.equal(checklist.met, 2);
  assert.equal(checklist.missed, 1);
  assert.equal(checklist.notVerified, 1);
  assert.equal(checklist.metShare, 0.667);
  assert.equal(checklist.rows.find((r) => r.featureId === "a_has_audio").evidenceSeconds, 0.5);
  assert.equal(abcdSummaryLine(checklist), "2 of 4 present · 1 missing · 1 not verified");
});

test("returns null when there is no checklist", () => {
  assert.equal(parseAbcdChecklist({}), null);
  assert.equal(parseAbcdChecklist({ features: [] }), null);
  assert.equal(parseAbcdChecklist(null), null);
});

test("status labels are plain words", () => {
  assert.equal(abcdStatusLabel("pass"), "Yes");
  assert.equal(abcdStatusLabel("fail"), "No");
  assert.equal(abcdStatusLabel("not_verified"), "Not verified");
});
