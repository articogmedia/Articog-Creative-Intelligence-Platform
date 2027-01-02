// Types and API calls for the creative review pipeline (main_16).
import { apiRequest, backendUrl, uploadStageFile, type AssetResponse } from "./api";

export * from "./studio-format";
import type { StageId } from "./studio-format";

export type Parameter = {
  criterion_id: string;
  label: string;
  weight: number;
  mandatory: boolean;
  status: "passed" | "below_benchmark" | "not_verified" | "not_applicable";
  score: number | null;
  gap: number | null;
  reason: string | null;
  suggested_fix?: string | null;
  evidence?: unknown[];
};

export type BenchmarkResult = {
  benchmark: number;
  overall_score: number | null;
  complete: boolean;
  status: string;
  status_label: string;
  action: string;
  meets_benchmark: boolean;
  blockers: string[];
  parameters: Parameter[];
  passed_count: number;
  below_count: number;
  not_verified_count: number;
  not_applicable_count: number;
  mode?: string;
  benchmark_source?: string;
  legacy_scale?: boolean;
  note?: string | null;
  rubric_id?: string;
};

export type Finding = {
  code: string;
  severity: "must_fix" | "should_fix" | "can_accept";
  area?: string;
  title: string;
  detail?: string;
  fix?: string;
  method?: string;
  prompt?: string;
  asset_id?: string;
  start_seconds?: number | null;
  human_check?: boolean;
  view?: string;
};

export type ShotRow = { shot: string; visual: string; audio: string | null; on_screen_text: string | null; ai_risks: string[] };
export type SceneRow = { scene: number; heading: string; shots: ShotRow[] };
export type AudioTrack = {
  duration_seconds: number;
  integrated_lufs: number | null;
  true_peak_dbtp: number | null;
  loudness_range_lu: number | null;
  transcript?: { text: string } | null;
  speaking_rate?: { words_per_second: number; verdict: string } | null;
  script_comparison?: { match_ratio: number } | null;
};
export type ImageMeasure = { width: number; height: number; aspect: string; sharpness: number };
export type VariantRank = { asset_id: string; rank: number; overall: number; reference_match: number | null; technical: number };
export type ImageRegion = { image: number; label: string; box: number[]; problem: string };
export type LineEdit = { line: number; original: string; suggested: string; reason: string };

/** What a check measured. Each check fills only the fields that apply to it. */
export type Measured = {
  labels?: Record<string, string>;
  images?: Record<string, ImageMeasure>;
  ranking?: VariantRank[];
  readiness?: Record<string, { ready: boolean; items: { item: string; passed: boolean | null }[] }>;
  required_views?: { view: string; label: string; present: boolean }[];
  scenes?: SceneRow[];
  similar_work?: { title: string; similarity: number }[];
  ai_risks?: { risk: string; advice: string }[];
  tracks?: Record<string, AudioTrack>;
  score?: number;
  suggestions?: string[];
  [key: string]: unknown;
};

export type StageExtras = {
  why_it_works?: string;
  business_fit?: string;
  originality_gaps?: string;
  production_challenges?: string[];
  alternatives?: string[];
  improved_version?: string;
  alternative_hooks?: string[];
  line_edits?: LineEdit[];
  scene_notes?: string[];
  line_notes?: string[];
  regions?: ImageRegion[];
  corrected_prompt?: string;
};

export type StageComparison = {
  has_previous: boolean;
  previous_version?: number;
  overall_before?: number | null;
  overall_after?: number | null;
  checks_fixed?: number;
  checks_new?: number;
  checks_remaining?: number;
  parameters?: { criterion_id: string; label: string; change: number | null }[];
};

export type Check = { check_id: string; status: string; message: string; measured: Measured; findings: Finding[] };

export type Generation = { model: string; model_label: string; prompt: string; negative_prompt: string | null; note: string };

