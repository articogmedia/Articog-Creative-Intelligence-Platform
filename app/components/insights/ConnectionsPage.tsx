"use client";

import { useEffect, useState } from "react";
import {
  getProjectVersionHistory,
  getProjects,
  type AuthUserResponse,
  type ProjectListItem,
  type VersionSummaryResponse,
} from "../../lib/api";
import {
  canManageResults,
  createAdLink,
  deleteAdLink,
  getAdLinks,
  getConnectorStatus,
  syncAdLink,
  type AdLink,
  type ConnectorStatus,
} from "../../lib/insights";

type Props = { currentUser: AuthUserResponse | null; demoMode: boolean };

export default function ConnectionsPage({ currentUser, demoMode }: Props) {
  const canManage = canManageResults(currentUser?.role) && !demoMode;
  const [status, setStatus] = useState<ConnectorStatus | null>(null);
  const [links, setLinks] = useState<AdLink[]>([]);
  const [projects, setProjects] = useState<ProjectListItem[]>([]);
  const [versions, setVersions] = useState<VersionSummaryResponse[]>([]);
  const [form, setForm] = useState({ projectId: "", assetId: "", platform: "meta" as "meta" | "youtube", externalId: "", accountId: "", clientId: "", consent: false });
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function load() {
    try {
      const [statusResult, linksResult, projectList] = await Promise.all([getConnectorStatus(), getAdLinks(), getProjects()]);
      setStatus(statusResult);
      setLinks(linksResult);
      setProjects(projectList);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Connections could not be loaded.");
    }
  }

  useEffect(() => { if (!demoMode) void load(); }, [demoMode]);

  useEffect(() => {
    if (!form.projectId) { setVersions([]); return; }
    getProjectVersionHistory(form.projectId)
      .then((history) => setVersions(history.versions))
      .catch(() => setVersions([]));
  }, [form.projectId]);

  async function link() {
    setBusy("link");
    setError("");
    setMessage("");
    try {
      await createAdLink(form.projectId, {
        asset_id: form.assetId,
        platform: form.platform,
        external_id: form.externalId.trim(),
        account_id: form.accountId.trim(),
        client_id: form.clientId.trim(),
        consent: form.consent,
      });
      setMessage("Linked. Select Sync to pull the results.");
      setForm({ ...form, externalId: "", consent: false });
      await load();
    } catch (linkError) {
      setError(linkError instanceof Error ? linkError.message : "The ad could not be linked.");
    } finally {
      setBusy(null);
    }
  }

  async function sync(item: AdLink) {
    setBusy(item.id);
    setError("");
    setMessage("");
    try {
      const result = await syncAdLink(item.id);
      setMessage(`${result.metrics_saved ?? 0} result(s) saved for ${item.external_id}.`);
    } catch (syncError) {
      setError(syncError instanceof Error ? syncError.message : "Sync failed.");
    } finally {
      setBusy(null);
      await load();
    }
  }

  async function unlink(item: AdLink) {
    if (!window.confirm(`Unlink ${item.platform === "meta" ? "Meta ad" : "YouTube video"} ${item.external_id}? Results already saved stay.`)) return;
    await deleteAdLink(item.id);
    await load();
  }

  if (demoMode) {
    return <div className="card"><p className="small muted">Connections are not available in the demo workspace.</p></div>;
  }

  return (
    <section className="insights-page" aria-label="Results connections">
      <div className="projects-toolbar insights-toolbar">
        <p className="small muted">
          Link each posted ad to the video version it came from, then sync its real results. Results feed the library,
          the “what works” patterns and the Run / Refine / Hold verdict on each review.
        </p>
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
      {message && <p className="success-message" role="status">{message}</p>}
      {status && (
        <div className="insights-connectors">
          {([["meta", "Meta Ads"], ["youtube", "YouTube Analytics"]] as const).map(([key, label]) => (
            <div key={key} className="card insights-connector">
              <div className="insights-verdict-head">
                <strong>{label}</strong>
                <span className={`insights-badge ${status[key].configured ? "rating-high" : "rating-not_enough_ads"}`}>
                  {status[key].configured ? "Ready" : "Not set up"}
                </span>
              </div>
              <p className="small muted">
                {status[key].message ?? (key === "meta" ? `Marketing API ${status.meta.api_version}, lifetime ad results.` : "Views, watch time and the audience-retention curve for your channel's videos.")}
              </p>
            </div>
          ))}
        </div>
      )}

      {canManage && (
        <div className="card insights-form">
          <h2 className="section-title">Link a posted ad</h2>
          <div className="insights-form-grid">
            <label className="field">
              <span>Project</span>
              <select className="select" value={form.projectId} onChange={(event) => setForm({ ...form, projectId: event.target.value, assetId: "" })}>
                <option value="">Choose a project</option>
                {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
              </select>
            </label>
            <label className="field">
              <span>Video version</span>
              <select className="select" value={form.assetId} disabled={!versions.length} onChange={(event) => setForm({ ...form, assetId: event.target.value })}>
                <option value="">Choose a version</option>
                {versions.map((version) => (
                  <option key={version.asset.id} value={version.asset.id}>Version {version.asset.version} · {version.asset.original_filename}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>Platform</span>
              <select className="select" value={form.platform} onChange={(event) => setForm({ ...form, platform: event.target.value as "meta" | "youtube" })}>
                <option value="meta">Meta ad</option>
                <option value="youtube">YouTube video</option>
              </select>
            </label>
            <label className="field">
              <span>{form.platform === "meta" ? "Meta ad ID" : "YouTube video ID"}</span>
              <input className="input" value={form.externalId} maxLength={128}
                placeholder={form.platform === "meta" ? "Digits from Ads Manager" : "For example dQw4w9WgXcQ"}
                onChange={(event) => setForm({ ...form, externalId: event.target.value })} />
            </label>
            <label className="field">
              <span>Ad account or channel</span>
              <input className="input" value={form.accountId} maxLength={128} onChange={(event) => setForm({ ...form, accountId: event.target.value })} />
            </label>
            <label className="field">
              <span>Client</span>
              <input className="input" value={form.clientId} maxLength={128} onChange={(event) => setForm({ ...form, clientId: event.target.value })} />
            </label>
          </div>
          <label className="small insights-checkbox">
            <input type="checkbox" checked={form.consent} onChange={(event) => setForm({ ...form, consent: event.target.checked })} />
            The client agreed that we may store and analyse these results.
          </label>
          <div className="button-row">
            <button type="button" className="btn"
              disabled={busy !== null || !form.projectId || !form.assetId || !form.externalId.trim() || !form.accountId.trim() || !form.clientId.trim() || !form.consent}
              onClick={() => void link()}>
              {busy === "link" ? "Linking…" : "Link ad"}
            </button>
          </div>
        </div>
      )}

      <div className="card">
        <h2 className="section-title">Linked ads</h2>
        {links.length === 0 ? (
          <p className="small muted">No ads linked yet.</p>
        ) : (
          <div className="table-scroll" role="region" aria-label="Linked ads" tabIndex={0}>
            <table className="table table--stack">
              <thead><tr><th>Project</th><th>Platform</th><th>ID</th><th>Last sync</th><th>Actions</th></tr></thead>
              <tbody>
                {links.map((item) => (
                  <tr key={item.id}>
                    <td data-label="Project">{item.project_name ?? "—"}</td>
                    <td data-label="Platform">{item.platform === "meta" ? "Meta" : "YouTube"}</td>
                    <td data-label="ID">{item.external_id}</td>
                    <td data-label="Last sync">
                      {item.last_synced_at ? new Date(item.last_synced_at).toLocaleString() : "Never"}
                      {item.last_sync_message && <span className="small muted"> · {item.last_sync_message}</span>}
                    </td>
                    <td data-label="Actions">
                      {canManage ? (
                        <span className="button-row">
                          <button type="button" className="btn ghost" disabled={busy !== null} onClick={() => void sync(item)}>
                            {busy === item.id ? "Syncing…" : "Sync"}
                          </button>
                          <button type="button" className="btn ghost" onClick={() => void unlink(item)}>Unlink</button>
                        </span>
                      ) : <span className="small muted">Read only</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
