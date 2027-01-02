"use client";

import { useEffect, useState } from "react";
import type { AuthUserResponse } from "../../lib/api";
import { canManageBenchmark, getBenchmarkSettings, saveBenchmarkSettings, type BenchmarkSettings } from "../../lib/studio";
import { getBrandKits, type BrandKit } from "../../lib/insights";
import { VIDEO_TYPES } from "../../reviews/types";

type Props = { currentUser: AuthUserResponse | null; demoMode: boolean };
const MODELS = ["seedance", "kling", "veo", "sora", "runway", "flux"] as const;

export default function BenchmarkPage({ currentUser, demoMode }: Props) {
  const canManage = canManageBenchmark(currentUser?.role) && !demoMode;
  const [settings, setSettings] = useState<BenchmarkSettings | null>(null);
  const [kits, setKits] = useState<BrandKit[]>([]);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [brands, setBrands] = useState<Record<string, string>>({});
  const [rates, setRates] = useState<Record<string, { unit: string; value: string }>>({});
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  function apply(loaded: BenchmarkSettings) {
    setSettings(loaded);
    setOverrides(Object.fromEntries(Object.entries(loaded.category_overrides).map(([k, v]) => [k, String(v)])));
    setBrands(Object.fromEntries(Object.entries(loaded.brand_overrides).map(([k, v]) => [k, String(v)])));
    setRates(Object.fromEntries(Object.entries(loaded.generation_rates).map(([model, rate]) => {
      const [unit, value] = Object.entries(rate)[0] ?? ["per_second", ""];
      return [model, { unit, value: String(value) }];
    })));
  }

  useEffect(() => {
    getBenchmarkSettings().then(apply).catch((loadError) => setError(loadError instanceof Error ? loadError.message : "Settings could not be loaded."));
    getBrandKits().then(setKits).catch(() => undefined);
  }, []);

  async function save() {
    if (!settings) return;
    setError("");
    setMessage("");
    const numbers = (values: Record<string, string>) =>
      Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim() !== "").map(([k, v]) => [k, Number(v)]));
    try {
      const saved = await saveBenchmarkSettings({
        default_benchmark: settings.default_benchmark,
        mode: settings.mode,
        require_all_parameters: settings.require_all_parameters,
        category_overrides: numbers(overrides),
        brand_overrides: numbers(brands),
        generation_rates: Object.fromEntries(Object.entries(rates).filter(([, r]) => r.value.trim() !== "").map(([m, r]) => [m, { [r.unit]: Number(r.value) }])),
      });
      apply(saved);
      setMessage("Benchmark settings saved.");
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "The settings could not be saved.");
    }
  }

  if (!settings) return <section className="insights-page">{error ? <p className="error-message" role="alert">{error}</p> : <p className="small muted">Loading…</p>}</section>;
  const categories = [...settings.categories, ...VIDEO_TYPES.filter((type) => type.id !== "feature_film").map((type) => ({ id: type.id, label: type.label }))];

  return (
    <section className="insights-page studio-page" aria-label="Quality benchmarks">
      {error && <p className="error-message" role="alert">{error}</p>}
      {message && <p className="success-message" role="status">{message}</p>}
      <div className="studio-two">
        <div className="card insights-form">
          <h3>Articog benchmark</h3>
          <div className="insights-form-grid">
            <label className="field">
              <span>Minimum score (out of 10)</span>
              <input className="input" type="number" min={5} max={10} step={0.1} value={settings.default_benchmark} disabled={!canManage}
                onChange={(event) => setSettings({ ...settings, default_benchmark: Number(event.target.value) })} />
            </label>
            <label className="field">
              <span>Mode</span>
              <select className="input" value={settings.mode} disabled={!canManage}
                onChange={(event) => setSettings({ ...settings, mode: event.target.value as "advisory" | "enforced" })}>
                <option value="advisory">Advisory: show blockers, do not block approval</option>
                <option value="enforced">Enforced: block approval until the benchmark is met</option>
              </select>
            </label>
            <label className="studio-check-label field-full">
              <input type="checkbox" checked={settings.require_all_parameters} disabled={!canManage}
                onChange={(event) => setSettings({ ...settings, require_all_parameters: event.target.checked })} />
              Every parameter must reach the benchmark, not only the mandatory ones
            </label>
          </div>
          <p className="small muted">Start in advisory mode, calibrate with your creative directors on about 30 real videos, then switch to enforced.</p>
          <h4>Approval rules</h4>
          <ul className="small">
            <li>The weighted score reaches the benchmark.</li>
            <li>Every applicable mandatory parameter reaches the benchmark on its own.</li>
            <li>No parameter is left unverified; not-applicable parameters need a reason.</li>
            <li>No must-fix finding or stop rule is open, the latest version was reviewed, and a person signs off.</li>
          </ul>
          <h4>Score levels</h4>
          <table className="table insights-compact-table">
            <thead><tr><th>Score</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>{settings.levels.map((level) => <tr key={level.status}><td>{level.range}</td><td>{level.status}</td><td>{level.action}</td></tr>)}</tbody>
          </table>
        </div>
        <div className="card insights-form">
          <h3>Per category</h3>
          <p className="small muted">Leave blank to use {settings.default_benchmark.toFixed(1)}.</p>
          <div className="studio-overrides">
            {categories.map((category) => (
              <label key={category.id} className="field">
                <span>{category.label}</span>
                <input className="input" inputMode="decimal" value={overrides[category.id] ?? ""} placeholder={settings.default_benchmark.toFixed(1)} disabled={!canManage}
                  onChange={(event) => setOverrides({ ...overrides, [category.id]: event.target.value })} />
              </label>
            ))}
          </div>
          <h3>Per client (brand kit)</h3>
          {kits.length === 0 ? <p className="small muted">No brand kits yet.</p> : (
            <div className="studio-overrides">
              {kits.map((kit) => (
                <label key={kit.id} className="field">
                  <span>{kit.name}</span>
                  <input className="input" inputMode="decimal" value={brands[kit.id] ?? ""} placeholder="Default" disabled={!canManage}
                    onChange={(event) => setBrands({ ...brands, [kit.id]: event.target.value })} />
                </label>
              ))}
            </div>
          )}
          <h3>Generation rates</h3>
          <p className="small muted">Your own prices, in US dollars, used to estimate the cost of regenerating a shot. Nothing is estimated without them.</p>
          <div className="studio-overrides">
            {MODELS.map((model) => (
              <div key={model} className="field">
                <span>{model[0].toUpperCase() + model.slice(1)}</span>
                <div className="studio-rate">
                  <input className="input" inputMode="decimal" value={rates[model]?.value ?? ""} disabled={!canManage} aria-label={`${model} rate`}
                    onChange={(event) => setRates({ ...rates, [model]: { unit: rates[model]?.unit ?? (model === "flux" ? "per_image" : "per_second"), value: event.target.value } })} />
                  <select className="input" value={rates[model]?.unit ?? (model === "flux" ? "per_image" : "per_second")} disabled={!canManage} aria-label={`${model} unit`}
                    onChange={(event) => setRates({ ...rates, [model]: { unit: event.target.value, value: rates[model]?.value ?? "" } })}>
                    <option value="per_second">per second</option>
                    <option value="per_image">per image</option>
                    <option value="per_generation">per generation</option>
                  </select>
                </div>
              </div>
            ))}
          </div>
          {canManage && <div className="button-row"><button type="button" className="btn" onClick={() => void save()}>Save settings</button></div>}
        </div>
      </div>
      <div className="card">
        <h3>General score scale</h3>
        <dl className="studio-anchors">
          {Object.entries(settings.general_anchors).map(([score, text]) => <div key={score}><dt>{score}</dt><dd>{text}</dd></div>)}
        </dl>
        <p className="small muted">Each parameter also has its own descriptions of what earns 4, 8 and 10. The AI only rates parameters; the score is calculated here.</p>
      </div>
    </section>
  );
}
