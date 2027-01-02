// API calls and types for the creative intelligence features.
import { apiRequest, isDemoMode } from "./api";

export type TagMap = Record<string, string[]>;

export type ResultSummary = {
  has_results: boolean;
  accounts: string[];
  metrics: Record<string, number>;
  rates: Record<string, number>;
  score: number | null;
  score_key: string | null;
  score_metric: string | null;
  reason: string | null;
};

export type LibraryItem = {
  id: string;
  project_id: string;
  project_name: string | null;
  asset_id: string;
  job_id: string | null;
  source: "internal" | "competitor";
  brand: string | null;
  source_url: string | null;
  video_type: string;
  platform: string;
  duration_seconds: number | null;
  asset_version?: number | null;
  file_name?: string | null;
  aspect_ratio: number | null;
  measured_tags: TagMap;
  ai_tags: TagMap;
  ai_tags_status: "not_run" | "complete" | "incomplete";
  ai_tags_message: string | null;
  has_fingerprint: boolean;
  results: ResultSummary;
  created_at: string | null;
  cost_micros?: number;
};

export type LibraryFacet = { dimension: string; label: string; values: { value: string; count: number }[] };
export type LibraryResponse = { total: number; items: LibraryItem[]; facets: LibraryFacet[] };

export type LibraryQuery = {
  text?: string;
  tags?: string[];
  source?: "internal" | "competitor" | "";
  videoType?: string;
  withResults?: boolean | null;
  sort?: "newest" | "best_results";
};

export type LibraryAnswer = {
  question: string;
  filters: {
    tags: string[];
    source: string | null;
    video_type: string | null;
    sort: string;
    with_results: boolean | null;
    metric?: string | null;
    metric_label?: string | null;
    unmatched_labels?: string[];
  };
  matches: number;
  items: LibraryItem[];
  answer: string | null;
  answered_by: "filters" | "ai";
  cost_micros: number;
  model: string | null;
  cited_ids?: string[];
};

export type TagPattern = {
  tag: string;
  dimension: string;
  label: string;
  value: string;
  winner_share: number;
  loser_share: number;
  difference: number;
  ads_with_tag: number;
};

export type DiversityPair = {
  first_id: string;
  second_id: string;
  visual: number | null;
  content: number | null;
  similarity: number | null;
  basis: string;
  look_alike: boolean;
};

export type DiversityResult = {
  ad_count: number;
  distinct_ideas: number;
  diversity_share: number | null;
  rating: "high" | "medium" | "low" | "not_enough_ads";
  look_alike_groups: string[][];
  groups: string[][];
  pairs: DiversityPair[];
  variety: {
    dimension: string;
    label: string;
    ads_tagged: number;
    distinct_values: string[];
    same_everywhere: boolean;
    suggestion: string | null;
  }[];
  threshold: number;
  warnings: string[];
  note: string;
};

export type CreativeSet = {
  id: string;
  name: string;
  platform: string;
  profile_ids: string[];
  items: LibraryItem[];
  created_at: string | null;
  diversity?: DiversityResult;
};

export type ScriptFinding = {
  check: string;
  severity: "must_fix" | "should_fix" | "consider" | "pass";
  title: string;
  detail: string;
  line: number | null;
  estimated_seconds: number | null;
};

export type ScriptCheckResult = {
  estimated_duration_seconds: number;
  timed_by_script: boolean;
  hook_text: string;
  first_brand_seconds: number | null;
  line_count: number;
  findings: ScriptFinding[];
  counts: Record<string, number>;
  ai_notes: null | {
    status: "complete" | "not_run";
    code?: string;
    message?: string;
    model?: string;
    cost_micros?: number;
    notes: { severity: string; title: string; detail: string; line: number | null }[];
  };
};

export type ScriptCheckRequest = {
  text: string;
  video_type: string;
  language: string;
  platform?: string;
  objective?: string;
  audience?: string;
  brand_names: string[];
  product_terms: string[];
  target_seconds: number | null;
  brand_kit_id: string | null;
  use_ai: boolean;
};

