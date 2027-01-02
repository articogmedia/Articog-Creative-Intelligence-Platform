"use client";

import { useEffect, useState } from "react";
import {
  canManageTasks,
  createConsistencyTasks,
  createJobTasks,
  formatSeconds,
  getJobBenchmark,
  jobMarkersUrl,
  jobReportUrl,
  runConsistency,
  scoreText,
  scoreTone,
  type BenchmarkResult,
  type ConsistencyResult,
} from "../../lib/studio";
import { ScoreBar } from "./StageReviewDetail";

type Props = { jobId: string; role: string | null; onSeek: (seconds: number) => void };

const MODELS = ["seedance", "kling", "veo", "sora", "runway", "other"];

export default function JobQualityCard({ jobId, role, onSeek }: Props) {
  const [result, setResult] = useState<BenchmarkResult | null>(null);
  const [consistency, setConsistency] = useState<ConsistencyResult | null>(null);
  const [model, setModel] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const manager = canManageTasks(role);

  useEffect(() => {
    setResult(null);
    setConsistency(null);
    getJobBenchmark(jobId).then(setResult).catch(() => setResult(null));
  }, [jobId]);

  async function act(key: string, action: () => Promise<void>) {
    setBusy(key);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (actionError) {
      setError(actionError instanceof Error ? actionError.message : "That did not work.");
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="card studio-job">
      <div className="insights-verdict-head">
        <div>
          <h3 className="section-title">Articog benchmark</h3>
          <p className="small muted">{result ? `${result.mode === "enforced" ? "Enforced" : "Advisory"} · pass mark ${result.benchmark.toFixed(1)} overall and on every mandatory parameter` : "Calculated from the creative ratings."}</p>
        </div>
        {result && (
          <div className={`studio-score studio-score-${scoreTone(result.overall_score, result.benchmark)}`}>
            <span className="studio-score-value">{scoreText(result.overall_score)}</span>
            <span className="small"><b>{result.status_label}</b></span>
          </div>
        )}
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
      {message && <p className="success-message" role="status">{message}</p>}
      {result && result.parameters.length > 0 && (
        <div className="studio-params">
          {result.parameters.map((parameter) => (
            <div key={parameter.criterion_id} className="studio-param">
              <span className="studio-param-label">{parameter.label}{parameter.mandatory && <em className="studio-mandatory">mandatory</em>}</span>
              <ScoreBar score={parameter.score} benchmark={result.benchmark} />
              <span className="studio-param-score">{parameter.status === "not_applicable" ? "N/A" : scoreText(parameter.score)}</span>
            </div>
          ))}
        </div>
      )}
      {result && result.blockers.length > 0 && (
        <div className="studio-blockers">
          <strong>{result.mode === "enforced" ? "Blocks approval" : "Before approval (advisory mode)"}</strong>
          <ul>{result.blockers.slice(0, 8).map((blocker) => <li key={blocker}>{blocker}</li>)}</ul>
        </div>
      )}
      <div className="button-row studio-job-actions">
        {manager && (
          <>
            <select className="select" aria-label="Write correction prompts for" value={model} onChange={(event) => setModel(event.target.value)}>
              <option value="">Prompts for: any tool</option>
              {MODELS.map((item) => <option key={item} value={item}>Prompts for: {item}</option>)}
            </select>
            <button type="button" className="btn ghost" disabled={!!busy}
              onClick={() => void act("tasks", async () => {
                const created = await createJobTasks(jobId, model || null);
                setMessage(`${created.created} revision task(s) created. Open Revision tasks to assign them.`);
              })}>Create revision tasks</button>
          </>
        )}
        <button type="button" className="btn ghost" disabled={!!busy}
          onClick={() => void act("consistency", async () => setConsistency(await runConsistency(jobId)))}>
          {busy === "consistency" ? "Checking…" : "Check against locked references"}
        </button>
      </div>
      {consistency && (
        <div className="studio-consistency">
          <p className="small muted">{consistency.references_used} locked reference image(s) · {consistency.local_embedder ? "built-in visual matcher (a stronger model can be switched on)" : consistency.embedder}</p>
          <div className="table-scroll">
            <table className="table table--stack insights-compact-table">
              <thead><tr><th>Shot</th><th>Time</th><th>Inside the shot</th><th>Closest reference</th></tr></thead>
              <tbody>
                {consistency.shots.map((shot) => (
                  <tr key={shot.shot}>
                    <td>{shot.shot}</td>
                    <td><button type="button" className="btn ghost small-btn" onClick={() => onSeek(shot.start)}>{formatSeconds(shot.start)}-{formatSeconds(shot.end)}</button></td>
                    <td>{shot.inside_shot_similarity == null ? "–" : `${Math.round(shot.inside_shot_similarity * 100)}%`}</td>
                    <td>{shot.matches[0] ? `${shot.matches[0].name} ${Math.round(shot.matches[0].similarity * 100)}%` : "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {consistency.findings.length > 0 ? (
            <>
              <ul className="studio-findings">
                {consistency.findings.map((finding, index) => (
                  <li key={index}><span className={`insights-badge severity-${finding.severity}`}>{finding.severity.replaceAll("_", " ")}</span> {finding.title}</li>
                ))}
              </ul>
              {manager && (
                <button type="button" className="btn ghost" disabled={!!busy}
                  onClick={() => void act("ctasks", async () => {
                    const created = await createConsistencyTasks(jobId, model || null);
                    setMessage(`${created.created} consistency task(s) created.`);
                  })}>Create tasks for these shots</button>
              )}
            </>
          ) : <p className="small studio-ok">No shot drifted from the locked references.</p>}
        </div>
      )}
      <div className="studio-exports">
        <span className="small muted">Export review notes:</span>
        <a className="btn ghost small-btn" href={jobReportUrl(jobId)}>PDF report</a>
        <a className="btn ghost small-btn" href={jobMarkersUrl(jobId, "resolve_edl")}>DaVinci Resolve markers (EDL)</a>
        <a className="btn ghost small-btn" href={jobMarkersUrl(jobId, "premiere_xml")}>Premiere Pro markers (XML)</a>
        <a className="btn ghost small-btn" href={jobMarkersUrl(jobId, "csv")}>CSV</a>
      </div>
    </div>
  );
}
