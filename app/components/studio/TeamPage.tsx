"use client";

import { useEffect, useState } from "react";
import type { AuthUserResponse } from "../../lib/api";
import { canSeeTeam, getMyQuality, getTeamQuality, scoreText, type TeamReport } from "../../lib/studio";
import { percent } from "../../lib/insights";

type Props = { currentUser: AuthUserResponse | null; demoMode: boolean };

function Sparkline({ points }: { points: { week: string; average: number }[] }) {
  if (points.length < 2) return <span className="small muted">Not enough weeks yet</span>;
  const width = 120;
  const height = 28;
  const min = Math.min(...points.map((p) => p.average), 6);
  const max = Math.max(...points.map((p) => p.average), 10);
  const path = points.map((p, i) => `${(i / (points.length - 1)) * width},${height - ((p.average - min) / (max - min || 1)) * height}`).join(" ");
  return (
    <svg className="studio-spark" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Weekly average from ${points[0].average} to ${points[points.length - 1].average}`}>
      <polyline points={path} fill="none" stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export default function TeamPage({ currentUser }: Props) {
  const manager = canSeeTeam(currentUser?.role);
  const [days, setDays] = useState(90);
  const [report, setReport] = useState<TeamReport | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    (manager ? getTeamQuality(days) : getMyQuality(days))
      .then(setReport)
      .catch((loadError) => setError(loadError instanceof Error ? loadError.message : "The report could not be loaded."));
  }, [days, manager]);

  const top = report?.summary.top_correction_areas ?? [];
  const most = Math.max(1, ...top.map((item) => item.count));

  return (
    <section className="insights-page studio-page" aria-label="Team quality">
      <div className="projects-toolbar insights-toolbar">
        <p className="small muted">{report?.caveat}</p>
        <label className="field studio-inline">
          <span>Period</span>
          <select className="input" value={days} onChange={(event) => setDays(Number(event.target.value))}>
            <option value={30}>30 days</option>
            <option value={90}>90 days</option>
            <option value={180}>180 days</option>
          </select>
        </label>
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
      {report && (
        <>
          <div className="studio-kpis">
            <div className="card"><span className="small muted">Assets reviewed</span><b>{report.summary.assets_reviewed}</b></div>
            <div className="card"><span className="small muted">First-pass approval</span><b>{percent(report.summary.first_pass_rate)}</b></div>
            <div className="card"><span className="small muted">Average score</span><b>{scoreText(report.summary.average_score)}</b></div>
            <div className="card"><span className="small muted">Average revisions</span><b>{report.summary.average_revisions ?? "–"}</b></div>
            <div className="card"><span className="small muted">Open tasks</span><b>{report.summary.open_tasks}</b></div>
          </div>
          {top.length > 0 && (
            <div className="card">
              <h3>Most frequent correction areas</h3>
              <ul className="studio-hbars">
                {top.map((item) => (
                  <li key={item.area}><span>{item.label}</span><span className="studio-hbar"><span style={{ width: `${(item.count / most) * 100}%` }} /></span><b>{item.count}</b></li>
                ))}
              </ul>
            </div>
          )}
          <div className="card">
            <h3>{manager ? "People" : "Your quality"}</h3>
            {report.people.length === 0 ? <p className="small muted">No submissions in this period.</p> : (
              <div className="table-scroll">
                <table className="table table--stack">
                  <thead><tr><th>Person</th><th>Assets</th><th>First pass</th><th>First score</th><th>Final score</th><th>Revisions</th><th>Hours to fix</th><th>Trend</th><th>Recurring problems</th></tr></thead>
                  <tbody>
                    {report.people.map((person) => (
                      <tr key={person.user_id}>
                        <td>{person.name}</td><td>{person.assets}</td><td>{percent(person.first_pass_rate)}</td>
                        <td>{scoreText(person.average_first_score)}</td><td>{scoreText(person.average_final_score)}</td>
                        <td>{person.average_revisions ?? "–"}</td><td>{person.average_hours_to_resolve ?? "–"}</td>
                        <td><Sparkline points={person.trend} /></td>
                        <td>{person.recurring_problems.map((p) => `${p.label} (${p.count})`).join(", ") || "–"}
                          {person.training.length > 0 && <div className="small muted">{person.training[0].suggestion}</div>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
}
