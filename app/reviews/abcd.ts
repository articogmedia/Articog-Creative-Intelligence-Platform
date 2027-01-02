// Parses the detailed YouTube ABCD checklist from the youtube_abcd check result.
// The checklist is adapted from Google's ABCDs Detector (Apache-2.0); it is not
// an official Google product.

export type AbcdStatus = "pass" | "fail" | "not_verified";

export type AbcdFeatureRow = {
  featureId: string;
  group: string;
  groupLabel: string;
  label: string;
  question: string;
  method: "measured" | "ai";
  status: AbcdStatus;
  message: string;
  evidenceSeconds: number | null;
};

export type AbcdChecklist = {
  rows: AbcdFeatureRow[];
  groups: { group: string; label: string; rows: AbcdFeatureRow[] }[];
  met: number;
  missed: number;
  notVerified: number;
  total: number;
  metShare: number | null;
  source: string | null;
};

const GROUP_ORDER = ["attract", "brand", "connect", "direct", "shorts"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function finiteOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

export function parseAbcdChecklist(measuredValues: unknown): AbcdChecklist | null {
  if (!isRecord(measuredValues) || !Array.isArray(measuredValues.features)) return null;
  const rows = measuredValues.features.flatMap((value): AbcdFeatureRow[] => {
    if (!isRecord(value)) return [];
    const { feature_id, group, group_label, label, question, method, status, message } = value;
    if (
      typeof feature_id !== "string" ||
      typeof group !== "string" ||
      typeof label !== "string" ||
      typeof message !== "string" ||
      (status !== "pass" && status !== "fail" && status !== "not_verified")
    ) {
      return [];
    }
    return [{
      featureId: feature_id,
      group,
      groupLabel: typeof group_label === "string" ? group_label : group,
      label,
      question: typeof question === "string" ? question : "",
      method: method === "measured" ? "measured" : "ai",
      status,
      message,
      evidenceSeconds: finiteOrNull(value.evidence_seconds),
    }];
  });
  if (rows.length === 0) return null;
  const groups = [...new Set(rows.map((row) => row.group))]
    .sort((a, b) => {
      const left = GROUP_ORDER.indexOf(a);
      const right = GROUP_ORDER.indexOf(b);
      return (left === -1 ? 99 : left) - (right === -1 ? 99 : right);
    })
    .map((group) => {
      const groupRows = rows.filter((row) => row.group === group);
      return { group, label: groupRows[0].groupLabel, rows: groupRows };
    });
  const met = rows.filter((row) => row.status === "pass").length;
  const missed = rows.filter((row) => row.status === "fail").length;
  const notVerified = rows.length - met - missed;
  const summary = isRecord(measuredValues.feature_summary) ? measuredValues.feature_summary : {};
  const share = summary.met_share;
  return {
    rows,
    groups,
    met,
    missed,
    notVerified,
    total: rows.length,
    metShare: typeof share === "number" && Number.isFinite(share) && share >= 0 && share <= 1 ? share : null,
    source: typeof measuredValues.feature_source === "string" ? measuredValues.feature_source : null,
  };
}

export function abcdStatusLabel(status: AbcdStatus): string {
  if (status === "pass") return "Yes";
  if (status === "fail") return "No";
  return "Not verified";
}

export function abcdSummaryLine(checklist: AbcdChecklist): string {
  const parts = [`${checklist.met} of ${checklist.total} present`, `${checklist.missed} missing`];
  if (checklist.notVerified > 0) parts.push(`${checklist.notVerified} not verified`);
  return parts.join(" · ");
}
