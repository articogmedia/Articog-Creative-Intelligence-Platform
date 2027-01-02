// Pure display helpers for the creative intelligence screens (no imports, unit-tested).

type Verdict = "run" | "refine" | "hold" | "not_enough_data" | "not_in_library";
type Rating = "high" | "medium" | "low" | "not_enough_ads";
type TagMap = Record<string, string[]>;
type Curve = {
  duration_seconds?: number;
  max_risk?: number;
  seconds: { second: number; risk: number }[];
  retention: { seconds: number; share: number }[];
};

const MANAGE_ROLES = new Set(["admin", "producer", "creative_director", "marketer"]);
const RESULTS_ROLES = new Set(["admin", "marketer"]);

export const canManageInsights = (role: string | null | undefined): boolean => MANAGE_ROLES.has(role ?? "");
export const canManageResults = (role: string | null | undefined): boolean => RESULTS_ROLES.has(role ?? "");

export function percent(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

export function verdictLabel(verdict: Verdict): string {
  return {
    run: "Run",
    refine: "Refine",
    hold: "Hold",
    not_enough_data: "Not enough results yet",
    not_in_library: "Not in the library yet",
  }[verdict];
}

export function diversityLabel(rating: Rating): string {
  return { high: "High diversity", medium: "Some look-alikes", low: "Many look-alikes", not_enough_ads: "Add more ads" }[rating];
}

export function severityLabel(severity: string): string {
  return (
    { must_fix: "Must fix", should_fix: "Should fix", consider: "Consider", pass: "OK" } as Record<string, string>
  )[severity] ?? severity;
}

export function allTags(item: { measured_tags: TagMap; ai_tags: TagMap }): { key: string; dimension: string; value: string; ai: boolean }[] {
  const rows: { key: string; dimension: string; value: string; ai: boolean }[] = [];
  for (const [dimension, values] of Object.entries(item.ai_tags ?? {})) {
    for (const value of values) rows.push({ key: `${dimension}:${value}`, dimension, value, ai: true });
  }
  for (const [dimension, values] of Object.entries(item.measured_tags ?? {})) {
    for (const value of values) rows.push({ key: `${dimension}:${value}`, dimension, value, ai: false });
  }
  return rows;
}

export function splitList(text: string): string[] {
  return [...new Set(text.split(/\n|,/).map((item) => item.trim()).filter(Boolean))];
}

export function formatCost(costMicros: number | undefined | null): string {
  if (!costMicros) return "no charge";
  const dollars = costMicros / 1_000_000;
  return dollars < 0.01 ? "under $0.01" : `$${dollars.toFixed(2)}`;
}

/** SVG path points for the risk chart: x in 0..width, y in 0..height (0 = top). */
export function riskChartPoints(curve: Curve, width: number, height: number): {
  risk: string;
  retention: string;
} {
  const duration = curve.duration_seconds ?? curve.seconds.length;
  const max = curve.max_risk ?? 3;
  if (!duration || curve.seconds.length === 0) return { risk: "", retention: "" };
  const x = (seconds: number) => Math.max(0, Math.min(width, (seconds / duration) * width));
  const risk = curve.seconds
    .map((point) => `${x(point.second + 0.5).toFixed(1)},${(height - (point.risk / max) * height).toFixed(1)}`)
    .join(" ");
  const top = Math.max(1, ...curve.retention.map((point) => point.share));
  const retention = curve.retention
    .map((point) => `${x(point.seconds).toFixed(1)},${(height - (point.share / top) * height).toFixed(1)}`)
    .join(" ");
  return { risk, retention };
}

export type RiskRange = { start: number; end: number; risk: number; reasons: string[] };

/** Join back-to-back seconds that share the same reasons, then list the riskiest ranges first. */
export function riskRanges(
  seconds: { second: number; risk: number; reasons: string[] }[],
  limit = 4,
): RiskRange[] {
  const ranges: RiskRange[] = [];
  for (const point of [...seconds].sort((a, b) => a.second - b.second)) {
    if (point.risk <= 0) continue;
    const key = point.reasons.join("|");
    const last = ranges[ranges.length - 1];
    if (last && last.end === point.second && last.reasons.join("|") === key) {
      last.end = point.second + 1;
      last.risk = Math.max(last.risk, point.risk);
    } else {
      ranges.push({ start: point.second, end: point.second + 1, risk: point.risk, reasons: point.reasons });
    }
  }
  return ranges.sort((a, b) => b.risk - a.risk || a.start - b.start).slice(0, limit);
}

export function rangeLabel(range: { start: number; end: number }): string {
  return range.end - range.start <= 1 ? `${range.start}s` : `${range.start}–${range.end}s`;
}
