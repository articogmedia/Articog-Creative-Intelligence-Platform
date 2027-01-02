"use client";

import { useEffect, useMemo, useState } from "react";
import { getProjects, type AuthUserResponse, type ProjectListItem } from "../../lib/api";
import {
  canSubmitCreative,
  createStageReview,
  getAllStageReviews,
  getPipeline,
  getStageReview,
  getStages,
  scoreText,
  stageStatusLabel,
  uploadForStage,
  type PipelineRow,
  type StageDefinition,
  type StageId,
  type StageReview,
  type StageSummary,
  type StagesResponse,
} from "../../lib/studio";
import StageReviewDetail from "./StageReviewDetail";
import ScriptCheckPage from "../insights/ScriptCheckPage";

type Props = { stage: StageId; currentUser: AuthUserResponse | null; demoMode: boolean };

type FileRow = { file: File; view: string };

const ACCEPT: Record<StageId, string> = {
  idea: ".pdf,.docx,.txt",
  script: ".pdf,.docx,.txt,.fdx",
  character_sheet: ".jpg,.jpeg,.png,.webp,.pdf",
  location_sheet: ".jpg,.jpeg,.png,.webp,.pdf",
  prop_sheet: ".jpg,.jpeg,.png,.webp,.pdf",
  image: ".jpg,.jpeg,.png,.webp",
  audio: ".wav,.mp3,.m4a",
};

function Pipeline({ rows }: { rows: PipelineRow[] }) {
  return (
    <ol className="studio-pipeline" aria-label="Production pipeline">
      {rows.map((row) => (
        <li key={row.stage} className={`studio-pipe studio-pipe-${row.status}`} title={row.detail}>
          <span>{row.label}</span>
          <small>{row.status.replaceAll("_", " ")}</small>
        </li>
      ))}
    </ol>
  );
}

