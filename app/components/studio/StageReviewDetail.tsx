"use client";

import { useEffect, useMemo, useState } from "react";
import type { AuthUserResponse } from "../../lib/api";
import {
  approveStage,
  canDirect,
  canManageTasks,
  canSubmitCreative,
  changeText,
  compareStage,
  createStageTasks,
  formatSeconds,
  isValidRating,
  regionStyle,
  rejectStage,
  rerunStageAi,
  saveRatings,
  scoreBarWidth,
  scoreText,
  scoreTone,
  stageAssetUrl,
  stageReportUrl,
  stageStatusLabel,
  type Card,
  type Check,
  type StageComparison,
  type StageReview,
} from "../../lib/studio";

type Props = {
  review: StageReview;
  currentUser: AuthUserResponse | null;
  onChange: (review: StageReview) => void;
  onOpenVersion: (id: string) => void;
};

function copy(text: string) {
  void navigator.clipboard?.writeText(text);
}

export function ScoreBar({ score, benchmark }: { score: number | null; benchmark: number }) {
  return (
    <span className={`studio-bar studio-bar-${scoreTone(score, benchmark)}`} aria-hidden="true">
      <span style={{ width: `${scoreBarWidth(score)}%` }} />
      <i style={{ left: `${scoreBarWidth(benchmark)}%` }} />
    </span>
  );
}

function CardView({ card }: { card: Card }) {
  const prompt = card.prompt ?? card.generation?.prompt ?? null;
  return (
    <article className={`studio-card studio-card-${card.severity}`}>
      <header>
        <span className={`insights-badge severity-${card.severity}`}>{card.severity.replaceAll("_", " ")}</span>
        <strong>{card.title}</strong>
        {card.start_seconds != null && <span className="small muted">{formatSeconds(card.start_seconds)}</span>}
      </header>
      {card.current_score != null && card.required_score != null && (
        <div className="studio-card-scores">
          <span>Current <b>{scoreText(card.current_score)}</b></span>
          <span>Required <b>{scoreText(card.required_score)}</b></span>
          <span>Gap <b>{scoreText(card.gap)}</b></span>
        </div>
      )}
      {card.problem && <p><span className="studio-k">Problem</span> {card.problem}</p>}
      {card.why_it_matters && <p><span className="studio-k">Why it matters</span> {card.why_it_matters}</p>}
      {card.required_correction && <p><span className="studio-k">Correction</span> {card.required_correction}</p>}
      <p className="small"><span className="studio-k">Method</span> {card.method_label}{card.human_check ? " · check by eye" : ""}</p>
      {prompt && (
        <div className="studio-prompt">
          <div className="studio-prompt-head">
            <span>{card.generation ? `Prompt for ${card.generation.model_label}` : "Generation prompt"}</span>
            <button type="button" className="btn ghost small-btn" onClick={() => copy(prompt)}>Copy prompt</button>
          </div>
          <p>{prompt}</p>
          {card.generation?.negative_prompt && <p className="small muted">Negative prompt: {card.generation.negative_prompt}</p>}
          {card.generation?.note && <p className="small muted">{card.generation.note}</p>}
        </div>
      )}
      {card.inpainting && <p className="small"><span className="studio-k">Local fix</span> {card.inpainting}</p>}
    </article>
  );
}

function ImageGrid({ review, check }: { review: StageReview; check: Check }) {
  const regions = review.rubric.extras?.regions ?? [];
  const labels = check.measured.labels ?? {};
  const ranking = review.checks.find((c) => c.check_id === "variant_ranking")?.measured.ranking ?? [];
  const readiness = review.checks.find((c) => c.check_id === "image_to_video")?.measured.readiness ?? {};
  const images = review.assets.filter((asset) => asset.media_type.startsWith("image/"));
  return (
    <div className="studio-images">
      {images.map((asset, index) => {
        const rank = ranking.find((item) => item.asset_id === asset.id);
        const measures = (check.measured.images ?? {})[asset.id];
        return (
          <figure key={asset.id} className="studio-image">
            <div className="studio-image-frame">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={stageAssetUrl(review.id, asset.id)} alt={labels[asset.id] ?? asset.filename} loading="lazy" />
              {regions.filter((region) => region.image === index + 1).map((region, regionIndex) => {
                const style = regionStyle(region.box);
                return style ? (
                  <span key={regionIndex} className="studio-region" style={style} title={region.problem}>
                    <em>{region.label}</em>
                  </span>
                ) : null;
              })}
            </div>
            <figcaption>
              <strong>{labels[asset.id] ?? asset.filename}</strong>
              {rank && (
                <span className="small">
                  <span className="insights-chip">#{rank.rank} of {ranking.length}</span>{" "}
                  {rank.reference_match != null ? `reference match ${rank.reference_match.toFixed(1)}/10 · overall ${rank.overall.toFixed(1)}` : "no locked reference yet"}
                </span>
              )}
              {measures && <span className="small muted">{measures.width}×{measures.height} · {measures.aspect} · sharpness {measures.sharpness}</span>}
              {readiness[asset.id] && (
                <span className={`small ${readiness[asset.id].ready ? "studio-ok" : "studio-warn"}`}>
                  {readiness[asset.id].ready ? "Ready for image-to-video" : "Not ready for image-to-video"}
                </span>
              )}
            </figcaption>
          </figure>
        );
      })}
    </div>
  );
}