export type BrandKit = {
  id: string;
  name: string;
  brand_names: string[];
  colours: string[];
  required_disclaimers: string[];
  banned_terms: string[];
  allowed_claims: string[];
  tone_notes: string | null;
  approved_directions?: string[];
  rejected_directions?: string[];
  preference_notes?: string | null;
  updated_at?: string | null;
};

export type BrandKitInput = Omit<BrandKit, "id" | "updated_at">;

export type BrandComplianceRule = {
  rule: string;
  label: string;
  status: "pass" | "fail" | "not_verified";
  message: string;
  colours?: { colour: string; frames_with_colour: number; frames_checked: number; average_share: number }[];
  claims?: { text: string; kind: string }[];
};

export type BrandCompliance = {
  brand_kit_id: string;
  brand_kit_name: string;
  score: number | null;
  passed: number;
  failed: number;
  not_verified: number;
  rules: BrandComplianceRule[];
  tone_notes: string | null;
  note: string;
};

export type ConnectorStatus = {
  meta: { configured: boolean; api_version: string; message: string | null };
  youtube: { configured: boolean; message: string | null };
};

export type AdLink = {
  id: string;
  project_id: string;
  project_name?: string | null;
  asset_id: string;
  platform: "meta" | "youtube";
  external_id: string;
  account_id: string;
  client_id: string;
  consent: boolean;
  last_synced_at: string | null;
  last_sync_status: string;
  last_sync_message: string | null;
  metrics_saved?: number;
};

export type WinnersVerdict = {
  verdict: "run" | "refine" | "hold" | "not_enough_data" | "not_in_library";
  confidence?: "low" | "medium" | "high" | null;
  scope?: string;
  scored_ads?: number;
  minimum_needed?: number;
  score_metric?: string | null;
  similarity_to_winners?: number;
  similarity_to_losers?: number;
  reasons: string[];
  nearest_winners?: { profile_id: string; similarity: number; score: number; basis: string }[];
  nearest_losers?: { profile_id: string; similarity: number; score: number; basis: string }[];
  patterns?: TagPattern[];
  note?: string;
};

export type RiskPoint = { second: number; risk: number; reasons: string[] };

export type RiskCurve = {
  status: "ok" | "not_verified";
  duration_seconds?: number;
  max_risk?: number;
  seconds: RiskPoint[];
  retention: { seconds: number; share: number }[];
  message: string;
};

export type LabelCheck = {
  status: "pass" | "fail" | "not_verified" | "not_applicable";
  message: string;
  rule: string;
  note: string;
  frames: { seconds: number; label_visible: boolean }[];
};

export type JobInsights = {
  job_id: string;
  library_item: LibraryItem | null;
  winners: WinnersVerdict;
  risk_curve: RiskCurve;
  ai_label: LabelCheck;
  brand_kit_id: string | null;
};

export type ArtifactCheck = {
  flicker: { status: string; message: string; intervals: { start_seconds: number; end_seconds: number }[] };
  changing_text: {
    status: string;
    message: string;
    items: { start_seconds: number; end_seconds: number; first_text: string; second_text: string; similarity: number }[];
  };
};

export type RepromptPack = {
  pack_version: number;
  project: { id: string; name: string | null; video_type: string | null };
  video: { asset_id: string; version: number | null; file_name: string | null };
  review_job_id: string;
  shots: {
    finding_id: string;
    severity: string;
    title: string;
    problem: string;
    start_seconds: number | null;
    end_seconds: number | null;
    regeneration_prompt: string;
  }[];
};

export type FamilyCheck = { check: string; status: "pass" | "fail" | "not_verified"; message: string };

export type VersionFamilyMember = {
  asset_id: string;
  role: "master" | "cutdown" | "format" | "language";
  role_label?: string;
  target_seconds: number | null;
  aspect: "9:16" | "4:5" | "1:1" | "16:9" | null;
  language: string | null;
  file_name?: string | null;
  version?: number;
  reviewed?: boolean;
  checks?: FamilyCheck[];
};

