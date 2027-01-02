import assert from "node:assert/strict";
import test from "node:test";
import {
  allTags,
  rangeLabel,
  riskRanges,
  canManageInsights,
  canManageResults,
  diversityLabel,
  formatCost,
  percent,
  riskChartPoints,
  severityLabel,
  splitList,
  verdictLabel,
} from "./insights-format.ts";

test("roles that can manage insights and results", () => {
  assert.equal(canManageInsights("producer"), true);
  assert.equal(canManageInsights("marketer"), true);
  assert.equal(canManageInsights("editor"), false);
  assert.equal(canManageInsights(null), false);
  assert.equal(canManageResults("marketer"), true);
  assert.equal(canManageResults("producer"), false);
});

test("plain labels", () => {
  assert.equal(verdictLabel("run"), "Run");
  assert.equal(verdictLabel("not_enough_data"), "Not enough results yet");
  assert.equal(diversityLabel("low"), "Many look-alikes");
  assert.equal(severityLabel("must_fix"), "Must fix");
  assert.equal(severityLabel("pass"), "OK");
  assert.equal(percent(0.456), "46%");
  assert.equal(percent(0.456, 1), "45.6%");
  assert.equal(percent(null), "—");
  assert.equal(formatCost(0), "no charge");
  assert.equal(formatCost(4000), "under $0.01");
  assert.equal(formatCost(123000), "$0.12");
});

test("lists and tags", () => {
  assert.deepEqual(splitList("Acme, Acme Pro\nAcme,  "), ["Acme", "Acme Pro"]);
  const tags = allTags({ measured_tags: { format: ["9:16 vertical"] }, ai_tags: { persona: ["student"] } });
  assert.deepEqual(tags.map((tag) => [tag.key, tag.ai]), [["persona:student", true], ["format:9:16 vertical", false]]);
});

test("risk chart points scale to the chart", () => {
  const curve = {
    duration_seconds: 10,
    max_risk: 3,
    seconds: [{ second: 0, risk: 3 }, { second: 9, risk: 0 }],
    retention: [{ seconds: 0, share: 1 }, { seconds: 10, share: 0.5 }],
  };
  const points = riskChartPoints(curve, 100, 50);
  assert.equal(points.risk, "5.0,0.0 95.0,50.0");
  assert.equal(points.retention, "0.0,0.0 100.0,25.0");
  assert.deepEqual(riskChartPoints({ seconds: [], retention: [] }, 100, 50), { risk: "", retention: "" });
});

test("riskRanges joins back-to-back seconds with the same reasons", () => {
  const seconds = [0, 1, 2, 3].map((second) => ({ second, risk: 1.5, reasons: ["frozen picture"] }))
    .concat([{ second: 4, risk: 0, reasons: [] }, { second: 6, risk: 1, reasons: ["hand artifact"] }]);
  const ranges = riskRanges(seconds);
  assert.equal(ranges.length, 2);
  assert.deepEqual([ranges[0].start, ranges[0].end], [0, 4]);
  assert.equal(rangeLabel(ranges[0]), "0–4s");
  assert.equal(rangeLabel(ranges[1]), "6s");
});