function StageChecks({ review }: { review: StageReview }) {
  return (
    <div className="studio-checks">
      {review.checks.map((check, index) => {
        const measured = check.measured ?? {};
        return (
          <section key={`${check.check_id}-${index}`} className="studio-check">
            <h4>{check.check_id.replaceAll("_", " ")} <span className={`small studio-status-${check.status}`}>{check.status.replaceAll("_", " ")}</span></h4>
            <p className="small muted">{check.message}</p>
            {check.check_id === "image_quality" && <ImageGrid review={review} check={check} />}
            {check.check_id === "sheet_completeness" && (
              <ul className="studio-views">
                {(measured.required_views ?? []).map((view) => (
                  <li key={view.view} className={view.present ? "studio-ok" : "studio-warn"}>{view.present ? "✓" : "✗"} {view.label}</li>
                ))}
              </ul>
            )}
            {check.check_id === "script_checks" && (
              <div className="table-scroll">
                <table className="table table--stack studio-shotlist">
                  <thead><tr><th>Shot</th><th>Visual</th><th>Audio</th><th>On screen</th><th>AI risk</th></tr></thead>
                  <tbody>
                    {(measured.scenes ?? []).flatMap((scene) => scene.shots.map((shot) => (
                      <tr key={shot.shot}>
                        <td>{shot.shot}</td><td>{shot.visual}</td><td>{shot.audio ?? ""}</td><td>{shot.on_screen_text ?? ""}</td>
                        <td>{shot.ai_risks.join(", ").replaceAll("_", " ")}</td>
                      </tr>
                    )))}
                  </tbody>
                </table>
              </div>
            )}
            {check.check_id === "idea_checks" && (measured.similar_work?.length ?? 0) > 0 && (
              <p className="small">Similar past work: {(measured.similar_work ?? []).map((item) => `${item.title} (${Math.round(item.similarity * 100)}%)`).join(", ")}</p>
            )}
            {check.check_id === "idea_checks" && (measured.ai_risks?.length ?? 0) > 0 && (
              <ul className="small">{(measured.ai_risks ?? []).map((risk) => <li key={risk.risk}>{risk.advice}</li>)}</ul>
            )}
            {check.check_id === "audio_quality" && Object.entries(measured.tracks ?? {}).map(([id, track]) => (
              <dl key={id} className="studio-measures">
                <div><dt>Length</dt><dd>{track.duration_seconds}s</dd></div>
                <div><dt>Loudness</dt><dd>{track.integrated_lufs ?? "–"} LUFS</dd></div>
                <div><dt>True peak</dt><dd>{track.true_peak_dbtp ?? "–"} dBTP</dd></div>
                <div><dt>Range</dt><dd>{track.loudness_range_lu ?? "–"} LU</dd></div>
                <div><dt>Speech</dt><dd>{track.transcript ? `${track.speaking_rate?.words_per_second} words/s (${track.speaking_rate?.verdict})` : "Not transcribed"}</dd></div>
                {track.script_comparison && <div><dt>Matches script</dt><dd>{Math.round(track.script_comparison.match_ratio * 100)}%</dd></div>}
              </dl>
            ))}
            {check.check_id === "prompt_quality" && (
              <p className="small">Prompt score {measured.score}/10. {(measured.suggestions ?? []).slice(0, 3).join(" ")}</p>
            )}
            {check.findings.length > 0 && check.check_id !== "image_quality" && (
              <ul className="studio-findings">
                {check.findings.map((finding, findingIndex) => (
                  <li key={findingIndex}><span className={`insights-badge severity-${finding.severity}`}>{finding.severity.replaceAll("_", " ")}</span> {finding.title}</li>
                ))}
              </ul>
            )}
          </section>
        );
      })}
    </div>
  );
}

