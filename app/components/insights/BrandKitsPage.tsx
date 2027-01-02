"use client";

import { useEffect, useState } from "react";
import type { AuthUserResponse } from "../../lib/api";
import {
  canManageInsights,
  createBrandKit,
  deleteBrandKit,
  getBrandKits,
  splitList,
  updateBrandKit,
  type BrandKit,
} from "../../lib/insights";

type Props = { currentUser: AuthUserResponse | null; demoMode: boolean };

type Draft = {
  id: string | null;
  name: string;
  brandNames: string;
  colours: string;
  disclaimers: string;
  banned: string;
  claims: string;
  tone: string;
  approved: string;
  rejected: string;
  preferences: string;
};

const EMPTY: Draft = { id: null, name: "", brandNames: "", colours: "", disclaimers: "", banned: "", claims: "", tone: "", approved: "", rejected: "", preferences: "" };

function toDraft(kit: BrandKit): Draft {
  return {
    id: kit.id,
    name: kit.name,
    brandNames: kit.brand_names.join(", "),
    colours: kit.colours.join(", "),
    disclaimers: kit.required_disclaimers.join("\n"),
    banned: kit.banned_terms.join("\n"),
    claims: kit.allowed_claims.join("\n"),
    tone: kit.tone_notes ?? "",
    approved: (kit.approved_directions ?? []).join("\n"),
    rejected: (kit.rejected_directions ?? []).join("\n"),
    preferences: kit.preference_notes ?? "",
  };
}

function lines(text: string): string[] {
  return [...new Set(text.split("\n").map((item) => item.trim()).filter(Boolean))];
}