export type Card = {
  id: string;
  source: "check" | "parameter";
  severity: string;
  title: string;
  problem: string | null;
  why_it_matters: string | null;
  required_correction: string | null;
  method: string;
  method_label: string;
  area: string;
  area_label: string;
  asset_id: string | null;
  start_seconds: number | null;
  human_check: boolean;
  current_score: number | null;
  required_score: number | null;
  gap: number | null;
  prompt: string | null;
  generation?: Generation;
  inpainting?: string;
};

export type RubricCriterion = {
  criterion_id: string;
  label: string;
  weight: number;
  mandatory: boolean;
  applicable: boolean;
  not_applicable_reason: string | null;
  rating: number | null;
  assessment_status: string;
  assessed_by: string | null;
  evidence: string[];
  suggested_fix: string | null;
  assessment_error: string | null;
};

export type StageSummary = {
  id: string;
  project_id: string;
  project_name?: string | null;
  stage: StageId;
  stage_label: string;
  title: string;
  version: number;
  status: string;
  ai_status: string;
  overall_score: number | null;
  benchmark: number | null;
  status_label: string | null;
  meets_benchmark: boolean | null;
  below_count: number | null;
  not_verified_count: number | null;
  asset_count: number;
  created_by: string | null;
  created_at: string;
  approved_at: string | null;
};

export type StageReview = StageSummary & {
  project_name: string | null;
  text: string | null;
  extracted_text: string | null;
  details: Record<string, unknown>;
  assets: { id: string; filename: string; media_type: string; category: string }[];
  checks: Check[];
  rubric: { rubric_id?: string; criteria: RubricCriterion[]; extras?: StageExtras; issues?: string[] };
  benchmark_result: BenchmarkResult;
  ai_message: string | null;
  cost_usd: number;
  cards: Card[];
  history: StageSummary[];
  can_approve: boolean;
  approval_blockers: string[];
  benchmark_mode: string;
  decision_note: string | null;
  approved_by: string | null;
  references: { id: string; kind: string; name: string }[];
};

export type StageDefinition = {
  id: StageId;
  label: string;
  accepts_text: boolean;
  categories: string[];
  reference_kind: string;
  views: { view: string; label: string; required: boolean }[];
  rubric: { id: string; version: number; criteria: { id: string; label: string; question: string; weight: number; mandatory: boolean; anchors: Record<string, string> }[] };
};

export type ModelOption = { id: string; label: string; kind: string; negative_field: boolean; note: string };

export type StagesResponse = {
  stages: StageDefinition[];
  models: ModelOption[];
  methods: { id: string; label: string; cost: string; generation: boolean }[];
};

export type PipelineRow = { stage: string; label: string; status: string; detail: string };
export type Reference = {
  id: string;
  project_id: string;
  kind: string;
  name: string;
  description: string | null;
  stage_review_id: string | null;
  asset_ids: string[];
  locked: boolean;
  locked_at: string | null;
  unlock_reason: string | null;
  embedded_images: number;
  embedders: string[];
};

export type BenchmarkSettings = {
  default_benchmark: number;
  mode: "advisory" | "enforced";
  require_all_parameters: boolean;
  category_overrides: Record<string, number>;
  brand_overrides: Record<string, number>;
  generation_rates: Record<string, Record<string, number>>;
  levels: { range: string; status: string; action: string }[];
  general_anchors: Record<string, string>;
  categories: { id: string; label: string }[];
  updated_at: string | null;
};

export type Task = {
  id: string;
  project_id: string;
  project_name?: string;
  source_type: string;
  job_id: string | null;
  stage_review_id: string | null;
  title: string;
  problem: string;
  why_it_matters: string | null;
  required_correction: string;
  correction_method: string;
  method_label: string;
  method_cost: string;
  severity: string;
  area: string;
  parameter_id: string | null;
  current_score: number | null;
  required_score: number | null;
  gap: number | null;
  start_seconds: number | null;
  end_seconds: number | null;
  shot_label: string | null;
  target_model: string | null;
  prompt: string | null;
  negative_prompt: string | null;
  keep_unchanged: string[];
  assignee_user_id: string | null;
  assignee_name: string | null;
  status: string;
  due_date: string | null;
  estimated_cost_usd: number | null;
  verification_note: string | null;
  created_at: string;
};