function Extras({ review }: { review: StageReview }) {
  const extras = review.rubric.extras ?? {};
  const original = (review.extracted_text ?? review.text ?? "").split("\n");
  if (!Object.keys(extras).length) return null;
  return (
    <section className="card studio-extras">
      <h3>AI suggestions</h3>
      {extras.why_it_works && <p><span className="studio-k">Why it works</span> {extras.why_it_works}</p>}
      {extras.business_fit && <p><span className="studio-k">Business fit</span> {extras.business_fit}</p>}
      {extras.originality_gaps && <p><span className="studio-k">Originality</span> {extras.originality_gaps}</p>}
      {Array.isArray(extras.scene_notes) && extras.scene_notes.length > 0 && (
        <><h4>Scene notes</h4><ul>{extras.scene_notes.map((item) => <li key={item}>{item}</li>)}</ul></>
      )}
      {Array.isArray(extras.line_notes) && extras.line_notes.length > 0 && (
        <><h4>Notes on the recording</h4><ul>{extras.line_notes.map((item) => <li key={item}>{item}</li>)}</ul></>
      )}
      {Array.isArray(extras.production_challenges) && extras.production_challenges.length > 0 && (
        <><h4>Production challenges</h4><ul>{extras.production_challenges.map((item) => <li key={item}>{item}</li>)}</ul></>
      )}
      {Array.isArray(extras.alternatives) && extras.alternatives.length > 0 && (
        <><h4>Three alternative directions</h4><ol>{extras.alternatives.map((item) => <li key={item}>{item}</li>)}</ol></>
      )}
      {extras.improved_version && <><h4>Improved version</h4><p>{extras.improved_version}</p></>}
      {Array.isArray(extras.alternative_hooks) && extras.alternative_hooks.length > 0 && (
        <><h4>Alternative hooks</h4><ol>{extras.alternative_hooks.map((item) => <li key={item}>{item}</li>)}</ol></>
      )}
      {Array.isArray(extras.line_edits) && extras.line_edits.length > 0 && (
        <>
          <h4>Corrected lines (original kept)</h4>
          <div className="studio-diff">
            {extras.line_edits.map((edit) => (
              <div key={`${edit.line}-${edit.suggested}`} className="studio-diff-row">
                <span className="small muted">Line {edit.line}</span>
                <del>{edit.original || original[edit.line - 1] || ""}</del>
                <ins>{edit.suggested}</ins>
                <span className="small muted">{edit.reason}</span>
              </div>
            ))}
          </div>
        </>
      )}
      {extras.corrected_prompt && (
        <div className="studio-prompt">
          <div className="studio-prompt-head"><span>Corrected generation prompt</span>
            <button type="button" className="btn ghost small-btn" onClick={() => copy(extras.corrected_prompt ?? "")}>Copy prompt</button></div>
          <p>{extras.corrected_prompt}</p>
        </div>
      )}
    </section>
  );
}

type Draft = Record<string, { rating: string; evidence: string; fix: string; na: boolean; reason: string }>;

