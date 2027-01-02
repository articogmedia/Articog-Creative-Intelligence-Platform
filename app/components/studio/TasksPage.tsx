"use client";

import { useEffect, useState } from "react";
import type { AuthUserResponse } from "../../lib/api";
import {
  TASK_STATUS_LABELS,
  canManageTasks,
  costText,
  formatSeconds,
  getTasks,
  scoreText,
  updateTask,
  verifyTask,
  type Task,
  type TasksResponse,
} from "../../lib/studio";

type Props = { currentUser: AuthUserResponse | null; demoMode: boolean };

export default function TasksPage({ currentUser, demoMode }: Props) {
  const [data, setData] = useState<TasksResponse | null>(null);
  const [filter, setFilter] = useState<"active" | "mine" | "all">("active");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [verifyJob, setVerifyJob] = useState<Record<string, string>>({});
  const manager = canManageTasks(currentUser?.role) && !demoMode;

  async function load() {
    const query = filter === "mine" ? "?mine=true&status=active" : filter === "active" ? "?status=active" : "";
    try {
      setData(await getTasks(query));
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Tasks could not be loaded.");
    }
  }

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { void load(); }, [filter]);

  async function change(task: Task, body: Record<string, unknown>, done: string) {
    setError("");
    setMessage("");
    try {
      await updateTask(task.id, body);
      setMessage(done);
      await load();
    } catch (changeError) {
      setError(changeError instanceof Error ? changeError.message : "The task could not be updated.");
    }
  }

  async function verify(task: Task) {
    const jobId = (verifyJob[task.id] ?? "").trim();
    if (!jobId) return;
    try {
      const result = await verifyTask(task.id, jobId);
      setMessage(`${task.title}: ${result.verification.detail}`);
      await load();
    } catch (verifyError) {
      setError(verifyError instanceof Error ? verifyError.message : "The task could not be verified.");
    }
  }

  return (
    <section className="insights-page studio-page" aria-label="Revision tasks">
      <div className="projects-toolbar insights-toolbar">
        <div className="studio-tabs" role="tablist" aria-label="Task filter">
          {(["active", "mine", "all"] as const).map((key) => (
            <button key={key} type="button" role="tab" aria-selected={filter === key} className={`btn ghost ${filter === key ? "active" : ""}`} onClick={() => setFilter(key)}>
              {key === "active" ? "Open and to verify" : key === "mine" ? "Assigned to me" : "All"}
            </button>
          ))}
        </div>
        {data && (
          <p className="small muted">
            {Object.entries(data.counts).map(([status, count]) => `${count} ${TASK_STATUS_LABELS[status]?.toLowerCase() ?? status}`).join(" · ") || "No tasks"}
            {data.estimated_open_cost_usd > 0 && ` · estimated regeneration cost $${data.estimated_open_cost_usd.toFixed(2)}`}
          </p>
        )}
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
      {message && <p className="success-message" role="status">{message}</p>}
      {data && data.items.length === 0 && <div className="card"><p className="small muted">No tasks here. Create them from a review&apos;s Insights tab or from a stage review.</p></div>}
      <div className="studio-tasks">
        {data?.items.map((task) => {
          const assignee = task.assignee_user_id === currentUser?.id;
          return (
            <article key={task.id} className={`card studio-task studio-card-${task.severity}`}>
              <header>
                <span className={`insights-badge severity-${task.severity}`}>{task.severity.replaceAll("_", " ")}</span>
                <strong>{task.title}</strong>
                <span className="small muted">{task.project_name}{task.shot_label ? ` · ${task.shot_label}` : ""}
                  {task.start_seconds != null ? ` · ${formatSeconds(task.start_seconds)}${task.end_seconds != null ? `-${formatSeconds(task.end_seconds)}` : ""}` : ""}</span>
              </header>
              <p>{task.problem}</p>
              <p><span className="studio-k">Correction</span> {task.required_correction}</p>
              <p className="small"><span className="studio-k">Method</span> {task.method_label} ({task.method_cost} cost)
                {task.current_score != null && ` · score ${scoreText(task.current_score)} of ${scoreText(task.required_score)}`}
                {task.estimated_cost_usd != null && ` · estimate ${costText(task.estimated_cost_usd)}`}</p>
              {task.prompt && (
                <div className="studio-prompt">
                  <div className="studio-prompt-head"><span>Prompt{task.target_model ? ` for ${task.target_model}` : ""}</span>
                    <button type="button" className="btn ghost small-btn" onClick={() => void navigator.clipboard?.writeText(task.prompt ?? "")}>Copy prompt</button></div>
                  <p>{task.prompt}</p>
                  {task.negative_prompt && <p className="small muted">Negative prompt: {task.negative_prompt}</p>}
                </div>
              )}
              {task.verification_note && <p className="small muted">{task.verification_note}</p>}
              <div className="studio-task-actions">
                <span className="small">{TASK_STATUS_LABELS[task.status] ?? task.status}{task.assignee_name ? ` · ${task.assignee_name}` : " · unassigned"}{task.due_date ? ` · due ${task.due_date}` : ""}</span>
                {manager && (
                  <select className="input" aria-label="Assign to" value={task.assignee_user_id ?? ""}
                    onChange={(event) => void change(task, event.target.value ? { assignee_user_id: event.target.value } : { clear_assignee: true }, "Task assigned.")}>
                    <option value="">Unassigned</option>
                    {data.people.map((person) => <option key={person.id} value={person.id}>{person.name}</option>)}
                  </select>
                )}
                {manager && (
                  <select className="input" aria-label="Prompt for" value={task.target_model ?? ""}
                    onChange={(event) => event.target.value && void change(task, { target_model: event.target.value }, "Prompt rewritten for the chosen tool.")}>
                    <option value="">Generation tool…</option>
                    {["seedance", "kling", "veo", "sora", "runway", "flux", "other"].map((model) => <option key={model} value={model}>{model}</option>)}
                  </select>
                )}
                {(assignee || manager) && task.status === "open" && (
                  <button type="button" className="btn ghost small-btn" onClick={() => void change(task, { status: "in_progress" }, "Started.")}>Start</button>
                )}
                {(assignee || manager) && ["open", "in_progress"].includes(task.status) && (
                  <button type="button" className="btn ghost small-btn" onClick={() => void change(task, { status: "fixed" }, "Marked as fixed; a producer or creative director will verify it.")}>Mark fixed</button>
                )}
                {manager && task.status === "fixed" && (
                  <span className="studio-verify">
                    <input className="input" placeholder="Review ID of the new version" value={verifyJob[task.id] ?? ""} aria-label="Review ID of the new version"
                      onChange={(event) => setVerifyJob({ ...verifyJob, [task.id]: event.target.value })} />
                    <button type="button" className="btn small-btn" onClick={() => void verify(task)}>Recheck</button>
                    <button type="button" className="btn ghost small-btn" onClick={() => void change(task, { status: "verified" }, "Verified by eye.")}>Verified by eye</button>
                  </span>
                )}
              </div>
            </article>
          );
        })}
      </div>
    </section>
  );
}