export type TasksResponse = { items: Task[]; counts: Record<string, number>; people: { id: string; name: string }[]; estimated_open_cost_usd: number };

export type TeamRow = {
  user_id: string;
  name: string;
  role: string | null;
  assets: number;
  submissions: number;
  first_pass_rate: number | null;
  average_first_score: number | null;
  average_final_score: number | null;
  average_revisions: number | null;
  open_tasks: number;
  average_hours_to_resolve: number | null;
  recurring_problems: { area: string; label: string; count: number }[];
  trend: { week: string; average: number }[];
  training: { area: string; suggestion: string }[];
};

export type TeamReport = {
  days: number;
  caveat: string;
  summary: {
    assets_reviewed: number;
    first_pass_rate: number | null;
    average_score: number | null;
    average_revisions: number | null;
    open_tasks: number;
    top_correction_areas: { area: string; label: string; count: number }[];
  };
  people: TeamRow[];
};

export type CalibrationCase = {
  id: string;
  name: string;
  rubric_id: string;
  subject_type: "job" | "stage_review";
  subject_id: string;
  tags: string[];
  notes: string | null;
  reviewers: { user_id: string; name: string; ratings: Record<string, number> }[];
  adjudicated: Record<string, number>;
  reference: Record<string, number>;
  disputes: { criterion_id: string; ratings: number[] }[];
  expected_findings: { title: string; severity: string; start: number | null; end: number | null }[];
};

export type CalibrationReport = {
  summary: { cases: number; cases_with_ai: number; metrics: { metric: string; target: number; measured: number | null; met: boolean | null }[];
    inter_rater: { rated_pairs: number; within_one_point: number | null }; note: string };
  cases: Record<string, unknown>[];
  benchmark_gate: { cases: { name: string; expected_pass: boolean; actual_pass: boolean; correct: boolean }[]; pass_rate: number };
};

export type ConsistencyResult = {
  embedder: string;
  shots: { shot: number; start: number; end: number; inside_shot_similarity: number | null; matches: { name: string; kind: string; similarity: number }[] }[];
  findings: Finding[];
  references_used: number;
  local_embedder: boolean;
};

export type PromptAnalysis = { score: number; items: { element: string; label: string; present: boolean; important: boolean }[]; suggestions: string[]; word_count: number };

// --- calls ---------------------------------------------------------------------------------

export const getStages = () => apiRequest<StagesResponse>("/stages", "GET");
export const getAllStageReviews = (stage: StageId) => apiRequest<{ items: StageSummary[] }>(`/stage-reviews?stage=${stage}`, "GET");
export const getStageReview = (id: string) => apiRequest<StageReview>(`/stage-reviews/${id}`, "GET");
export const createStageReview = (projectId: string, body: Record<string, unknown>) =>
  apiRequest<StageReview>(`/projects/${projectId}/stage-reviews`, "POST", body);
export const rerunStageAi = (id: string) => apiRequest<StageReview>(`/stage-reviews/${id}/ai`, "POST");
export const saveRatings = (id: string, ratings: Record<string, unknown>[]) => apiRequest<StageReview>(`/stage-reviews/${id}/ratings`, "PUT", { ratings });
export const approveStage = (id: string, body: Record<string, unknown>) =>
  apiRequest<StageReview & { approved_script_asset_id?: string | null }>(`/stage-reviews/${id}/approve`, "POST", body);
export const rejectStage = (id: string, note: string) => apiRequest<StageReview>(`/stage-reviews/${id}/reject`, "POST", { note, lock_reference: false });
export const compareStage = (id: string) => apiRequest<StageComparison>(`/stage-reviews/${id}/compare`, "GET");
export const stageReportUrl = (id: string) => backendUrl(`/stage-reviews/${id}/report.pdf`);
export const stageAssetUrl = (reviewId: string, assetId: string) => backendUrl(`/stage-reviews/${reviewId}/asset/${assetId}/content`);
export const createStageTasks = (id: string) => apiRequest<{ created: number; items: Task[] }>(`/stage-reviews/${id}/tasks`, "POST");
export const getPipeline = (projectId: string) =>
  apiRequest<{ stages: PipelineRow[]; brief: { present: { label: string }[]; missing: { label: string }[]; questions: string[] }; references: Reference[] }>(
    `/projects/${projectId}/pipeline`, "GET");
