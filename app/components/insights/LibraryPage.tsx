"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { AuthUserResponse } from "../../lib/api";
import { uploadMainVideo, validateVideoAsset } from "../../lib/api";
import {
  addCompetitorAd,
  aiTagLibraryItem,
  allTags,
  askLibrary,
  canManageInsights,
  createCreativeSet,
  formatCost,
  getCompetitorProject,
  getLibrary,
  getPatterns,
  percent,
  refreshLibrary,
  removeCompetitorAd,
  type LibraryAnswer,
  type LibraryItem,
  type LibraryResponse,
  type TagPattern,
} from "../../lib/insights";
import { VIDEO_TYPES, getVideoTypeLabel, type VideoTypeId } from "../../reviews/types";

type Props = {
  currentUser: AuthUserResponse | null;
  demoMode: boolean;
  onOpenProject: (projectId: string) => void;
  onOpenAdSet: (setId: string) => void;
};

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

export default function LibraryPage({ currentUser, demoMode, onOpenProject, onOpenAdSet }: Props) {
  const canManage = canManageInsights(currentUser?.role) && !demoMode;
  const [library, setLibrary] = useState<LibraryResponse>({ total: 0, items: [], facets: [] });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [text, setText] = useState("");
  const [source, setSource] = useState<"" | "internal" | "competitor">("");
  const [videoType, setVideoType] = useState("");
  const [sort, setSort] = useState<"newest" | "best_results">("newest");
  const [tags, setTags] = useState<string[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [useAi, setUseAi] = useState(false);
  const [answer, setAnswer] = useState<LibraryAnswer | null>(null);
  const [patterns, setPatterns] = useState<{ scored: number; items: TagPattern[] } | null>(null);
  const [competitorOpen, setCompetitorOpen] = useState(false);
  const [competitor, setCompetitor] = useState({ brand: "", url: "", videoType: "meta_ad", platform: "Meta" });
  const [competitorFile, setCompetitorFile] = useState<File | null>(null);
  const [uploadPercent, setUploadPercent] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setLibrary(await getLibrary({ text, tags, source, videoType, sort }));
    } catch (loadError) {
      setError(errorText(loadError, "The library could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, [text, tags, source, videoType, sort]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 250);
    return () => window.clearTimeout(timer);
  }, [load]);

  useEffect(() => {
    getPatterns()
      .then((result) => setPatterns({ scored: result.scored_ads, items: result.patterns }))
      .catch(() => setPatterns(null));
  }, []);

  const itemsById = useMemo(() => new Map(library.items.map((item) => [item.id, item])), [library.items]);

  function toggleTag(tag: string) {
    setTags((current) => (current.includes(tag) ? current.filter((item) => item !== tag) : [...current, tag]));
  }

  function toggleSelected(id: string) {
    setSelected((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));
  }

  async function runRefresh() {
    setBusy("refresh");
    setError("");
    setMessage("");
    try {
      const result = await refreshLibrary();
      setMessage(result.added ? `Added ${result.added} reviewed video(s) to the library.` : "The library is up to date.");
      await load();
    } catch (refreshError) {
      setError(errorText(refreshError, "The library could not be refreshed."));
    } finally {
      setBusy(null);
    }
  }

  async function runAiTags(item: LibraryItem) {
    setBusy(item.id);
    setError("");
    setMessage("");
    try {
      const updated = await aiTagLibraryItem(item.id);
      setMessage(`AI tags added to ${item.project_name ?? "the video"} (${formatCost(updated.cost_micros)}).`);
      await load();
    } catch (tagError) {
      setError(errorText(tagError, "AI tagging did not run."));
    } finally {
      setBusy(null);
    }
  }

  async function runAsk() {
    if (question.trim().length < 3) return;
    setBusy("ask");
    setError("");
    try {
      setAnswer(await askLibrary(question.trim(), useAi));
    } catch (askError) {
      setError(errorText(askError, "The question could not be answered."));
    } finally {
      setBusy(null);
    }
  }

  async function createSet() {
    const name = window.prompt("Name this ad set", "New ad set");
    if (!name?.trim()) return;
    setBusy("set");
    setError("");
    try {
      const created = await createCreativeSet({ name: name.trim(), platform: "meta", profile_ids: selected });
      setSelected([]);
      onOpenAdSet(created.id);
    } catch (setError_) {
      setError(errorText(setError_, "The ad set could not be created."));
    } finally {
      setBusy(null);
    }
  }

  async function uploadCompetitor() {
    if (!competitorFile || !competitor.brand.trim()) {
      setError("Choose a video and enter the competitor's brand.");
      return;
    }
    setBusy("competitor");
    setError("");
    setMessage("");
    setUploadPercent(0);
    try {
      const { project_id: projectId } = await getCompetitorProject();
      const asset = await uploadMainVideo(projectId, competitorFile, setUploadPercent);
      await validateVideoAsset(asset.id);
      await addCompetitorAd({
        asset_id: asset.id,
        brand: competitor.brand.trim(),
        source_url: competitor.url.trim() || null,
        video_type: competitor.videoType,
        platform: competitor.platform.trim() || "Meta",
      });
      setMessage(`Added a ${competitor.brand.trim()} ad to the library.`);
      setCompetitorOpen(false);
      setCompetitorFile(null);
      setCompetitor({ brand: "", url: "", videoType: "meta_ad", platform: "Meta" });
      await load();
    } catch (uploadError) {
      setError(errorText(uploadError, "The competitor ad could not be added."));
    } finally {
      setBusy(null);
    }
  }

  async function removeCompetitor(item: LibraryItem) {
    if (!window.confirm(`Remove this ${item.brand ?? "competitor"} ad and its file from the library? This cannot be undone.`)) return;
    setBusy(item.id);
    try {
      await removeCompetitorAd(item.id);
      await load();
    } catch (removeError) {
      setError(errorText(removeError, "The ad could not be removed."));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="insights-page" aria-label="Creative library">
      <div className="projects-toolbar insights-toolbar">
        <p className="small muted">
          Every reviewed video and competitor ad, with its tags and real results. Use it to see what works and to
          build ad sets.
        </p>
        {canManage && (
          <>
            <button type="button" className="btn ghost" disabled={busy !== null} onClick={() => void runRefresh()}>
              {busy === "refresh" ? "Refreshing…" : "Add finished reviews"}
            </button>
            <button type="button" className="btn ghost" onClick={() => setCompetitorOpen((open) => !open)}>
              {competitorOpen ? "Close" : "Add competitor ad"}
            </button>
          </>
        )}
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
      {message && <p className="success-message" role="status">{message}</p>}

      {competitorOpen && canManage && (
        <div className="card insights-form">
          <h2 className="section-title">Add a competitor ad</h2>
          <p className="small muted">
            Upload a copy you are allowed to keep for internal reference. It is stored privately and only compared with
            your own ads.
          </p>
          <div className="insights-form-grid">
            <label className="field">
              <span>Competitor brand</span>
              <input className="input" value={competitor.brand} maxLength={160}
                onChange={(event) => setCompetitor({ ...competitor, brand: event.target.value })} />
            </label>
            <label className="field">
              <span>Where you saw it (https link, optional)</span>
              <input className="input" value={competitor.url} maxLength={1024} placeholder="https://"
                onChange={(event) => setCompetitor({ ...competitor, url: event.target.value })} />
            </label>
            <label className="field">
              <span>Video type</span>
              <select className="select" value={competitor.videoType}
                onChange={(event) => setCompetitor({ ...competitor, videoType: event.target.value })}>
                {VIDEO_TYPES.map((type) => <option key={type.id} value={type.id}>{type.label}</option>)}
              </select>
            </label>
            <label className="field">
              <span>Platform</span>
              <input className="input" value={competitor.platform} maxLength={240}
                onChange={(event) => setCompetitor({ ...competitor, platform: event.target.value })} />
            </label>
            <label className="field field-full">
              <span>Video file</span>
              <input className="input" type="file" accept="video/mp4,video/quicktime,.mp4,.mov"
                onChange={(event) => setCompetitorFile(event.target.files?.[0] ?? null)} />
            </label>
          </div>
          <div className="button-row">
            <button type="button" className="btn" disabled={busy !== null} onClick={() => void uploadCompetitor()}>
              {busy === "competitor" ? `Uploading ${uploadPercent}%…` : "Add to library"}
            </button>
          </div>
        </div>
      )}

      <div className="card insights-ask">
        <label className="field" htmlFor="library-question">
          <span className="section-title">Ask your library</span>
        </label>
        <div className="insights-ask-row">
          <input id="library-question" className="input" value={question} maxLength={500}
            placeholder="For example: which reels with a question hook worked best?"
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => { if (event.key === "Enter") void runAsk(); }} />
          <button type="button" className="btn" disabled={busy !== null || question.trim().length < 3} onClick={() => void runAsk()}>
            {busy === "ask" ? "Looking…" : "Ask"}
          </button>
        </div>
        {canManage && (
          <label className="small insights-checkbox">
            <input type="checkbox" checked={useAi} onChange={(event) => setUseAi(event.target.checked)} />
            Write the answer with AI (uses the paid AI; capped per question)
          </label>
        )}
        {answer && (
          <div className="insights-answer" role="status">
            <p className="small muted">
              {answer.matches} matching ad(s)
              {answer.filters.tags.length > 0 && ` · tags: ${answer.filters.tags.map((tag) => tag.split(":")[1]).join(", ")}`}
              {answer.filters.source && ` · ${answer.filters.source} ads`}
              {answer.filters.video_type && ` · ${getVideoTypeLabel(answer.filters.video_type as VideoTypeId)}`}
              {answer.filters.metric_label && ` · ranked by ${answer.filters.metric_label}`}
              {answer.filters.sort === "best_results" && (answer.filters.metric_label ? " · best first" : " · best results first")}
              {answer.filters.sort === "worst_results" && (answer.filters.metric_label ? " · weakest first" : " · weakest results first")}
            </p>
            {(answer.filters.unmatched_labels?.length ?? 0) > 0 && (
              <p className="small muted">
                Not filtered by {answer.filters.unmatched_labels?.join(", ").toLowerCase()}: no ad has AI tags for it yet. Use Add AI tags on the ads to include it.
              </p>
            )}
            {answer.answer && <p>{answer.answer}</p>}
            {answer.answer && <p className="small muted">Written by {answer.model} · {formatCost(answer.cost_micros)}</p>}
            {!answer.answer && answer.items.length > 0 && (
              <ul className="insights-answer-list">
                {answer.items.slice(0, 5).map((item) => (
                  <li key={item.id}>
                    <strong>{item.project_name ?? item.brand ?? "Untitled"}</strong>
                    {answer.filters.metric && item.results.rates[answer.filters.metric] !== undefined
                      ? ` · ${percent(item.results.rates[answer.filters.metric], 1)}`
                      : item.results.score !== null && ` · ${item.results.score_metric}: ${percent(item.results.score, 1)}`}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      {patterns && (
        <div className="card">
          <h2 className="section-title">What works for you</h2>
          {patterns.items.length === 0 ? (
            <p className="small muted">
              {patterns.scored < 8
                ? `Patterns appear once 8 or more of your posted ads have results (${patterns.scored} so far). Link ads on the Connections page.`
                : "No tag shows a clear difference between your best and weakest ads yet."}
            </p>
          ) : (
            <ul className="insights-patterns">
              {patterns.items.slice(0, 8).map((pattern) => (
                <li key={pattern.tag}>
                  <span className={`insights-pattern-sign ${pattern.difference > 0 ? "up" : "down"}`} aria-hidden="true">
                    {pattern.difference > 0 ? "▲" : "▼"}
                  </span>
                  <span>
                    <strong>{pattern.label}: {pattern.value}</strong>
                    <span className="small muted"> in {percent(pattern.winner_share)} of your best ads and {percent(pattern.loser_share)} of your weakest ({pattern.ads_with_tag} ads)</span>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="card insights-filters">
        <div className="insights-form-grid">
          <label className="field">
            <span>Search</span>
            <input className="input" value={text} placeholder="Brand, project or tag" onChange={(event) => setText(event.target.value)} />
          </label>
          <label className="field">
            <span>Source</span>
            <select className="select" value={source} onChange={(event) => setSource(event.target.value as typeof source)}>
              <option value="">All ads</option>
              <option value="internal">Our ads</option>
              <option value="competitor">Competitor ads</option>
            </select>
          </label>
          <label className="field">
            <span>Video type</span>
            <select className="select" value={videoType} onChange={(event) => setVideoType(event.target.value)}>
              <option value="">All types</option>
              {VIDEO_TYPES.map((type) => <option key={type.id} value={type.id}>{type.label}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Order</span>
            <select className="select" value={sort} onChange={(event) => setSort(event.target.value as typeof sort)}>
              <option value="newest">Newest first</option>
              <option value="best_results">Best results first</option>
            </select>
          </label>
        </div>
        {library.facets.length > 0 && (
          <div className="insights-facets" aria-label="Filter by tag">
            {library.facets.map((facet) => (
              <div key={facet.dimension} className="insights-facet">
                <span className="small muted">{facet.label}</span>
                <div className="insights-chips">
                  {facet.values.map((entry) => {
                    const key = `${facet.dimension}:${entry.value}`;
                    const active = tags.includes(key);
                    return (
                      <button key={key} type="button" className={`insights-chip ${active ? "active" : ""}`}
                        aria-pressed={active} onClick={() => toggleTag(key)}>
                        {entry.value} <span className="muted">{entry.count}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {selected.length > 0 && canManage && (
        <div className="insights-selection" role="status">
          <span>{selected.length} ad(s) selected</span>
          <button type="button" className="btn" disabled={selected.length < 2 || busy !== null} onClick={() => void createSet()}>
            Check diversity of selected
          </button>
          <button type="button" className="btn ghost" onClick={() => setSelected([])}>Clear</button>
        </div>
      )}

      {loading ? (
        <p className="small muted" role="status">Loading the library…</p>
      ) : library.items.length === 0 ? (
        <div className="card">
          <p className="small muted">
            {tags.length || text || source || videoType
              ? "No ads match these filters."
              : "The library is empty. Finished reviews are added automatically; select “Add finished reviews” to add older ones."}
          </p>
        </div>
      ) : (
        <>
          <p className="small muted">{library.total} ad(s)</p>
          <ul className="insights-grid">
            {library.items.map((item) => {
              const isSelected = selected.includes(item.id);
              return (
                <li key={item.id} className={`card insights-card ${isSelected ? "selected" : ""}`}>
                  <div className="insights-card-head">
                    {canManage && (
                      <input type="checkbox" checked={isSelected} aria-label={`Select ${item.project_name ?? item.brand ?? "ad"}`}
                        onChange={() => toggleSelected(item.id)} />
                    )}
                    <div className="insights-card-title">
                      <strong>{item.source === "competitor" ? item.brand ?? "Competitor" : item.project_name ?? "Untitled"}</strong>
                      <span className="small muted">
                        {item.source === "competitor" ? "Competitor · " : item.brand ? `${item.brand} · ` : ""}
                        {getVideoTypeLabel(item.video_type as VideoTypeId)}
                        {item.duration_seconds ? ` · ${item.duration_seconds.toFixed(0)}s` : ""}
                        {item.source !== "competitor" && item.asset_version ? ` · v${item.asset_version}` : ""}
                      </span>
                    </div>
                  </div>
                  <div className="insights-chips">
                    {allTags(item).slice(0, 12).map((tag) => (
                      <button key={tag.key} type="button" className={`insights-chip small ${tag.ai ? "ai" : ""} ${tags.includes(tag.key) ? "active" : ""}`}
                        title={tag.ai ? "AI tag" : "Measured"} onClick={() => toggleTag(tag.key)}>
                        {tag.value}
                      </button>
                    ))}
                  </div>
                  <div className="insights-card-results">
                    {item.results.score !== null ? (
                      <span><strong>{percent(item.results.score, 1)}</strong> <span className="small muted">{item.results.score_metric}</span></span>
                    ) : (
                      <span className="small muted">{item.results.reason ?? "No posted results yet."}</span>
                    )}
                  </div>
                  {item.ai_tags_status === "incomplete" && item.ai_tags_message && (
                    <p className="small muted">AI tags: {item.ai_tags_message}</p>
                  )}
                  <div className="button-row">
                    {item.source === "internal" && (
                      <button type="button" className="btn ghost" onClick={() => onOpenProject(item.project_id)}>Open review</button>
                    )}
                    {item.source === "competitor" && item.source_url && (
                      <a className="btn ghost" href={item.source_url} target="_blank" rel="noreferrer noopener">Source</a>
                    )}
                    {canManage && item.ai_tags_status !== "complete" && (
                      <button type="button" className="btn ghost" disabled={busy !== null} onClick={() => void runAiTags(item)}>
                        {busy === item.id ? "Tagging…" : "Add AI tags"}
                      </button>
                    )}
                    {canManage && item.source === "competitor" && (
                      <button type="button" className="btn ghost" disabled={busy !== null} onClick={() => void removeCompetitor(item)}>Remove</button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
          {selected.some((id) => !itemsById.has(id)) && (
            <p className="small muted">Some selected ads are hidden by the current filters.</p>
          )}
        </>
      )}
    </section>
  );
}
