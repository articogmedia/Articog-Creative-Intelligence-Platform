"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  getProjectVersionHistory,
  type FindingResponse,
  type ReviewJobResponse,
  type UserRole,
  type VersionSummaryResponse,
} from "../../lib/api";
import {
  canManageInsights,
  createVersionFamily,
  deleteVersionFamily,
  getArtifactCheck,
  getArtifactLabels,
  getBrandCompliance,
  getBrandKits,
  getJobInsights,
  getProjectBrandKit,
  getRepromptPack,
  getVersionFamilies,
  percent,
  rangeLabel,
  repromptPackTextUrl,
  riskChartPoints,
  riskRanges,
  sendRepromptPack,
  setArtifactLabel,
  setProjectBrandKit,
  verdictLabel,
  type ArtifactCheck,
  type BrandCompliance,
  type BrandKit,
  type JobInsights,
  type RepromptPack,
  type VersionFamily,
  type VersionFamilyMember,
} from "../../lib/insights";
import JobQualityCard from "../studio/JobQualityCard";

type Props = {
  projectId: string;
  job: ReviewJobResponse | null;
  findings: FindingResponse[];
  currentUserRole: UserRole | null;
  demoMode: boolean;
  onSeek: (seconds: number) => void;
};

const CHART_WIDTH = 600;
const CHART_HEIGHT = 120;