export default function StagePage({ stage, currentUser, demoMode }: Props) {
  const [definitions, setDefinitions] = useState<StagesResponse | null>(null);
  const [items, setItems] = useState<StageSummary[]>([]);
  const [projects, setProjects] = useState<ProjectListItem[]>([]);
  const [selected, setSelected] = useState<StageReview | null>(null);
  const [mode, setMode] = useState<"list" | "new" | "quick">("list");
  const [projectId, setProjectId] = useState("");
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [files, setFiles] = useState<FileRow[]>([]);
  const [details, setDetails] = useState<Record<string, string>>({});
  const [runAi, setRunAi] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [pipeline, setPipeline] = useState<PipelineRow[]>([]);
  const definition: StageDefinition | undefined = definitions?.stages.find((item) => item.id === stage);
  const canSubmit = canSubmitCreative(currentUser?.role) && !demoMode;

  async function loadList() {
    try {
      const result = await getAllStageReviews(stage);
      setItems(result.items);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Reviews could not be loaded.");
    }
  }

  useEffect(() => {
    setSelected(null);
    setMode("list");
    setError("");
    setFiles([]);
    setText("");
    setTitle("");
    setDetails({});
    void loadList();
    if (!definitions) getStages().then(setDefinitions).catch(() => undefined);
    getProjects().then((list) => {
      setProjects(list);
      setProjectId((current) => current || list[0]?.id || "");
    }).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stage]);

  useEffect(() => {
    const id = selected?.project_id ?? (mode === "new" ? projectId : "");
    if (!id) {
      setPipeline([]);
      return;
    }
    getPipeline(id).then((result) => setPipeline(result.stages)).catch(() => setPipeline([]));
  }, [selected?.project_id, selected?.status, mode, projectId]);

  async function open(id: string) {
    setBusy("open");
    setError("");
    try {
      setSelected(await getStageReview(id));
      setMode("list");
    } catch (openError) {
      setError(openError instanceof Error ? openError.message : "The review could not be opened.");
    } finally {
      setBusy("");
    }
  }

  function addFiles(list: FileList | null) {
    if (!list) return;
    setFiles((current) => [...current, ...Array.from(list).map((file) => ({ file, view: "" }))].slice(0, 20));
  }

  const views = definition?.views ?? [];
  const isSheet = ["character_sheet", "location_sheet", "prop_sheet"].includes(stage);

  async function submit() {
    if (!projectId || !title.trim()) return;
    setBusy("submit");
    setError("");
    try {
      const category = definition?.categories[0] ?? "";
      const assetIds: string[] = [];
      const viewMap: Record<string, string> = {};
      for (const [index, row] of files.entries()) {
        setBusy(`Uploading ${index + 1} of ${files.length}…`);
        const asset = await uploadForStage(projectId, category, row.file);
        assetIds.push(asset.id);
        if (row.view) viewMap[asset.id] = row.view;
      }
      setBusy(runAi ? "Checking and running the AI review…" : "Checking…");
      const cleanDetails: Record<string, unknown> = {};
      for (const [key, value] of Object.entries(details)) {
        if (!value.trim()) continue;
        cleanDetails[key] = key === "target_seconds" ? Number(value) : value.trim();
      }
      if (isSheet) cleanDetails.views = viewMap;
      const review = await createStageReview(projectId, {
        stage, title: title.trim(), asset_ids: assetIds, text: definition?.accepts_text ? text || null : null,
        details: cleanDetails, run_ai: runAi,
      });
      setSelected(review);
      setMode("list");
      setFiles([]);
      setText("");
      await loadList();
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : "The review could not be submitted.");
    } finally {
      setBusy("");
    }
  }

  const existingTitles = useMemo(
    () => [...new Set(items.filter((item) => item.project_id === projectId).map((item) => item.title))],
    [items, projectId],
  );

  const detail = (key: string, label: string, placeholder = "", type: "input" | "textarea" = "input") => (
    <label className={`field ${type === "textarea" ? "field-full" : ""}`}>
      <span>{label}</span>
      {type === "textarea" ? (
        <textarea className="textarea" value={details[key] ?? ""} placeholder={placeholder} onChange={(event) => setDetails({ ...details, [key]: event.target.value })} />
      ) : (
        <input className="input" value={details[key] ?? ""} placeholder={placeholder} onChange={(event) => setDetails({ ...details, [key]: event.target.value })} />
      )}
    </label>
  );

  return (
    <section className="insights-page studio-page" aria-label={definition?.label ?? stage}>
      <div className="projects-toolbar insights-toolbar">
        <p className="small muted">
          {definition ? `${definition.rubric.criteria.length} parameters, each with its own benchmark. ` : ""}
          The checks that need no AI always run; the AI review runs only when you ask. A creative director can score by hand.
        </p>
        <div className="button-row">
          {stage === "script" && (
            <button type="button" className={`btn ghost ${mode === "quick" ? "active" : ""}`} onClick={() => { setMode("quick"); setSelected(null); }}>
              Quick check
            </button>
          )}
          {canSubmit && (
            <button type="button" className="btn" onClick={() => { setMode("new"); setSelected(null); setError(""); }}>
              New {definition?.label.toLowerCase() ?? "submission"}
            </button>
          )}
        </div>
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
      {pipeline.length > 0 && <Pipeline rows={pipeline} />}
      <div className="insights-split">
        <nav className="card insights-list" aria-label="Submissions">
          {items.length === 0 ? (
            <p className="small muted">Nothing submitted yet.</p>
          ) : items.map((item) => (
            <button key={item.id} type="button" className={`insights-list-item ${selected?.id === item.id ? "active" : ""}`} onClick={() => void open(item.id)}>
              <strong>{item.title} <span className="muted">v{item.version}</span></strong>
              <span className="small muted">{item.project_name}</span>
              <span className="small">{stageStatusLabel(item.status)} · {scoreText(item.overall_score)}</span>
            </button>
          ))}
        </nav>
        <div className="insights-detail">
          {mode === "quick" && <ScriptCheckPage currentUser={currentUser} demoMode={demoMode} />}
          {mode === "new" && (
            <div className="card insights-form">
              <h3>New {definition?.label.toLowerCase()}</h3>
              <div className="insights-form-grid">
                <label className="field">
                  <span>Project</span>
                  <select className="input" value={projectId} onChange={(event) => setProjectId(event.target.value)}>
                    {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
                  </select>
                </label>
                <label className="field">
                  <span>{isSheet ? "Name (character, location or product)" : "Title"}</span>
                  <input className="input" value={title} list={`titles-${stage}`} maxLength={200} onChange={(event) => setTitle(event.target.value)}
                    placeholder={existingTitles.length ? "Pick an existing title to submit a new version" : ""} />
                  <datalist id={`titles-${stage}`}>{existingTitles.map((item) => <option key={item} value={item} />)}</datalist>
                </label>
                {definition?.accepts_text && (
                  <label className="field field-full">
                    <span>{stage === "idea" ? "The idea" : "The script"} (or upload a file below)</span>
                    <textarea className="textarea studio-textarea" value={text} onChange={(event) => setText(event.target.value)}
                      placeholder={stage === "script" ? "[0-3s] VO: …\nSUPER: …\n[3-8s] VISUAL: …" : "Opening, story, key visuals and ending."} />
                  </label>
                )}
                <label className="field field-full">
                  <span>Files</span>
                  <input className="input" type="file" multiple={stage !== "audio"} accept={ACCEPT[stage]} onChange={(event) => addFiles(event.target.files)} />
                </label>
                {files.length > 0 && (
                  <ul className="studio-files field-full">
                    {files.map((row, index) => (
                      <li key={`${row.file.name}-${index}`}>
                        <span>{row.file.name}</span>
                        {isSheet && (
                          <select className="input" value={row.view} aria-label={`View shown in ${row.file.name}`}
                            onChange={(event) => setFiles(files.map((item, i) => (i === index ? { ...item, view: event.target.value } : item)))}>
                            <option value="">Choose the view…</option>
                            {views.map((view) => <option key={view.view} value={view.view}>{view.label}{view.required ? "" : " (optional)"}</option>)}
                          </select>
                        )}
                        <button type="button" className="btn ghost small-btn" onClick={() => setFiles(files.filter((_, i) => i !== index))}>Remove</button>
                      </li>
                    ))}
                  </ul>
                )}
                {isSheet && detail("description", "Description used in missing-view prompts", "for example: a 20-year-old student in a navy blazer")}
                {(isSheet || stage === "image") && detail("style", "Visual style", "photorealistic")}
                {stage === "image" && (
                  <>
                    <label className="field">
                      <span>Generation tool</span>
                      <select className="input" value={details.generation_tool ?? ""} onChange={(event) => setDetails({ ...details, generation_tool: event.target.value })}>
                        <option value="">Not specified</option>
                        {(definitions?.models ?? []).map((model) => <option key={model.id} value={model.id}>{model.label}</option>)}
                      </select>
                    </label>
                    <label className="field">
                      <span>Target format</span>
                      <select className="input" value={details.target_aspect ?? ""} onChange={(event) => setDetails({ ...details, target_aspect: event.target.value })}>
                        <option value="">Any</option>
                        {["9:16", "4:5", "1:1", "16:9"].map((aspect) => <option key={aspect} value={aspect}>{aspect}</option>)}
                      </select>
                    </label>
                    {detail("prompt", "Prompt used (checked for quality)", "", "textarea")}
                  </>
                )}
                {(stage === "script" || stage === "audio") && detail("target_seconds", "Target length (seconds)", "30")}
                {stage === "audio" && (
                  <label className="field">
                    <span>Loudness target</span>
                    <select className="input" value={details.loudness_target ?? ""} onChange={(event) => setDetails({ ...details, loudness_target: event.target.value })}>
                      <option value="">Automatic</option>
                      <option value="digital">Online platforms (-14 LUFS)</option>
                      <option value="broadcast_ebu">Broadcast EBU R128 (-23 LUFS)</option>
                      <option value="broadcast_atsc">Broadcast ATSC A/85 (-24 LKFS)</option>
                    </select>
                  </label>
                )}
                <label className="studio-check-label field-full">
                  <input type="checkbox" checked={runAi} onChange={(event) => setRunAi(event.target.checked)} />
                  Run the AI review too (uses the AI provider, capped per call; without a key the scores stay not verified)
                </label>
              </div>
              <div className="button-row">
                <button type="button" className="btn" disabled={!!busy || !projectId || !title.trim() || (!files.length && !text.trim())} onClick={() => void submit()}>
                  {busy && busy !== "open" ? busy : "Submit for review"}
                </button>
                <button type="button" className="btn ghost" onClick={() => setMode("list")}>Cancel</button>
              </div>
            </div>
          )}
          {mode === "list" && selected && (
            <StageReviewDetail review={selected} currentUser={currentUser} onChange={(review) => { setSelected(review); void loadList(); }}
              onOpenVersion={(id) => void open(id)} />
          )}
          {mode === "list" && !selected && (
            <div className="card">
              <p className="small muted">Choose a submission on the left{canSubmit ? ", or submit a new one" : ""}.</p>
              {definition && (
                <details className="studio-rubric">
                  <summary>What is scored ({definition.rubric.criteria.length} parameters)</summary>
                  <ul>
                    {definition.rubric.criteria.map((criterion) => (
                      <li key={criterion.id}><b>{criterion.label}</b> ({criterion.weight}%{criterion.mandatory ? ", mandatory" : ""}): {criterion.question}</li>
                    ))}
                  </ul>
                </details>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