export type VersionFamily = {
  id: string;
  project_id: string;
  name: string;
  master_asset_id: string;
  members: VersionFamilyMember[];
  summary: { versions: number; passed: number; failed: number; not_verified: number };
};

export type TagDimensions = {
  dimensions: { dimension: string; label: string; examples: string[] }[];
  artifact_categories: Record<string, string>;
};

const EMPTY_LIBRARY: LibraryResponse = { total: 0, items: [], facets: [] };

export function libraryQueryString(query: LibraryQuery): string {
  const params = new URLSearchParams();
  if (query.text?.trim()) params.set("text", query.text.trim());
  for (const tag of query.tags ?? []) params.append("tags", tag);
  if (query.source) params.set("source", query.source);
  if (query.videoType) params.set("video_type", query.videoType);
  if (query.withResults !== undefined && query.withResults !== null) params.set("with_results", String(query.withResults));
  if (query.sort && query.sort !== "newest") params.set("sort", query.sort);
  const text = params.toString();
  return text ? `?${text}` : "";
}

export function getLibrary(query: LibraryQuery = {}): Promise<LibraryResponse> {
  if (isDemoMode()) return Promise.resolve(EMPTY_LIBRARY);
  return apiRequest(`/library${libraryQueryString(query)}`, "GET");
}

export function getTagDimensions(): Promise<TagDimensions> {
  if (isDemoMode()) return Promise.resolve({ dimensions: [], artifact_categories: {} });
  return apiRequest("/library/tag-dimensions", "GET");
}

export const refreshLibrary = (): Promise<{ added: number }> => apiRequest("/library/refresh", "POST");
export const aiTagLibraryItem = (id: string): Promise<LibraryItem> => apiRequest(`/library/${id}/ai-tags`, "POST");
export const askLibrary = (question: string, useAi: boolean): Promise<LibraryAnswer> =>
  apiRequest("/library/ask", "POST", { question, use_ai: useAi });
export const getCompetitorProject = (): Promise<{ project_id: string }> =>
  apiRequest("/library/competitor-ads/project", "POST");
export const addCompetitorAd = (body: {
  asset_id: string;
  brand: string;
  source_url: string | null;
  video_type: string;
  platform: string;
}): Promise<LibraryItem> => apiRequest("/library/competitor-ads", "POST", body);
export const removeCompetitorAd = (id: string): Promise<null> => apiRequest(`/library/${id}`, "DELETE");
export const getPatterns = (brand?: string): Promise<{ scored_ads: number; minimum_needed: number; patterns: TagPattern[] }> =>
  isDemoMode()
    ? Promise.resolve({ scored_ads: 0, minimum_needed: 8, patterns: [] })
    : apiRequest(`/library/patterns${brand ? `?brand=${encodeURIComponent(brand)}` : ""}`, "GET");

export const getCreativeSets = (): Promise<CreativeSet[]> =>
  isDemoMode() ? Promise.resolve([]) : apiRequest("/creative-sets", "GET");
export const getCreativeSet = (id: string): Promise<CreativeSet> => apiRequest(`/creative-sets/${id}`, "GET");
export const createCreativeSet = (body: { name: string; platform: string; profile_ids: string[] }): Promise<CreativeSet> =>
  apiRequest("/creative-sets", "POST", body);
export const updateCreativeSet = (id: string, body: { name: string; platform: string; profile_ids: string[] }): Promise<CreativeSet> =>
  apiRequest(`/creative-sets/${id}`, "PUT", body);
export const deleteCreativeSet = (id: string): Promise<null> => apiRequest(`/creative-sets/${id}`, "DELETE");

export const runScriptCheck = (body: ScriptCheckRequest): Promise<ScriptCheckResult> =>
  apiRequest("/script-check", "POST", body);

