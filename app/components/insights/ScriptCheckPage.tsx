"use client";

import { useEffect, useState } from "react";
import type { AuthUserResponse } from "../../lib/api";
import {
  canManageInsights,
  formatCost,
  getBrandKits,
  runScriptCheck,
  severityLabel,
  splitList,
  type BrandKit,
  type ScriptCheckResult,
} from "../../lib/insights";
import { VIDEO_TYPES } from "../../reviews/types";

type Props = { currentUser: AuthUserResponse | null; demoMode: boolean };

const SAMPLE = `[0-3s] VO: MBA admissions are open at Parul University!
SUPER: Parul University MBA 2027
[3-8s] VO: Scholarships up to 50% for eligible students.
[8-12s] VO: Apply now at paruluniversity.ac.in
SUPER: Apply now`;

export default function ScriptCheckPage({ currentUser, demoMode }: Props) {
  const canUseAi = canManageInsights(currentUser?.role) && !demoMode;
  const [text, setText] = useState("");
  const [videoType, setVideoType] = useState("meta_ad");
  const [language, setLanguage] = useState("English");
  const [brands, setBrands] = useState("");
  const [product, setProduct] = useState("");
  const [target, setTarget] = useState("");
  const [kitId, setKitId] = useState("");
  const [useAi, setUseAi] = useState(false);
  const [kits, setKits] = useState<BrandKit[]>([]);
  const [result, setResult] = useState<ScriptCheckResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => { getBrandKits().then(setKits).catch(() => setKits([])); }, []);

  async function check() {
    setBusy(true);
    setError("");
    try {
      setResult(await runScriptCheck({
        text,
        video_type: videoType,
        language,
        brand_names: splitList(brands),
        product_terms: splitList(product),
        target_seconds: target ? Number(target) : null,
        brand_kit_id: kitId || null,
        use_ai: useAi,
      }));
    } catch (checkError) {
      setError(checkError instanceof Error ? checkError.message : "The script could not be checked.");
    } finally {
      setBusy(false);
    }
  }

  const lines = text.split("\n");

  return (
    <section className="insights-page" aria-label="Script check">
      <div className="projects-toolbar insights-toolbar">
        <p className="small muted">
          Check a script before anything is shot or generated: the first 4 seconds, the brand, the next step, claims,
          disclaimers and length. Timing is estimated from normal speaking speed unless the script has timestamps.
        </p>
        <button type="button" className="btn ghost" onClick={() => { setText(SAMPLE); setBrands("Parul University"); setProduct("MBA"); setTarget("12"); setLanguage("Hinglish"); }}>
          Try a sample
        </button>
      </div>
      <div className="insights-split wide-left">
        <div className="card insights-form">
          <label className="field">
            <span>Script</span>
            <textarea className="textarea script-textarea" value={text} maxLength={20000}
              placeholder={"One line per spoken line or on-screen text.\nVO: …\nSUPER: …\nTimestamps like [0-3s] are optional."}
              onChange={(event) => setText(event.target.value)} />
          </label>
          <div className="insights-form-grid">
            <label className="field">
              <span>Video type</span>
              <select className="select" value={videoType} onChange={(event) => setVideoType(event.target.value)}>
                {VIDEO_TYPES.map((type) => <option key={type.id} value={type.id}>{type.label}</option>)}
              </select>
            </label>
            <label className="field">
              <span>Language</span>
              <select className="select" value={language} onChange={(event) => setLanguage(event.target.value)}>
                {["English", "Hinglish", "Hindi", "Telugu"].map((value) => <option key={value}>{value}</option>)}
              </select>
            </label>
            <label className="field">
              <span>Brand name(s)</span>
              <input className="input" value={brands} placeholder="Comma separated" onChange={(event) => setBrands(event.target.value)} />
            </label>
            <label className="field">
              <span>What the ad is about</span>
              <input className="input" value={product} placeholder="For example: MBA admissions" onChange={(event) => setProduct(event.target.value)} />
            </label>
            <label className="field">
              <span>Target length (seconds)</span>
              <input className="input" type="number" min={1} max={600} value={target} onChange={(event) => setTarget(event.target.value)} />
            </label>
            <label className="field">
              <span>Brand kit</span>
              <select className="select" value={kitId} onChange={(event) => setKitId(event.target.value)}>
                <option value="">None</option>
                {kits.map((kit) => <option key={kit.id} value={kit.id}>{kit.name}</option>)}
              </select>
            </label>
          </div>
          {canUseAi && (
            <label className="small insights-checkbox">
              <input type="checkbox" checked={useAi} onChange={(event) => setUseAi(event.target.checked)} />
              Add notes from the AI creative director (uses the paid AI; capped per check)
            </label>
          )}
          {error && <p className="error-message" role="alert">{error}</p>}
          <div className="button-row">
            <button type="button" className="btn" disabled={busy || !text.trim() || demoMode} onClick={() => void check()}>
              {busy ? "Checking…" : "Check script"}
            </button>
          </div>
        </div>
        <div className="insights-detail">
          {!result ? (
            <div className="card"><p className="small muted">Results appear here.</p></div>
          ) : (
            <>
              <div className="card insights-stats">
                <div><span className="insights-stat-value">{result.estimated_duration_seconds.toFixed(0)}s</span><span className="small muted">{result.timed_by_script ? "from timestamps" : "estimated length"}</span></div>
                <div><span className="insights-stat-value">{result.first_brand_seconds === null ? "—" : `${result.first_brand_seconds.toFixed(0)}s`}</span><span className="small muted">first brand mention</span></div>
                <div><span className="insights-stat-value">{result.counts.must_fix ?? 0}</span><span className="small muted">must fix</span></div>
                <div><span className="insights-stat-value">{result.counts.should_fix ?? 0}</span><span className="small muted">should fix</span></div>
              </div>
              <div className="card">
                <h2 className="section-title">Findings</h2>
                <ul className="script-findings">
                  {result.findings.map((finding, index) => (
                    <li key={`${finding.check}-${index}`} className={`script-finding severity-${finding.severity}`}>
                      <div className="script-finding-head">
                        <span className={`insights-severity severity-${finding.severity}`}>{severityLabel(finding.severity)}</span>
                        <strong>{finding.title}</strong>
                      </div>
                      <p className="small">{finding.detail}</p>
                      {finding.line !== null && (
                        <p className="small muted">
                          Line {finding.line}
                          {finding.estimated_seconds !== null && ` · about ${finding.estimated_seconds.toFixed(0)}s`}
                          {lines[finding.line - 1] && <>: <q>{lines[finding.line - 1].slice(0, 120)}</q></>}
                        </p>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
              {result.ai_notes && (
                <div className="card">
                  <h2 className="section-title">AI creative director notes</h2>
                  {result.ai_notes.status === "not_run" ? (
                    <p className="small muted">Not run: {result.ai_notes.message}</p>
                  ) : (
                    <>
                      <ul className="script-findings">
                        {result.ai_notes.notes.map((note, index) => (
                          <li key={index} className={`script-finding severity-${note.severity}`}>
                            <div className="script-finding-head">
                              <span className={`insights-severity severity-${note.severity}`}>{severityLabel(note.severity)}</span>
                              <strong>{note.title}</strong>
                            </div>
                            <p className="small">{note.detail}</p>
                            {note.line !== null && <p className="small muted">Line {note.line}</p>}
                          </li>
                        ))}
                      </ul>
                      <p className="small muted">{result.ai_notes.model} · {formatCost(result.ai_notes.cost_micros)}</p>
                    </>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
