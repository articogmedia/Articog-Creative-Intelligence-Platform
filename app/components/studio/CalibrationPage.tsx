"use client";

import { useEffect, useMemo, useState } from "react";
import { getRubrics, type AuthUserResponse, type RubricProfileResponse } from "../../lib/api";
import {
  adjudicateCalibrationCase,
  calibrationExportUrl,
  canCalibrate,
  createCalibrationCase,
  deleteCalibrationCase,
  getCalibrationCases,
  getCalibrationReport,
  getStages,
  isValidRating,
  rateCalibrationCase,
  type CalibrationCase,
  type CalibrationReport,
  type StagesResponse,
} from "../../lib/studio";

type Props = { currentUser: AuthUserResponse | null; demoMode: boolean };

const METRIC_LABELS: Record<string, string> = {
  must_fix_recall: "Must-fix problems the AI catches",
  critical_precision: "Critical flags that are real",
  false_alarms_per_30s: "False alarms per 30 seconds",
  agreement_within_one_point: "AI within one point of the agreed score",
  benchmark_enforcement: "Approval rules applied correctly",
  timestamp_accuracy: "Timestamps within the problem",
};

export default function CalibrationPage({ currentUser, demoMode }: Props) {
  const canManage = canCalibrate(currentUser?.role) && !demoMode;
  const [cases, setCases] = useState<CalibrationCase[]>([]);
  const [report, setReport] = useState<CalibrationReport | null>(null);
  const [rubrics, setRubrics] = useState<RubricProfileResponse[]>([]);
  const [stages, setStages] = useState<StagesResponse | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [ratings, setRatings] = useState<Record<string, string>>({});
  const [form, setForm] = useState({ name: "", subject_type: "job" as "job" | "stage_review", subject_id: "", tags: "" });
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function load() {
    try {
      const [list, summary] = await Promise.all([getCalibrationCases(), getCalibrationReport()]);
      setCases(list);
      setReport(summary);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Calibration data could not be loaded.");
    }
  }

  useEffect(() => {
    void load();
    getRubrics().then(setRubrics).catch(() => undefined);
    getStages().then(setStages).catch(() => undefined);
  }, []);

  const selected = cases.find((item) => item.id === selectedId) ?? null;

  const criteria = useMemo(() => {
    if (!selected) return [];
    const stage = stages?.stages.find((item) => item.id === selected.rubric_id);
    if (stage) return stage.rubric.criteria.map((c) => ({ id: c.id, label: c.label }));
    const versions = rubrics.filter((item) => item.rubric_id === selected.rubric_id);
    const newest = versions.sort((a, b) => b.version - a.version)[0];
    return newest ? newest.criteria.map((c) => ({ id: c.id, label: c.label })) : [];
  }, [selected, stages, rubrics]);

  useEffect(() => {
    if (!selected) return;
    const mine = selected.reviewers.find((item) => item.user_id === currentUser?.id)?.ratings ?? {};
    setRatings(Object.fromEntries(Object.entries(mine).map(([k, v]) => [k, String(v)])));
  }, [selected, currentUser?.id]);

  function collect(): Record<string, number> | null {
    const values: Record<string, number> = {};
    for (const [key, value] of Object.entries(ratings)) {
      if (!value.trim()) continue;
      const number = Number(value);
      if (!isValidRating(number)) {
        setError("Ratings run from 0 to 10 in steps of 0.5.");
        return null;
      }
      values[key] = number;
    }
    return Object.keys(values).length ? values : null;
  }

  async function run(action: () => Promise<unknown>, done: string) {
    setError("");
    setMessage("");
    try {
      await action();
      setMessage(done);
      await load();
    } catch (actionError) {
      setError(actionError instanceof Error ? actionError.message : "That did not work.");
    }
  }

  return (
    <section className="insights-page studio-page" aria-label="AI calibration">
      <div className="projects-toolbar insights-toolbar">
        <p className="small muted">{report?.summary.note ?? "Compare the AI with your creative directors on videos you have already judged."}</p>
        {canManage && <a className="btn ghost" href={calibrationExportUrl}>Export promptfoo test set</a>}
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
      {message && <p className="success-message" role="status">{message}</p>}
      {report && (
        <div className="studio-two">
          <div className="card">
            <h3>Targets</h3>
            <table className="table insights-compact-table">
              <thead><tr><th>Measure</th><th>Target</th><th>Measured</th><th></th></tr></thead>
              <tbody>
                {report.summary.metrics.map((metric) => (
                  <tr key={metric.metric}>
                    <td>{METRIC_LABELS[metric.metric] ?? metric.metric}</td><td>{metric.target}</td><td>{metric.measured ?? "–"}</td>
                    <td className={metric.met == null ? "muted" : metric.met ? "studio-ok" : "studio-warn"}>{metric.met == null ? "No data" : metric.met ? "Met" : "Not met"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="small muted">{report.summary.cases} case(s), {report.summary.cases_with_ai} with AI ratings.
              {report.summary.inter_rater.rated_pairs > 0 && ` Reviewers agree within one point on ${Math.round((report.summary.inter_rater.within_one_point ?? 0) * 100)}% of ${report.summary.inter_rater.rated_pairs} shared ratings.`}</p>
          </div>
          <div className="card">
            <h3>Benchmark gate self-test</h3>
            <p className="small muted">Fixed cases that check the approval rules themselves. {Math.round(report.benchmark_gate.pass_rate * 100)}% correct.</p>
            <ul className="studio-gate">
              {report.benchmark_gate.cases.map((item) => (
                <li key={item.name} className={item.correct ? "studio-ok" : "studio-warn"}>{item.correct ? "✓" : "✗"} {item.name}
                  <span className="small muted"> (expected {item.expected_pass ? "pass" : "fail"})</span></li>
              ))}
            </ul>
          </div>
        </div>
      )}
      <div className="insights-split">
        <nav className="card insights-list" aria-label="Calibration cases">
          {cases.length === 0 && <p className="small muted">No cases yet.</p>}
          {cases.map((item) => (
            <button key={item.id} type="button" className={`insights-list-item ${item.id === selectedId ? "active" : ""}`} onClick={() => setSelectedId(item.id)}>
              <strong>{item.name}</strong>
              <span className="small muted">{item.rubric_id.replaceAll("_", " ")} · {item.reviewers.length} reviewer(s){item.disputes.length ? ` · ${item.disputes.length} to settle` : ""}</span>
            </button>
          ))}
        </nav>
        <div className="insights-detail">
          {canManage && !selected && (
            <div className="card insights-form">
              <h3>New case</h3>
              <div className="insights-form-grid">
                <label className="field"><span>Name</span><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
                <label className="field"><span>Type</span>
                  <select className="input" value={form.subject_type} onChange={(e) => setForm({ ...form, subject_type: e.target.value as "job" | "stage_review" })}>
                    <option value="job">Video review</option><option value="stage_review">Stage review</option>
                  </select></label>
                <label className="field"><span>{form.subject_type === "job" ? "Review ID" : "Stage review ID"}</span>
                  <input className="input" value={form.subject_id} onChange={(e) => setForm({ ...form, subject_id: e.target.value.trim() })} /></label>
                <label className="field"><span>Tags (comma separated)</span><input className="input" value={form.tags} onChange={(e) => setForm({ ...form, tags: e.target.value })} placeholder="good, weak hook" /></label>
              </div>
              <button type="button" className="btn" disabled={!form.name.trim() || !form.subject_id}
                onClick={() => void run(() => createCalibrationCase({ ...form, tags: form.tags.split(",").map((t) => t.trim()).filter(Boolean) }), "Case added.")}>Add case</button>
              <p className="small muted">Aim for about 30 cases: good, average and weak work, each rated by two creative directors, ideally before they look at each other&apos;s scores.</p>
            </div>
          )}
          {selected && (
            <div className="card insights-form">
              <div className="studio-row-between"><h3>{selected.name}</h3>
                <button type="button" className="btn ghost small-btn" onClick={() => setSelectedId("")}>Close</button></div>
              <p className="small muted">{selected.subject_type === "job" ? "Video review" : "Stage review"} {selected.subject_id}{selected.tags.length ? ` · ${selected.tags.join(", ")}` : ""}</p>
              {criteria.length === 0 ? <p className="small muted">The rubric for this case could not be loaded.</p> : (
                <div className="table-scroll">
                  <table className="table table--stack">
                    <thead><tr><th>Parameter</th>{selected.reviewers.map((r) => <th key={r.user_id}>{r.name}</th>)}<th>Agreed</th>{canManage && <th>Your rating</th>}</tr></thead>
                    <tbody>
                      {criteria.map((criterion) => {
                        const disputed = selected.disputes.some((d) => d.criterion_id === criterion.id);
                        return (
                          <tr key={criterion.id} className={disputed ? "studio-disputed" : ""}>
                            <td>{criterion.label}{disputed && <span className="small studio-warn"> · settle</span>}</td>
                            {selected.reviewers.map((r) => <td key={r.user_id}>{r.ratings[criterion.id] ?? "–"}</td>)}
                            <td>{selected.reference[criterion.id] ?? "–"}</td>
                            {canManage && (
                              <td><input className="input studio-rating-input" inputMode="decimal" aria-label={`Your rating for ${criterion.label}`} value={ratings[criterion.id] ?? ""}
                                onChange={(e) => setRatings({ ...ratings, [criterion.id]: e.target.value })} /></td>
                            )}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              {canManage && (
                <div className="button-row">
                  <button type="button" className="btn" onClick={() => { const v = collect(); if (v) void run(() => rateCalibrationCase(selected.id, v), "Your ratings were saved."); }}>Save my ratings</button>
                  {selected.disputes.length > 0 && (
                    <button type="button" className="btn ghost" onClick={() => { const v = collect(); if (v) void run(() => adjudicateCalibrationCase(selected.id, v), "Agreed ratings saved."); }}>Save as agreed ratings</button>
                  )}
                  <button type="button" className="btn ghost" onClick={() => void run(async () => { await deleteCalibrationCase(selected.id); setSelectedId(""); }, "Case removed.")}>Remove case</button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
