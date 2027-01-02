import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  STAGE_PAGES,
  canCalibrate,
  canDirect,
  canManageBenchmark,
  canManageTasks,
  canSeeTeam,
  canSubmitCreative,
  changeText,
  costText,
  formatSeconds,
  isValidRating,
  regionStyle,
  scoreBarWidth,
  scoreText,
  scoreTone,
  stageStatusLabel,
} from "./studio-format.ts";

test("scores show one decimal and a dash when missing", () => {
  assert.equal(scoreText(8.25), "8.3");
  assert.equal(scoreText(null), "–");
  assert.equal(scoreText(undefined), "–");
});

test("score tone follows the benchmark", () => {
  assert.equal(scoreTone(8.5, 8.5), "pass");
  assert.equal(scoreTone(8.0, 8.5), "warn");
  assert.equal(scoreTone(7.4, 8.5), "fail");
  assert.equal(scoreTone(9.1, 9.0), "pass");
  assert.equal(scoreTone(null), "none");
});

test("score bars stay between 0 and 100 per cent", () => {
  assert.equal(scoreBarWidth(8.5), 85);
  assert.equal(scoreBarWidth(12), 100);
  assert.equal(scoreBarWidth(-1), 0);
  assert.equal(scoreBarWidth(null), 0);
});

test("ratings run 0 to 10 in half points", () => {
  for (const ok of [0, 0.5, 7, 8.5, 10]) assert.equal(isValidRating(ok), true, String(ok));
  for (const bad of [-0.5, 10.5, 8.25, Number.NaN]) assert.equal(isValidRating(bad), false, String(bad));
});

test("times and changes read naturally", () => {
  assert.equal(formatSeconds(4.25), "4.3s");
  assert.equal(formatSeconds(75), "1:15.0");
  assert.equal(formatSeconds(null), "");
  assert.equal(changeText(1.5), "+1.5");
  assert.equal(changeText(-0.5), "-0.5");
  assert.equal(changeText(0), "no change");
  assert.equal(costText(null), "Set your rates");
  assert.equal(costText(3), "$3.00");
});

test("AI regions become clipped overlay boxes and bad boxes are dropped", () => {
  assert.deepEqual(regionStyle([0.1, 0.2, 0.3, 0.4]), { left: "10.00%", top: "20.00%", width: "30.00%", height: "40.00%" });
  assert.equal(regionStyle([0.9, 0.9, 0.5, 0.5]).width, "10.00%");
  assert.equal(regionStyle([0.1, 0.2, 0.3]), null);
  assert.equal(regionStyle([0.1, 1.2, 0.3, 0.1]), null);
});

test("stage labels and pages cover all seven stages", () => {
  assert.deepEqual(STAGE_PAGES.map((item) => item.stage), ["idea", "script", "character_sheet", "location_sheet", "prop_sheet", "image", "audio"]);
  assert.equal(stageStatusLabel("superseded"), "Replaced by a newer version");
  assert.equal(stageStatusLabel("some_new_state"), "some new state");
});

test("role helpers match the backend permissions", () => {
  const source = readFileSync(new URL("../../backend/app/core/permissions.py", import.meta.url), "utf8");
  const rolesWith = (permission) => {
    const roles = new Set(["admin"]);
    const parts = source.split(/\n\s*UserRole\.([A-Z_]+):/);
    for (let index = 1; index < parts.length; index += 2) {
      if (parts[index + 1].includes(`Permission.${permission},`)) roles.add(parts[index].toLowerCase());
    }
    return roles;
  };
  const check = (helper, permission) => {
    const backend = rolesWith(permission);
    for (const role of ["admin", "producer", "creative_director", "editor", "qc_lead", "legal_reviewer", "marketer", "client"]) {
      assert.equal(helper(role), backend.has(role), `${permission} for ${role}`);
    }
  };
  check(canSubmitCreative, "CREATIVE_SUBMIT");
  check(canManageTasks, "TASK_MANAGE");
  check(canManageBenchmark, "BENCHMARK_MANAGE");
  check(canSeeTeam, "TEAM_READ");
  check(canCalibrate, "CALIBRATION_MANAGE");
  assert.equal(canDirect("creative_director"), true);
  assert.equal(canDirect("producer"), false);
});

test("every studio call points at a real backend route", () => {
  const client = readFileSync(new URL("./studio.ts", import.meta.url), "utf8");
  const routes = ["studio.py", "production.py"]
    .map((file) => readFileSync(new URL(`../../backend/app/api/routes/${file}`, import.meta.url), "utf8"))
    .join("\n");
  const backend = [...routes.matchAll(/@router\.(get|post|put|patch|delete)\("([^"]+)"/g)].map(([, method, path]) => ({
    method: method.toUpperCase(),
    pattern: new RegExp(`^${path.replace(/\{[^}]+\}/g, "[^/]+")}$`),
  }));
  const calls = [...client.matchAll(/(?:apiRequest<[^>]*>|apiRequest)\(\s*[`"]([^`"]+)[`"],\s*"([A-Z]+)"/g)];
  const links = [...client.matchAll(/backendUrl\(\s*[`"]([^`"]+)[`"]/g)].map(([, path]) => [null, path, "GET"]);
  assert.ok(calls.length > 25, `found ${calls.length} calls`);
  for (const [, rawPath, method] of [...calls, ...links]) {
    const path = rawPath.split("?")[0].replace(/\$\{query\}$/, "").replace(/\$\{[^}]+\}/g, "x");
    assert.ok(backend.some((route) => route.method === method && route.pattern.test(path)), `${method} ${rawPath} has no backend route`);
  }
});

test("insight download links go through the API prefix", () => {
  const source = readFileSync(new URL("./insights.ts", import.meta.url), "utf8");
  for (const name of ["repromptPackTextUrl", "artifactDatasetUrl"]) {
    const line = source.split("\n").find((text) => text.includes(`export const ${name}`)) ?? "";
    assert.match(line, /\/api\/backend\/api\/v1\//, name);
  }
});