function message(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

function statusClass(status: string): string {
  if (status === "pass") return "checked";
  if (status === "fail") return "failed";
  return "incomplete";
}

function statusText(status: string): string {
  return ({ pass: "Pass", fail: "Fail", not_verified: "Not verified", not_applicable: "Not applicable" } as Record<string, string>)[status] ?? status;
}

export default function InsightsPanel({ projectId, job, findings, currentUserRole, demoMode, onSeek }: Props) {
  const canManage = canManageInsights(currentUserRole) && !demoMode;
  const canSendPack = ["admin", "creative_director"].includes(currentUserRole ?? "") && !demoMode;
  const canLabel = ["admin", "creative_director", "editor", "legal_reviewer"].includes(currentUserRole ?? "") && !demoMode;
  const [insights, setInsights] = useState<JobInsights | null>(null);
  const [insightsError, setInsightsError] = useState("");
  const [kits, setKits] = useState<BrandKit[]>([]);
  const [projectKit, setProjectKit] = useState<BrandKit | null>(null);
  const [compliance, setCompliance] = useState<BrandCompliance | null>(null);
  const [artifacts, setArtifacts] = useState<ArtifactCheck | null>(null);
  const [labels, setLabels] = useState<Record<string, { category: string; note: string | null }>>({});
  const [categories, setCategories] = useState<Record<string, string>>({});
  const [pack, setPack] = useState<RepromptPack | null>(null);
  const [families, setFamilies] = useState<VersionFamily[]>([]);
  const [versions, setVersions] = useState<VersionSummaryResponse[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ kind: "error" | "ok"; text: string } | null>(null);
  const [familyName, setFamilyName] = useState("");
  const [familyMembers, setFamilyMembers] = useState<VersionFamilyMember[]>([]);
  const [familyMaster, setFamilyMaster] = useState("");

  const jobId = job?.id ?? null;
  const aiShots = useMemo(() => findings.filter((finding) => finding.ai_generated_shot), [findings]);

  const load = useCallback(async () => {
    if (!jobId || demoMode) return;
    setInsightsError("");
    try {
      setInsights(await getJobInsights(jobId));
    } catch (error) {
      setInsightsError(message(error, "Insights could not be loaded."));
    }
    getBrandKits().then(setKits).catch(() => setKits([]));
    getProjectBrandKit(projectId).then((result) => setProjectKit(result.brand_kit)).catch(() => setProjectKit(null));
    getRepromptPack(jobId).then(setPack).catch(() => setPack(null));
    getVersionFamilies(projectId).then(setFamilies).catch(() => setFamilies([]));
    getProjectVersionHistory(projectId).then((history) => setVersions(history.versions)).catch(() => setVersions([]));
    getArtifactLabels(jobId)
      .then((result) => { setLabels(result.labels); setCategories(result.categories); })
      .catch(() => undefined);
  }, [jobId, projectId, demoMode]);

  useEffect(() => { void load(); }, [load]);

  async function run(key: string, action: () => Promise<void>, failure: string) {
    setBusy(key);
    setNotice(null);
    try {
      await action();
    } catch (error) {
      setNotice({ kind: "error", text: message(error, failure) });
    } finally {
      setBusy(null);
    }
  }

  if (demoMode) {
    return <p className="small muted">Insights are not available in the demo workspace.</p>;
  }
  if (!job) {
    return <p className="small muted">Run a review to see insights.</p>;
  }

  const winners = insights?.winners;
  const curve = insights?.risk_curve;
  const chart = curve && curve.status === "ok" ? riskChartPoints(curve, CHART_WIDTH, CHART_HEIGHT) : null;
  const riskiest = curve ? riskRanges(curve.seconds) : [];
  const label = insights?.ai_label;

  return (
    <section className="insights-report" aria-label="Insights">
      {notice && <p className={notice.kind === "error" ? "error-message" : "success-message"} role={notice.kind === "error" ? "alert" : "status"}>{notice.text}</p>}
      {insightsError && <p className="error-message" role="alert">{insightsError}</p>}

      <JobQualityCard jobId={job.id} role={currentUserRole} onSeek={onSeek} />

      <div className="card insights-verdict-card">
        <div className="insights-verdict-head">
          <div>
            <h3 className="section-title">Compared with this client’s posted ads</h3>
            <p className="small muted">{winners?.note ?? "Compares this ad with what worked for the same client before."}</p>
          </div>
          {winners && <span className={`insights-badge verdict-${winners.verdict}`}>{verdictLabel(winners.verdict)}</span>}
        </div>
        {winners && (
          <>
            {winners.confidence && (
              <p className="small muted">
                {winners.scored_ads} posted ads for {winners.scope} · {winners.score_metric} · {winners.confidence} confidence
              </p>
            )}
            <ul className="insights-reasons">
              {winners.reasons.map((reason) => <li key={reason}>{reason}</li>)}
            </ul>
            {winners.similarity_to_winners !== undefined && (
              <p className="small muted">
                Looks {percent(winners.similarity_to_winners)} like the nearest winners and {percent(winners.similarity_to_losers)} like the nearest weakest ads.
              </p>
            )}
          </>
        )}
      </div>

      <div className="card">
        <h3 className="section-title">Drop-off risk, second by second</h3>
        {!curve ? (
          <p className="small muted">Loading…</p>
        ) : curve.status !== "ok" || !chart ? (
          <p className="small muted">{curve.message}</p>
        ) : (
          <>
            <svg className="insights-chart" viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`} preserveAspectRatio="none" role="img"
              aria-label={`Risk chart over ${curve.duration_seconds?.toFixed(0)} seconds`}>
              {[0.25, 0.5, 0.75].map((ratio) => (
                <line key={ratio} x1="0" x2={CHART_WIDTH} y1={CHART_HEIGHT * ratio} y2={CHART_HEIGHT * ratio} className="insights-chart-grid" vectorEffect="non-scaling-stroke" />
              ))}
              <line x1="0" x2={CHART_WIDTH} y1={CHART_HEIGHT} y2={CHART_HEIGHT} className="insights-chart-axis" vectorEffect="non-scaling-stroke" />
              {curve.seconds.map((point) => {
                const width = CHART_WIDTH / curve.seconds.length;
                const height = (point.risk / (curve.max_risk ?? 3)) * CHART_HEIGHT;
                return point.risk > 0 ? (
                  <rect key={point.second} x={point.second * width + 1} y={CHART_HEIGHT - height} width={Math.max(1, width - 2)} height={height}
                    className="insights-chart-bar" onClick={() => onSeek(point.second)}>
                    <title>{`${point.second}s: ${point.reasons.join(", ")}`}</title>
                  </rect>
                ) : null;
              })}
              {chart.retention && <polyline points={chart.retention} className="insights-chart-retention" vectorEffect="non-scaling-stroke" fill="none" />}
            </svg>
            <div className="insights-chart-scale small muted" aria-hidden="true">
              <span>0s</span>
              <span>{curve.duration_seconds?.toFixed(0)}s</span>
            </div>
            <p className="small muted">
              Bars: risk from this review’s findings and measurements.{" "}
              {curve.retention.length > 0 ? "Line: share of viewers still watching, from real results." : "Real retention appears here once results are synced."}
            </p>
            {riskiest.length > 0 && (
              <ul className="insights-reasons">
                {riskiest.map((range) => (
                  <li key={range.start}>
                    <button type="button" className="finding-time-button" onClick={() => onSeek(range.start)}>{rangeLabel(range)}</button>{" "}
                    {range.reasons.join(", ")}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>

      <div className="card">
        <h3 className="section-title">Brand kit</h3>
        <div className="insights-ask-row">
          <select className="select" aria-label="Brand kit for this project" value={projectKit?.id ?? ""} disabled={!canManage || busy !== null}
            onChange={(event) => void run("kit", async () => {
              const result = await setProjectBrandKit(projectId, event.target.value || null);
              setProjectKit(result.brand_kit);
              setCompliance(null);
            }, "The brand kit could not be set.")}>
            <option value="">No brand kit</option>
            {kits.map((kit) => <option key={kit.id} value={kit.id}>{kit.name}</option>)}
          </select>
          <button type="button" className="btn" disabled={!projectKit || busy !== null}
            onClick={() => void run("brand", async () => setCompliance(await getBrandCompliance(job.id)), "The brand check did not run.")}>
            {busy === "brand" ? "Checking…" : "Check against brand kit"}
          </button>
        </div>
        {kits.length === 0 && <p className="small muted">Create a brand kit on the Brand kits page first.</p>}
        {compliance && (
          <>
            <p className="small">
              <strong>{compliance.score === null ? "Not scored" : percent(compliance.score)}</strong> of verified brand rules met · {compliance.passed} passed, {compliance.failed} failed, {compliance.not_verified} not verified
            </p>
            <ul className="check-detail-list">
              {compliance.rules.map((rule, index) => (
                <li key={`${rule.rule}-${index}`}>
                  <strong>{rule.label}</strong>
                  <span className={`check-state ${statusClass(rule.status)}`}>{statusText(rule.status)}</span>
                  <p className="small">{rule.message}</p>
                  {rule.colours && (
                    <p className="small insights-swatches">
                      {rule.colours.map((colour) => (
                        <span key={colour.colour} title={`${colour.colour}: ${colour.frames_with_colour}/${colour.frames_checked} frames`}>
                          <span className="insights-swatch" style={{ background: colour.colour }} /> {colour.frames_with_colour}/{colour.frames_checked}
                        </span>
                      ))}
                    </p>
                  )}
                  {rule.claims && <p className="small muted">{rule.claims.map((claim) => `“${claim.text}”`).join(" · ")}</p>}
                </li>
              ))}
            </ul>
            {compliance.tone_notes && <p className="small muted">Tone of voice to judge by eye: {compliance.tone_notes}</p>}
          </>
        )}
      </div>

      <div className="card">
        <h3 className="section-title">AI label (India)</h3>
        {!label ? <p className="small muted">Loading…</p> : (
          <>
            <p className="small"><span className={`check-state ${statusClass(label.status)}`}>{statusText(label.status)}</span> {label.message}</p>
            {label.frames.length > 0 && (
              <div className="insights-label-frames" aria-label="AI label by sampled frame">
                {label.frames.map((frame) => (
                  <button key={frame.seconds} type="button" className={`insights-label-frame ${frame.label_visible ? "seen" : "missing"}`}
                    title={`${frame.seconds.toFixed(1)}s: ${frame.label_visible ? "label read" : "no label read"}`} onClick={() => onSeek(frame.seconds)}>
                    {frame.seconds.toFixed(1)}s
                  </button>
                ))}
              </div>
            )}
            <p className="small muted">{label.rule} {label.note}</p>
          </>
        )}
      </div>

      <div className="card">
        <h3 className="section-title">AI-video checks</h3>
        <p className="small muted">Measures two common generation faults directly: brightness flicker inside a shot, and on-screen text that changes between frames.</p>
        <button type="button" className="btn ghost" disabled={busy !== null}
          onClick={() => void run("artifacts", async () => setArtifacts(await getArtifactCheck(job.id)), "The checks did not run.")}>
          {busy === "artifacts" ? "Checking…" : artifacts ? "Run again" : "Run AI-video checks"}
        </button>
        {artifacts && (
          <ul className="check-detail-list">
            <li>
              <strong>Flicker</strong>
              <span className={`check-state ${statusClass(artifacts.flicker.status)}`}>{statusText(artifacts.flicker.status)}</span>
              <p className="small">{artifacts.flicker.message}</p>
              {artifacts.flicker.intervals.map((item) => (
                <button key={item.start_seconds} type="button" className="finding-time-button" onClick={() => onSeek(item.start_seconds)}>
                  {item.start_seconds.toFixed(2)}–{item.end_seconds.toFixed(2)}s
                </button>
              ))}
            </li>
            <li>
              <strong>Changing text</strong>
              <span className={`check-state ${statusClass(artifacts.changing_text.status)}`}>{statusText(artifacts.changing_text.status)}</span>
              <p className="small">{artifacts.changing_text.message}</p>
              {artifacts.changing_text.items.map((item) => (
                <p key={`${item.start_seconds}-${item.end_seconds}`} className="small">
                  <button type="button" className="finding-time-button" onClick={() => onSeek(item.start_seconds)}>{item.start_seconds.toFixed(2)}s</button>{" "}
                  “{item.first_text}” → “{item.second_text}”
                </p>
              ))}
            </li>
          </ul>
        )}
        {aiShots.length > 0 && (
          <>
            <h4 className="insights-subhead">Label AI-shot findings for training</h4>
            <p className="small muted">Each label becomes an example for a future Articog artifact detector.</p>
            <ul className="check-detail-list">
              {aiShots.map((finding) => (
                <li key={finding.id}>
                  <strong>{finding.title}</strong>
                  <select className="select insights-label-select" aria-label={`Artifact type for ${finding.title}`}
                    value={labels[finding.id]?.category ?? ""} disabled={!canLabel || busy !== null}
                    onChange={(event) => void run(`label-${finding.id}`, async () => {
                      if (!event.target.value) return;
                      const saved = await setArtifactLabel(finding.id, event.target.value, null);
                      setLabels((current) => ({ ...current, [finding.id]: { category: saved.category, note: saved.note } }));
                    }, "The label could not be saved.")}>
                    <option value="">Choose a type</option>
                    {Object.entries(categories).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
                  </select>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>

      <div className="card">
        <h3 className="section-title">Re-prompt pack</h3>
        {!pack ? <p className="small muted">Loading…</p> : pack.shots.length === 0 ? (
          <p className="small muted">No saved regeneration prompts yet. Mark a finding as an AI-generated shot and save a prompt (or use Draft with AI).</p>
        ) : (
          <>
            <p className="small">{pack.shots.length} shot(s) with a saved prompt, ready for Seedance.</p>
            <div className="button-row">
              <a className="btn ghost" href={repromptPackTextUrl(job.id)}>Download pack</a>
              {canSendPack && (
                <button type="button" className="btn ghost" disabled={busy !== null}
                  onClick={() => void run("send", async () => {
                    if (!window.confirm(`Send ${pack.shots.length} prompt(s) to the generation platform?`)) return;
                    const result = await sendRepromptPack(job.id);
                    setNotice({ kind: "ok", text: `Sent ${result.shots} prompt(s) to the generation platform.` });
                  }, "The pack could not be sent.")}>
                  {busy === "send" ? "Sending…" : "Send to generation platform"}
                </button>
              )}
            </div>
            <p className="small muted">After regenerating, upload the new version and run a review: the Versions tab shows which findings were fixed.</p>
          </>
        )}
      </div>

      <div className="card">
        <h3 className="section-title">Version family</h3>
        <p className="small muted">Check a master against its cutdowns, formats and language versions: format, length, brand, end card, disclaimers, loudness and look.</p>
        {families.map((family) => (
          <div key={family.id} className="insights-family">
            <div className="insights-verdict-head">
              <strong>{family.name}</strong>
              <span className="small muted">{family.summary.passed} pass · {family.summary.failed} fail · {family.summary.not_verified} not verified</span>
            </div>
            <div className="table-scroll" role="region" aria-label={`${family.name} checks`} tabIndex={0}>
              <table className="table table--stack">
                <thead><tr><th>Version</th><th>Checks</th></tr></thead>
                <tbody>
                  {family.members.map((member) => (
                    <tr key={member.asset_id}>
                      <td data-label="Version">
                        <strong>{member.role_label}</strong>
                        <span className="small muted"> · v{member.version} {member.file_name}{member.aspect ? ` · ${member.aspect}` : ""}{member.target_seconds ? ` · ${member.target_seconds}s` : ""}{member.language ? ` · ${member.language}` : ""}</span>
                      </td>
                      <td data-label="Checks">
                        <ul className="insights-family-checks">
                          {(member.checks ?? []).map((check) => (
                            <li key={check.check} title={check.message}>
                              <span className={`check-state ${statusClass(check.status)}`}>{check.check}: {statusText(check.status)}</span>
                              <span className="small muted"> {check.message}</span>
                            </li>
                          ))}
                        </ul>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {canManage && (
              <button type="button" className="btn ghost insights-inline-btn" onClick={() => void run(`family-${family.id}`, async () => {
                if (!window.confirm(`Remove the version family “${family.name}”? The videos stay.`)) return;
                await deleteVersionFamily(family.id);
                setFamilies(await getVersionFamilies(projectId));
              }, "The family could not be removed.")}>Remove family</button>
            )}
          </div>
        ))}
        {canManage && versions.length > 0 && (
          <details className="insights-family-form">
            <summary>New version family</summary>
            <label className="field">
              <span>Name</span>
              <input className="input" value={familyName} maxLength={160} placeholder="For example: Summer campaign"
                onChange={(event) => setFamilyName(event.target.value)} />
            </label>
            <ul className="insights-family-members">
              {versions.map((version) => {
                const member = familyMembers.find((item) => item.asset_id === version.asset.id);
                const update = (patch: Partial<VersionFamilyMember>) =>
                  setFamilyMembers((current) => current.map((item) => (item.asset_id === version.asset.id ? { ...item, ...patch } : item)));
                return (
                  <li key={version.asset.id}>
                    <label className="insights-checkbox small">
                      <input type="checkbox" checked={Boolean(member)} onChange={(event) => {
                        if (event.target.checked) {
                          setFamilyMembers((current) => [...current, { asset_id: version.asset.id, role: current.length ? "cutdown" : "master", target_seconds: null, aspect: null, language: null }]);
                          if (!familyMaster) setFamilyMaster(version.asset.id);
                        } else {
                          setFamilyMembers((current) => current.filter((item) => item.asset_id !== version.asset.id));
                        }
                      }} />
                      Version {version.asset.version} · {version.asset.original_filename}
                    </label>
                    {member && (
                      <div className="insights-family-fields">
                        <label className="insights-checkbox small">
                          <input type="radio" name="family-master" checked={familyMaster === version.asset.id}
                            onChange={() => { setFamilyMaster(version.asset.id); update({ role: "master" }); }} /> Master
                        </label>
                        <select className="select" aria-label="Role" value={member.role} onChange={(event) => update({ role: event.target.value as VersionFamilyMember["role"] })}>
                          <option value="master">Master</option>
                          <option value="cutdown">Cutdown</option>
                          <option value="format">Format version</option>
                          <option value="language">Language version</option>
                        </select>
                        <select className="select" aria-label="Format" value={member.aspect ?? ""} onChange={(event) => update({ aspect: (event.target.value || null) as VersionFamilyMember["aspect"] })}>
                          <option value="">Any format</option>
                          {["9:16", "4:5", "1:1", "16:9"].map((aspect) => <option key={aspect} value={aspect}>{aspect}</option>)}
                        </select>
                        <input className="input" type="number" min={1} max={600} aria-label="Target seconds" placeholder="Target seconds"
                          value={member.target_seconds ?? ""} onChange={(event) => update({ target_seconds: event.target.value ? Number(event.target.value) : null })} />
                        <input className="input" aria-label="Language" placeholder="Language (optional)" value={member.language ?? ""}
                          onChange={(event) => update({ language: event.target.value || null })} />
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
            <button type="button" className="btn" disabled={!familyName.trim() || !familyMaster || familyMembers.length < 2 || busy !== null}
              onClick={() => void run("family", async () => {
                await createVersionFamily(projectId, { name: familyName.trim(), master_asset_id: familyMaster, members: familyMembers });
                setFamilyName("");
                setFamilyMembers([]);
                setFamilyMaster("");
                setFamilies(await getVersionFamilies(projectId));
              }, "The family could not be saved.")}>
              Save and check
            </button>
          </details>
        )}
        {versions.length < 2 && families.length === 0 && (
          <p className="small muted">Upload the cutdowns or other versions to this project first.</p>
        )}
      </div>
    </section>
  );
}