export const getBrandKits = (): Promise<BrandKit[]> => (isDemoMode() ? Promise.resolve([]) : apiRequest("/brand-kits", "GET"));
export const createBrandKit = (body: BrandKitInput): Promise<BrandKit> => apiRequest("/brand-kits", "POST", body);
export const updateBrandKit = (id: string, body: BrandKitInput): Promise<BrandKit> => apiRequest(`/brand-kits/${id}`, "PUT", body);
export const deleteBrandKit = (id: string): Promise<null> => apiRequest(`/brand-kits/${id}`, "DELETE");
export const getProjectBrandKit = (projectId: string): Promise<{ project_id: string; brand_kit: BrandKit | null }> =>
  isDemoMode() ? Promise.resolve({ project_id: projectId, brand_kit: null }) : apiRequest(`/projects/${projectId}/brand-kit`, "GET");
export const setProjectBrandKit = (projectId: string, brandKitId: string | null) =>
  apiRequest<{ project_id: string; brand_kit: BrandKit | null }>(`/projects/${projectId}/brand-kit`, "PUT", { brand_kit_id: brandKitId });

export const getConnectorStatus = (): Promise<ConnectorStatus> => apiRequest("/connections/status", "GET");
export const getAdLinks = (): Promise<AdLink[]> => (isDemoMode() ? Promise.resolve([]) : apiRequest("/connections/links", "GET"));
export const createAdLink = (projectId: string, body: Omit<AdLink, "id" | "project_id" | "last_synced_at" | "last_sync_status" | "last_sync_message">): Promise<AdLink> =>
  apiRequest(`/projects/${projectId}/ad-links`, "POST", body);
export const deleteAdLink = (id: string): Promise<null> => apiRequest(`/ad-links/${id}`, "DELETE");
export const syncAdLink = (id: string): Promise<AdLink> => apiRequest(`/ad-links/${id}/sync`, "POST");

export const getJobInsights = (jobId: string): Promise<JobInsights> => apiRequest(`/jobs/${jobId}/insights`, "GET");
export const getBrandCompliance = (jobId: string): Promise<BrandCompliance> => apiRequest(`/jobs/${jobId}/brand-compliance`, "GET");
export const getArtifactCheck = (jobId: string): Promise<ArtifactCheck> => apiRequest(`/jobs/${jobId}/artifact-check`, "GET");
export const getRepromptPack = (jobId: string): Promise<RepromptPack> => apiRequest(`/jobs/${jobId}/reprompt-pack`, "GET");
export const sendRepromptPack = (jobId: string): Promise<{ sent: boolean; shots: number }> =>
  apiRequest(`/jobs/${jobId}/reprompt-pack/send`, "POST");
export const repromptPackTextUrl = (jobId: string): string => `/api/backend/api/v1/jobs/${jobId}/reprompt-pack?format=text`;
export const getArtifactLabels = (jobId: string): Promise<{ labels: Record<string, { category: string; note: string | null }>; categories: Record<string, string> }> =>
  apiRequest(`/jobs/${jobId}/artifact-labels`, "GET");
export const setArtifactLabel = (findingId: string, category: string, note: string | null) =>
  apiRequest<{ finding_id: string; category: string; label: string; note: string | null }>(
    `/findings/${findingId}/artifact-label`, "PUT", { category, note },
  );
export const artifactDatasetUrl = "/api/backend/api/v1/artifact-dataset/export.jsonl";

export const getVersionFamilies = (projectId: string): Promise<VersionFamily[]> =>
  isDemoMode() ? Promise.resolve([]) : apiRequest(`/projects/${projectId}/version-families`, "GET");
export const createVersionFamily = (
  projectId: string,
  body: { name: string; master_asset_id: string; members: VersionFamilyMember[] },
): Promise<VersionFamily> => apiRequest(`/projects/${projectId}/version-families`, "POST", body);
export const deleteVersionFamily = (id: string): Promise<null> => apiRequest(`/version-families/${id}`, "DELETE");

export {
  allTags,
  canManageInsights,
  canManageResults,
  diversityLabel,
  formatCost,
  percent,
  rangeLabel,
  riskChartPoints,
  riskRanges,
  severityLabel,
  splitList,
  verdictLabel,
} from "./insights-format";
export type { RiskRange } from "./insights-format";