export const getReferences = (projectId: string) => apiRequest<Reference[]>(`/projects/${projectId}/references`, "GET");
export const unlockReference = (id: string, reason: string) => apiRequest<Reference>(`/references/${id}/unlock`, "POST", { reason });
export const lockReference = (id: string) => apiRequest<Reference>(`/references/${id}/lock`, "POST");
export const uploadForStage = (projectId: string, category: string, file: File, onProgress?: (percent: number) => void): Promise<AssetResponse> =>
  uploadStageFile(projectId, category, file, onProgress);

export const getBenchmarkSettings = () => apiRequest<BenchmarkSettings>("/benchmark/settings", "GET");
export const saveBenchmarkSettings = (body: Record<string, unknown>) => apiRequest<BenchmarkSettings>("/benchmark/settings", "PUT", body);
export const getJobBenchmark = (jobId: string) => apiRequest<BenchmarkResult>(`/jobs/${jobId}/benchmark`, "GET");
export const runConsistency = (jobId: string) => apiRequest<ConsistencyResult>(`/jobs/${jobId}/consistency`, "POST");

export const getTasks = (query: string) => apiRequest<TasksResponse>(`/tasks${query}`, "GET");
export const createJobTasks = (jobId: string, targetModel: string | null) =>
  apiRequest<{ created: number; items: Task[] }>(`/jobs/${jobId}/tasks`, "POST", { target_model: targetModel });
export const createConsistencyTasks = (jobId: string, targetModel: string | null) =>
  apiRequest<{ created: number; items: Task[]; consistency: ConsistencyResult }>(`/jobs/${jobId}/consistency/tasks`, "POST", { target_model: targetModel });
export const updateTask = (id: string, body: Record<string, unknown>) => apiRequest<Task>(`/tasks/${id}`, "PATCH", body);
export const verifyTask = (id: string, jobId: string) => apiRequest<Task & { verification: { verdict: string; detail: string } }>(`/tasks/${id}/verify`, "POST", { job_id: jobId });

export const getTeamQuality = (days: number) => apiRequest<TeamReport>(`/team/quality?days=${days}`, "GET");
export const getMyQuality = (days: number) => apiRequest<TeamReport>(`/team/me?days=${days}`, "GET");

export const getCalibrationCases = () => apiRequest<CalibrationCase[]>("/calibration/cases", "GET");
export const createCalibrationCase = (body: Record<string, unknown>) => apiRequest<CalibrationCase>("/calibration/cases", "POST", body);
export const rateCalibrationCase = (id: string, ratings: Record<string, number>) =>
  apiRequest<CalibrationCase>(`/calibration/cases/${id}/ratings`, "PUT", { ratings });
export const adjudicateCalibrationCase = (id: string, ratings: Record<string, number>) =>
  apiRequest<CalibrationCase>(`/calibration/cases/${id}/adjudication`, "PUT", { ratings });
export const deleteCalibrationCase = (id: string) => apiRequest<void>(`/calibration/cases/${id}`, "DELETE");
export const getCalibrationReport = () => apiRequest<CalibrationReport>("/calibration/report", "GET");
export const calibrationExportUrl = backendUrl("/calibration/promptfoo.yaml");

export const checkPrompt = (prompt: string, model: string) => apiRequest<PromptAnalysis>("/prompt-check", "POST", { prompt, model });
export const jobMarkersUrl = (jobId: string, format: "resolve_edl" | "premiere_xml" | "csv") => backendUrl(`/jobs/${jobId}/markers?format=${format}`);
export const jobReportUrl = (jobId: string) => backendUrl(`/jobs/${jobId}/report.pdf`);