export default function StageReviewDetail({ review, currentUser, onChange, onOpenVersion }: Props) {
  const role = currentUser?.role;
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [scoring, setScoring] = useState(false);
  const [draft, setDraft] = useState<Draft>({});
  const [comparison, setComparison] = useState<StageComparison | null>(null);
  const [note, setNote] = useState("");
  const closed = ["approved", "superseded", "rejected"].includes(review.status);
  const benchmark = review.benchmark_result;

  useEffect(() => {
    setComparison(null);
    setScoring(false);
    if (review.version > 1) {
      compareStage(review.id).then(setComparison).catch(() => setComparison(null));
    }
  }, [review.id, review.version]);

  const parameterMap = useMemo(() => new Map(benchmark.parameters.map((p) => [p.criterion_id, p])), [benchmark.parameters]);

  async function act(label: string, run: () => Promise<StageReview | void>, done?: string) {
    setBusy(label);
    setError("");
    setMessage("");
    try {
      const result = await run();
      if (result) onChange(result);
      if (done) setMessage(done);
    } catch (actionError) {
      setError(actionError instanceof Error ? actionError.message : "That did not work.");
    } finally {
      setBusy("");
    }
  }

  function startScoring() {
    const next: Draft = {};
    for (const criterion of review.rubric.criteria) {
      next[criterion.criterion_id] = {
        rating: criterion.rating != null ? String(criterion.rating) : "",
        evidence: criterion.evidence?.[0] ?? "",
        fix: criterion.suggested_fix ?? "",
        na: criterion.applicable === false,
        reason: criterion.not_applicable_reason ?? "",
      };
    }
    setDraft(next);
    setScoring(true);
  }

  async function submitScores() {
    const ratings: Record<string, unknown>[] = [];
    for (const [criterionId, value] of Object.entries(draft)) {
      if (value.na) {
        ratings.push({ criterion_id: criterionId, not_applicable: true, reason: value.reason });
      } else if (value.rating.trim() !== "") {
        const rating = Number(value.rating);
        if (!isValidRating(rating)) {
          setError("Ratings run from 0 to 10 in steps of 0.5.");
          return;
        }
        ratings.push({ criterion_id: criterionId, rating, evidence: value.evidence, suggested_fix: value.fix });
      }
    }
    if (!ratings.length) return;
    await act("score", () => saveRatings(review.id, ratings), "Scores saved.");
    setScoring(false);
  }

  return (
    <div className="studio-detail">
      <header className="card studio-head">
        <div>
          <p className="small muted">{review.stage_label} · {review.project_name}</p>
          <h2>{review.title} <span className="muted">v{review.version}</span></h2>
          <p className="small"><span className={`insights-badge studio-state-${review.status}`}>{stageStatusLabel(review.status)}</span>
            {review.created_by && <> · submitted by {review.created_by}</>}
            {review.approved_by && <> · approved by {review.approved_by}</>}</p>
        </div>
        <div className={`studio-score studio-score-${scoreTone(benchmark.overall_score, benchmark.benchmark)}`}>
          <span className="studio-score-value">{scoreText(benchmark.overall_score)}</span>
          <span className="small">/ 10 · benchmark {benchmark.benchmark.toFixed(1)}</span>
          <span className="small"><b>{benchmark.status_label}</b></span>
        </div>
      </header>
      {error && <p className="error-message" role="alert">{error}</p>}
      {message && <p className="success-message" role="status">{message}</p>}

      <section className="card">
        <div className="studio-row-between">
          <h3>Parameters</h3>
          <span className="small muted">{benchmark.passed_count} passed · {benchmark.below_count} below · {benchmark.not_verified_count} not verified
            {review.ai_status !== "complete" && ` · AI review: ${review.ai_status.replaceAll("_", " ")}`}</span>
        </div>
        {review.ai_message && review.ai_status !== "complete" && <p className="small muted">{review.ai_message}</p>}
        <div className="studio-params">
          {review.rubric.criteria.map((criterion) => {
            const parameter = parameterMap.get(criterion.criterion_id);
            return (
              <div key={criterion.criterion_id} className="studio-param">
                <span className="studio-param-label">{criterion.label}{criterion.mandatory && <em className="studio-mandatory">mandatory</em>}
                  <span className="small muted">{criterion.weight}%</span></span>
                <ScoreBar score={parameter?.score ?? null} benchmark={benchmark.benchmark} />
                <span className="studio-param-score">{parameter?.status === "not_applicable" ? "N/A" : scoreText(parameter?.score)}</span>
              </div>
            );
          })}
        </div>
        {benchmark.blockers.length > 0 && (
          <div className="studio-blockers">
            <strong>{review.benchmark_mode === "enforced" ? "Blocks approval" : "Before approval (advisory mode)"}</strong>
            <ul>{benchmark.blockers.map((blocker) => <li key={blocker}>{blocker}</li>)}</ul>
          </div>
        )}
        <div className="button-row">
          {canSubmitCreative(role) && !closed && (
            <button type="button" className="btn ghost" disabled={!!busy} onClick={() => void act("ai", () => rerunStageAi(review.id), "AI review finished.")}>
              {busy === "ai" ? "Running…" : "Run AI review"}
            </button>
          )}
          {canDirect(role) && !closed && (
            <button type="button" className="btn ghost" onClick={() => (scoring ? setScoring(false) : startScoring())}>
              {scoring ? "Close scoring" : "Score by hand"}
            </button>
          )}
          <a className="btn ghost" href={stageReportUrl(review.id)}>PDF report</a>
        </div>
        {scoring && (
          <div className="studio-scoring">
            <p className="small muted">Ratings 0 to 10 in steps of 0.5. Every rating needs evidence. Mark a parameter not applicable only with a reason.</p>
            {review.rubric.criteria.map((criterion) => {
              const value = draft[criterion.criterion_id];
              if (!value) return null;
              const set = (patch: Partial<typeof value>) => setDraft({ ...draft, [criterion.criterion_id]: { ...value, ...patch } });
              return (
                <fieldset key={criterion.criterion_id} className="studio-score-row">
                  <legend>{criterion.label}{criterion.mandatory ? " (mandatory)" : ""}</legend>
                  <label className="field"><span>Rating</span>
                    <input className="input" inputMode="decimal" value={value.rating} disabled={value.na} onChange={(event) => set({ rating: event.target.value })} /></label>
                  <label className="field"><span>Evidence</span>
                    <input className="input" value={value.evidence} disabled={value.na} onChange={(event) => set({ evidence: event.target.value })} /></label>
                  <label className="field"><span>Fix</span>
                    <input className="input" value={value.fix} disabled={value.na} onChange={(event) => set({ fix: event.target.value })} /></label>
                  <label className="studio-check-label"><input type="checkbox" checked={value.na} onChange={(event) => set({ na: event.target.checked })} /> Not applicable</label>
                  {value.na && <input className="input" placeholder="Reason" value={value.reason} onChange={(event) => set({ reason: event.target.value })} />}
                </fieldset>
              );
            })}
            <button type="button" className="btn" disabled={busy === "score"} onClick={() => void submitScores()}>Save scores</button>
          </div>
        )}
      </section>

      {review.cards.length > 0 && (
        <section className="card">
          <div className="studio-row-between">
            <h3>Corrections ({review.cards.length})</h3>
            {canManageTasks(role) && !closed && (
              <button type="button" className="btn ghost" disabled={!!busy}
                onClick={() => void act("tasks", async () => {
                  const result = await createStageTasks(review.id);
                  setMessage(`${result.created} revision task(s) created.`);
                })}>Create revision tasks</button>
            )}
          </div>
          <div className="studio-cards">{review.cards.map((card) => <CardView key={card.id} card={card} />)}</div>
        </section>
      )}

      <Extras review={review} />

      <section className="card">
        <h3>Checks</h3>
        <StageChecks review={review} />
      </section>

      {(review.extracted_text || review.text) && (
        <section className="card">
          <h3>Submitted text</h3>
          <pre className="studio-text">{review.extracted_text || review.text}</pre>
        </section>
      )}

      <section className="card">
        <h3>Versions</h3>
        {comparison?.has_previous && (
          <p className="small">Since v{comparison.previous_version}: overall {scoreText(comparison.overall_before)} → {scoreText(comparison.overall_after)}
            {" "}· {comparison.checks_fixed} check problem(s) fixed, {comparison.checks_new} new, {comparison.checks_remaining} remaining.
            {(comparison.parameters ?? []).filter((row) => row.change).slice(0, 6).map((row) => ` ${row.label} ${changeText(row.change)}.`).join("")}</p>
        )}
        <ul className="studio-history">
          {review.history.map((item) => (
            <li key={item.id}>
              <button type="button" className={`insights-list-item ${item.id === review.id ? "active" : ""}`} onClick={() => onOpenVersion(item.id)}>
                <strong>v{item.version}</strong> <span>{stageStatusLabel(item.status)}</span> <span className="muted">{scoreText(item.overall_score)}</span>
              </button>
            </li>
          ))}
        </ul>
      </section>

      {canDirect(role) && !closed && (
        <section className="card">
          <h3>Decision</h3>
          {!review.can_approve && <p className="small studio-warn">{review.approval_blockers.join(" ")}</p>}
          <label className="field"><span>Note</span>
            <textarea className="textarea" value={note} onChange={(event) => setNote(event.target.value)} placeholder="Reason, or what to keep in mind" /></label>
          <div className="button-row">
            <button type="button" className="btn" disabled={!review.can_approve || !!busy}
              onClick={() => void act("approve", () => approveStage(review.id, { note: note || null, lock_reference: true }),
                review.stage === "script" ? "Approved. The script is locked and now the approved script for video reviews." : "Approved and locked as a project reference.")}>
              Approve and lock
            </button>
            <button type="button" className="btn ghost" disabled={!note.trim() || !!busy}
              onClick={() => void act("reject", () => rejectStage(review.id, note), "Rejected.")}>Reject</button>
          </div>
        </section>
      )}
      {review.decision_note && closed && <p className="small muted">Decision note: {review.decision_note}</p>}
    </div>
  );
}
