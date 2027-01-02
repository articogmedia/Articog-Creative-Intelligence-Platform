// Pure helpers for the creative review screens (no imports, so Node's test runner can load them).

export type StageId = "idea" | "script" | "character_sheet" | "location_sheet" | "prop_sheet" | "image" | "audio";

export const STAGE_PAGES: { stage: StageId; page: string; label: string; purpose: string }[] = [
  { stage: "idea", page: "Ideas", label: "Ideas", purpose: "Check a creative idea against the brief, past work and AI production limits before scripting." },
  { stage: "script", page: "Scripts", label: "Scripts", purpose: "Score a script line by line, get a scene breakdown and shot list, and lock the approved version." },
  { stage: "character_sheet", page: "Character Sheets", label: "Character sheets", purpose: "Check that a character sheet has every view production needs, then lock it as the reference." },
  { stage: "location_sheet", page: "Location Sheets", label: "Location sheets", purpose: "Check a location sheet for coverage and consistency, then lock it as the reference." },
  { stage: "prop_sheet", page: "Props & Products", label: "Props & products", purpose: "Check props and the client's real product against official references, then lock them." },
  { stage: "image", page: "Images", label: "Images", purpose: "Compare generated images and variations with the locked references and pick the best one." },
  { stage: "audio", page: "Audio & Voiceovers", label: "Audio & voiceovers", purpose: "Check loudness, peaks, noise, pace and the recording against the approved script." },
];

export const STATUS_LABELS: Record<string, string> = {
  checked: "Checked, not scored",
  needs_revision: "Needs revision",
  ready_for_approval: "Ready for approval",
  approved: "Approved",
  rejected: "Rejected",
  superseded: "Replaced by a newer version",
};

export const TASK_STATUS_LABELS: Record<string, string> = {
  open: "Open",
  in_progress: "In progress",
  fixed: "Fixed, to verify",
  verified: "Verified",
  wont_fix: "Won't fix",
};

export function stageStatusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status.replaceAll("_", " ");
}

export function scoreText(score: number | null | undefined): string {
  return typeof score === "number" ? score.toFixed(1) : "–";
}

export function scoreTone(score: number | null | undefined, benchmark = 8.5): "pass" | "warn" | "fail" | "none" {
  if (typeof score !== "number") return "none";
  if (score >= benchmark) return "pass";
  if (score >= Math.max(benchmark - 1, 6)) return "warn";
  return "fail";
}

/** Width (0-100) of a score bar on the 0-10 scale. */
export function scoreBarWidth(score: number | null | undefined): number {
  if (typeof score !== "number" || Number.isNaN(score)) return 0;
  return Math.max(0, Math.min(100, score * 10));
}

export function isValidRating(value: number): boolean {
  return Number.isFinite(value) && value >= 0 && value <= 10 && Number.isInteger(value * 2);
}

export function formatSeconds(value: number | null | undefined): string {
  if (typeof value !== "number") return "";
  const minutes = Math.floor(value / 60);
  const seconds = value - minutes * 60;
  return minutes ? `${minutes}:${seconds.toFixed(1).padStart(4, "0")}` : `${seconds.toFixed(1)}s`;
}

/** Turn an AI region [x, y, w, h] (fractions) into CSS percentages for an overlay box. */
export function regionStyle(box: number[]): { left: string; top: string; width: string; height: string } | null {
  if (!Array.isArray(box) || box.length !== 4 || box.some((value) => typeof value !== "number" || value < 0 || value > 1)) return null;
  const [x, y, w, h] = box;
  return {
    left: `${(x * 100).toFixed(2)}%`,
    top: `${(y * 100).toFixed(2)}%`,
    width: `${(Math.min(w, 1 - x) * 100).toFixed(2)}%`,
    height: `${(Math.min(h, 1 - y) * 100).toFixed(2)}%`,
  };
}

export function changeText(change: number | null | undefined): string {
  if (typeof change !== "number") return "";
  if (change === 0) return "no change";
  return `${change > 0 ? "+" : ""}${change.toFixed(1)}`;
}

export function costText(value: number | null | undefined): string {
  return typeof value === "number" ? `$${value.toFixed(2)}` : "Set your rates";
}

export const canSubmitCreative = (role: string | null | undefined): boolean =>
  ["admin", "producer", "creative_director", "editor"].includes(role ?? "");
export const canDirect = (role: string | null | undefined): boolean => ["admin", "creative_director", "reviewer"].includes(role ?? "");
export const canManageTasks = (role: string | null | undefined): boolean => ["admin", "producer", "creative_director", "reviewer"].includes(role ?? "");
export const canManageBenchmark = (role: string | null | undefined): boolean => ["admin", "creative_director", "reviewer"].includes(role ?? "");
export const canSeeTeam = (role: string | null | undefined): boolean => ["admin", "producer", "creative_director", "reviewer"].includes(role ?? "");
export const canCalibrate = (role: string | null | undefined): boolean => ["admin", "creative_director", "reviewer", "qc_lead"].includes(role ?? "");
