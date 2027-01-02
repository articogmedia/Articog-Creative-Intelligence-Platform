"use client";

import { useCallback, useEffect, useState } from "react";
import type { AuthUserResponse } from "../../lib/api";
import {
  canManageInsights,
  deleteCreativeSet,
  diversityLabel,
  getCreativeSet,
  getCreativeSets,
  percent,
  type CreativeSet,
  type LibraryItem,
} from "../../lib/insights";
import { getVideoTypeLabel } from "../../reviews/types";

type Props = {
  currentUser: AuthUserResponse | null;
  demoMode: boolean;
  initialSetId: string | null;
  onOpenLibrary: () => void;
};

function itemName(item: LibraryItem | undefined): string {
  if (!item) return "Unknown ad";
  return item.source === "competitor" ? `${item.brand ?? "Competitor"} (competitor)` : item.project_name ?? "Untitled";
}

export default function AdSetsPage({ currentUser, demoMode, initialSetId, onOpenLibrary }: Props) {
  const canManage = canManageInsights(currentUser?.role) && !demoMode;
  const [sets, setSets] = useState<CreativeSet[]>([]);
  const [activeId, setActiveId] = useState<string | null>(initialSetId);
  const [active, setActive] = useState<CreativeSet | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadSets = useCallback(async () => {
    setLoading(true);
    try {
      const list = await getCreativeSets();
      setSets(list);
      setActiveId((current) => current ?? list[0]?.id ?? null);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Ad sets could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void loadSets(); }, [loadSets]);

  useEffect(() => {
    if (!activeId) { setActive(null); return; }
    setError("");
    getCreativeSet(activeId)
      .then(setActive)
      .catch((loadError) => setError(loadError instanceof Error ? loadError.message : "The ad set could not be loaded."));
  }, [activeId]);

  async function removeSet() {
    if (!active || !window.confirm(`Delete the ad set “${active.name}”? The ads stay in the library.`)) return;
    await deleteCreativeSet(active.id);
    setActiveId(null);
    setActive(null);
    await loadSets();
  }

  const byId = new Map((active?.items ?? []).map((item) => [item.id, item]));
  const diversity = active?.diversity;

  return (
    <section className="insights-page" aria-label="Ad sets">
      <div className="projects-toolbar insights-toolbar">
        <p className="small muted">
          Meta groups ads that look or read alike and lets them compete as one. Check a set before launch to see how many
          truly different ideas it has.
        </p>
        <button type="button" className="btn ghost" onClick={onOpenLibrary}>Build a set in the library</button>
      </div>
      {error && <p className="error-message" role="alert">{error}</p>}
      {loading ? (
        <p className="small muted" role="status">Loading ad sets…</p>
      ) : sets.length === 0 ? (
        <div className="card">
          <p className="small muted">No ad sets yet. In the library, tick two or more ads and choose “Check diversity of selected”.</p>
        </div>
      ) : (
        <div className="insights-split">
          <nav className="card insights-list" aria-label="Ad sets">
            {sets.map((set) => (
              <button key={set.id} type="button" className={`insights-list-item ${set.id === activeId ? "active" : ""}`}
                aria-current={set.id === activeId ? "true" : undefined} onClick={() => setActiveId(set.id)}>
                <strong>{set.name}</strong>
                <span className="small muted">{set.profile_ids.length} ads</span>
              </button>
            ))}
          </nav>
          <div className="insights-detail">
            {!active || !diversity ? (
              <p className="small muted" role="status">Loading…</p>
            ) : (
              <>
                <div className="card insights-verdict-card">
                  <div className="insights-verdict-head">
                    <div>
                      <h2 className="section-title">{active.name}</h2>
                      <p className="small muted">{active.items.length} ads · {active.platform}</p>
                    </div>
                    <span className={`insights-badge rating-${diversity.rating}`}>{diversityLabel(diversity.rating)}</span>
                  </div>
                  <div className="insights-stats">
                    <div><span className="insights-stat-value">{diversity.distinct_ideas}</span><span className="small muted">distinct ideas</span></div>
                    <div><span className="insights-stat-value">{diversity.ad_count}</span><span className="small muted">ads in the set</span></div>
                    <div><span className="insights-stat-value">{percent(diversity.diversity_share)}</span><span className="small muted">unique</span></div>
                  </div>
                  <p className="small muted">{diversity.note}</p>
                  {diversity.warnings.map((warning) => <p key={warning} className="small">{warning}</p>)}
                  {canManage && (
                    <div className="button-row">
                      <button type="button" className="btn ghost" onClick={() => void removeSet()}>Delete set</button>
                    </div>
                  )}
                </div>

                <div className="card">
                  <h3 className="section-title">Look-alike groups</h3>
                  {diversity.look_alike_groups.length === 0 ? (
                    <p className="small muted">No two ads in this set look or read alike.</p>
                  ) : (
                    <ol className="insights-groups">
                      {diversity.look_alike_groups.map((group, index) => (
                        <li key={group.join("-")}>
                          <strong>Group {index + 1}: likely to count as one ad</strong>
                          <ul>
                            {group.map((id) => (
                              <li key={id}>
                                {itemName(byId.get(id))}
                                <span className="small muted"> · {getVideoTypeLabel(byId.get(id)?.video_type ?? "")}</span>
                              </li>
                            ))}
                          </ul>
                          <p className="small muted">Keep the strongest one, or change the hook, person, setting or message of the others.</p>
                        </li>
                      ))}
                    </ol>
                  )}
                </div>

                <div className="card">
                  <h3 className="section-title">Variety by dimension</h3>
                  {diversity.variety.length === 0 ? (
                    <p className="small muted">Add AI tags to the ads in the library to compare hook, person, setting and message.</p>
                  ) : (
                    <ul className="check-detail-list">
                      {diversity.variety.map((row) => (
                        <li key={row.dimension}>
                          <strong>{row.label}</strong>
                          <span className={`check-state ${row.same_everywhere ? "failed" : "checked"}`}>
                            {row.same_everywhere ? "Same in every ad" : `${row.distinct_values.length} different`}
                          </span>
                          <p className="small">{row.distinct_values.join(", ")}</p>
                          {row.suggestion && <p className="small">{row.suggestion}</p>}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <div className="card">
                  <h3 className="section-title">Most similar pairs</h3>
                  <div className="table-scroll" role="region" aria-label="Most similar pairs" tabIndex={0}>
                    <table className="table table--stack insights-compact-table">
                      <thead><tr><th>Ad</th><th>Ad</th><th>Similarity</th><th>Compared on</th></tr></thead>
                      <tbody>
                        {diversity.pairs.slice(0, 8).map((pair) => (
                          <tr key={`${pair.first_id}-${pair.second_id}`}>
                            <td data-label="Ad">{itemName(byId.get(pair.first_id))}</td>
                            <td data-label="Ad">{itemName(byId.get(pair.second_id))}</td>
                            <td data-label="Similarity">
                              {percent(pair.similarity)}{pair.look_alike ? " · look-alike" : ""}
                            </td>
                            <td data-label="Compared on">{pair.basis}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