export default function BrandKitsPage({ currentUser, demoMode }: Props) {
  const canManage = canManageInsights(currentUser?.role) && !demoMode;
  const [kits, setKits] = useState<BrandKit[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);

  async function load() {
    try {
      const loaded = await getBrandKits();
      setKits(loaded);
      // Open the first kit so the page never starts empty when kits exist.
      setDraft((current) => current ?? (loaded[0] ? toDraft(loaded[0]) : null));
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Brand kits could not be loaded.");
    }
  }

  useEffect(() => { void load(); }, []);

  async function save() {
    if (!draft) return;
    setSaving(true);
    setError("");
    setMessage("");
    const body = {
      name: draft.name.trim(),
      brand_names: splitList(draft.brandNames),
      colours: splitList(draft.colours),
      required_disclaimers: lines(draft.disclaimers),
      banned_terms: lines(draft.banned),
      allowed_claims: lines(draft.claims),
      tone_notes: draft.tone.trim() || null,
      approved_directions: lines(draft.approved),
      rejected_directions: lines(draft.rejected),
      preference_notes: draft.preferences.trim() || null,
    };
    try {
      const saved = draft.id ? await updateBrandKit(draft.id, body) : await createBrandKit(body);
      setDraft(toDraft(saved));
      setMessage(`Saved ${saved.name}.`);
      await load();
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "The brand kit could not be saved.");
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!draft?.id || !window.confirm(`Delete the brand kit “${draft.name}”? Projects using it will have no brand kit.`)) return;
    try {
      await deleteBrandKit(draft.id);
      setDraft(null);
      setMessage("Brand kit deleted.");
      await load();
    } catch (deleteError) {
      setError(deleteError instanceof Error ? deleteError.message : "The brand kit could not be deleted.");
    }
  }

  const colourList = draft ? splitList(draft.colours) : [];

  return (
    <section className="insights-page" aria-label="Brand kits">
      <div className="projects-toolbar insights-toolbar">
        <p className="small muted">
          A client’s brand rules. Choose a brand kit on a review’s Insights tab to score the video against it, and in the
          script check before production.
        </p>
        {canManage && (
          <button type="button" className="btn" onClick={() => { setDraft({ ...EMPTY }); setMessage(""); setError(""); }}>
            New brand kit
          </button>
        )}
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
      {message && <p className="success-message" role="status">{message}</p>}
      <div className="insights-split">
        <nav className="card insights-list" aria-label="Brand kits">
          {kits.length === 0 ? (
            <p className="small muted">No brand kits yet.</p>
          ) : kits.map((kit) => (
            <button key={kit.id} type="button" className={`insights-list-item ${draft?.id === kit.id ? "active" : ""}`}
              onClick={() => { setDraft(toDraft(kit)); setMessage(""); setError(""); }}>
              <strong>{kit.name}</strong>
              <span className="insights-swatches" aria-hidden="true">
                {kit.colours.map((colour) => <span key={colour} className="insights-swatch" style={{ background: colour }} />)}
              </span>
            </button>
          ))}
        </nav>
        <div className="insights-detail">
          {!draft ? (
            <div className="card"><p className="small muted">Choose a brand kit, or create one.</p></div>
          ) : (
            <div className="card insights-form">
              <div className="insights-form-grid">
                <label className="field">
                  <span>Kit name</span>
                  <input className="input" value={draft.name} maxLength={160} disabled={!canManage}
                    onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
                </label>
                <label className="field">
                  <span>Brand names (comma separated)</span>
                  <input className="input" value={draft.brandNames} disabled={!canManage}
                    onChange={(event) => setDraft({ ...draft, brandNames: event.target.value })} />
                </label>
                <label className="field field-full">
                  <span>Brand colours (hex, comma separated)</span>
                  <input className="input" value={draft.colours} placeholder="#E30613, #111111" disabled={!canManage}
                    onChange={(event) => setDraft({ ...draft, colours: event.target.value })} />
                  {colourList.length > 0 && (
                    <span className="insights-swatches">
                      {colourList.map((colour) => (
                        <span key={colour} className="insights-swatch" title={colour}
                          style={{ background: /^#?[0-9a-f]{3,6}$/i.test(colour) ? (colour.startsWith("#") ? colour : `#${colour}`) : "transparent" }} />
                      ))}
                    </span>
                  )}
                </label>
                <label className="field">
                  <span>Required disclaimers (one per line)</span>
                  <textarea className="textarea" value={draft.disclaimers} disabled={!canManage}
                    onChange={(event) => setDraft({ ...draft, disclaimers: event.target.value })} />
                </label>
                <label className="field">
                  <span>Banned words or phrases (one per line)</span>
                  <textarea className="textarea" value={draft.banned} disabled={!canManage}
                    onChange={(event) => setDraft({ ...draft, banned: event.target.value })} />
                </label>
                <label className="field">
                  <span>Approved claims (one per line)</span>
                  <textarea className="textarea" value={draft.claims} disabled={!canManage}
                    placeholder="Claims with proof on file, for example “NAAC A++ accredited”"
                    onChange={(event) => setDraft({ ...draft, claims: event.target.value })} />
                </label>
                <label className="field">
                  <span>Tone of voice (for reviewers)</span>
                  <textarea className="textarea" value={draft.tone} disabled={!canManage}
                    onChange={(event) => setDraft({ ...draft, tone: event.target.value })} />
                </label>
                <label className="field">
                  <span>Directions the client approved (one per line)</span>
                  <textarea className="textarea" value={draft.approved} disabled={!canManage}
                    placeholder="for example: real students on campus, warm daylight"
                    onChange={(event) => setDraft({ ...draft, approved: event.target.value })} />
                </label>
                <label className="field">
                  <span>Directions the client rejected (one per line)</span>
                  <textarea className="textarea" value={draft.rejected} disabled={!canManage}
                    placeholder="for example: dark cinematic grading, comedy"
                    onChange={(event) => setDraft({ ...draft, rejected: event.target.value })} />
                </label>
                <label className="field">
                  <span>Other client preferences</span>
                  <textarea className="textarea" value={draft.preferences} disabled={!canManage}
                    onChange={(event) => setDraft({ ...draft, preferences: event.target.value })} />
                </label>
              </div>
              {canManage && (
                <div className="button-row">
                  <button type="button" className="btn" disabled={saving || !draft.name.trim()} onClick={() => void save()}>
                    {saving ? "Saving…" : "Save brand kit"}
                  </button>
                  {draft.id && <button type="button" className="btn ghost" onClick={() => void remove()}>Delete</button>}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
