"""Compare a new ad with the same client's posted winners and losers.

The verdict (Run, Refine or Hold) says whether the new ad resembles what has
worked for this client before. It is not a prediction of spend or return, and
it is only given when there are enough posted ads with real results.
"""

from __future__ import annotations

from statistics import median
from typing import Any, Mapping, Sequence

from app.db.models import CreativeProfile, OutcomeRecord
from app.services.intelligence.diversity import pair_similarity
from app.services.intelligence.results import result_summary
from app.services.intelligence.tags import ALL_TAG_LABELS, tag_set

MIN_SCORED_ADS = 8
NEAREST = 3


def scored_pool(
    profiles: Sequence[CreativeProfile],
    records_by_asset: Mapping[str, Sequence[OutcomeRecord]],
    *,
    exclude_id: str | None = None,
) -> list[tuple[CreativeProfile, dict[str, Any]]]:
    pool = []
    for profile in profiles:
        if profile.id == exclude_id or profile.source != "internal":
            continue
        summary = result_summary(records_by_asset.get(profile.asset_id, []))
        if summary["score"] is not None:
            pool.append((profile, summary))
    return pool


def comparable_pool(target: CreativeProfile, pool: Sequence[tuple[CreativeProfile, dict[str, Any]]]) -> tuple[list, str]:
    """Same brand when the target has one, otherwise the same video type; one metric only."""

    if target.brand:
        scoped = [item for item in pool if (item[0].brand or "").casefold() == target.brand.casefold()]
        scope = f"brand “{target.brand}”"
    else:
        scoped = [item for item in pool if item[0].video_type == target.video_type]
        scope = f"video type {target.video_type}"
    if not scoped:
        return [], scope
    keys = [item[1]["score_key"] for item in scoped]
    main_key = max(set(keys), key=keys.count)
    return [item for item in scoped if item[1]["score_key"] == main_key], scope


def split_winners(pool: Sequence[tuple[CreativeProfile, dict[str, Any]]]) -> tuple[list, list]:
    ranked = sorted(pool, key=lambda item: -item[1]["score"])
    third = max(1, len(ranked) // 3)
    return ranked[:third], ranked[-third:]


def tag_patterns(pool: Sequence[tuple[CreativeProfile, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Tags that show up more often in winners than in losers (and the reverse)."""

    if len(pool) < MIN_SCORED_ADS:
        return []
    winners, losers = split_winners(pool)
    patterns = []
    all_tags = {tag for profile, _ in pool for tag in tag_set(profile.measured_tags_json, profile.ai_tags_json)}
    for tag in sorted(all_tags):
        in_pool = sum(1 for profile, _ in pool if tag in tag_set(profile.measured_tags_json, profile.ai_tags_json))
        if in_pool < 2:
            continue
        winner_share = sum(1 for profile, _ in winners if tag in tag_set(profile.measured_tags_json, profile.ai_tags_json)) / len(winners)
        loser_share = sum(1 for profile, _ in losers if tag in tag_set(profile.measured_tags_json, profile.ai_tags_json)) / len(losers)
        difference = round(winner_share - loser_share, 3)
        if abs(difference) < 0.34:
            continue
        dimension, value = tag.split(":", 1)
        patterns.append({
            "tag": tag,
            "dimension": dimension,
            "label": ALL_TAG_LABELS.get(dimension, dimension),
            "value": value,
            "winner_share": round(winner_share, 3),
            "loser_share": round(loser_share, 3),
            "difference": difference,
            "ads_with_tag": in_pool,
        })
    return sorted(patterns, key=lambda item: -abs(item["difference"]))


def _nearest(target: CreativeProfile, group: Sequence[tuple[CreativeProfile, dict[str, Any]]]) -> list[dict[str, Any]]:
    scored = []
    for profile, summary in group:
        pair = pair_similarity(target, profile)
        if pair["similarity"] is None:
            continue
        scored.append({"profile_id": profile.id, "similarity": pair["similarity"], "basis": pair["basis"], "score": summary["score"]})
    return sorted(scored, key=lambda item: -item["similarity"])[:NEAREST]


def winners_verdict(
    target: CreativeProfile,
    profiles: Sequence[CreativeProfile],
    records_by_asset: Mapping[str, Sequence[OutcomeRecord]],
    *,
    open_must_fix: int = 0,
) -> dict[str, Any]:
    pool = scored_pool(profiles, records_by_asset, exclude_id=target.id)
    comparable, scope = comparable_pool(target, pool)
    base = {
        "scope": scope,
        "scored_ads": len(comparable),
        "minimum_needed": MIN_SCORED_ADS,
        "score_metric": comparable[0][1]["score_metric"] if comparable else None,
        "note": "Compares this ad with what worked for this client before. Not a prediction of spend or return.",
    }
    if len(comparable) < MIN_SCORED_ADS:
        return {
            **base,
            "verdict": "not_enough_data",
            "confidence": None,
            "reasons": [
                f"Only {len(comparable)} posted ad(s) with comparable results for {scope}; "
                f"at least {MIN_SCORED_ADS} are needed. Link ads and sync results on the Connections page."
            ],
            "nearest_winners": [],
            "nearest_losers": [],
            "patterns": [],
        }
    winners, losers = split_winners(comparable)
    nearest_winners = _nearest(target, winners)
    nearest_losers = _nearest(target, losers)
    winner_similarity = sum(item["similarity"] for item in nearest_winners) / len(nearest_winners) if nearest_winners else 0.0
    loser_similarity = sum(item["similarity"] for item in nearest_losers) / len(nearest_losers) if nearest_losers else 0.0
    margin = round(winner_similarity - loser_similarity, 3)
    patterns = tag_patterns(comparable)
    own_tags = tag_set(target.measured_tags_json, target.ai_tags_json)
    reasons = []
    if open_must_fix:
        reasons.append(f"{open_must_fix} must-fix problem(s) are still open in the review.")
    for pattern in patterns[:6]:
        has = pattern["tag"] in own_tags
        if pattern["difference"] > 0 and has:
            reasons.append(f"Has {pattern['label'].lower()} “{pattern['value']}”, which is common in this client's winners.")
        elif pattern["difference"] > 0 and not has:
            reasons.append(f"Lacks {pattern['label'].lower()} “{pattern['value']}”, which is common in this client's winners.")
        elif pattern["difference"] < 0 and has:
            reasons.append(f"Has {pattern['label'].lower()} “{pattern['value']}”, which is common in this client's weakest ads.")
    if not target.ai_tags_json:
        reasons.append("No AI tags yet, so only the look and measured tags were compared.")
    if open_must_fix:
        verdict = "hold"
    elif margin >= 0.05:
        verdict = "run"
    elif margin <= -0.1:
        verdict = "hold"
    else:
        verdict = "refine"
    count = len(comparable)
    confidence = "low" if count < 15 else "medium" if count < 40 else "high"
    return {
        **base,
        "verdict": verdict,
        "confidence": confidence,
        "similarity_to_winners": round(winner_similarity, 3),
        "similarity_to_losers": round(loser_similarity, 3),
        "margin": margin,
        "winner_median_score": round(median(item[1]["score"] for item in winners), 4),
        "reasons": reasons or ["It sits between this client's winners and weakest ads."],
        "nearest_winners": nearest_winners,
        "nearest_losers": nearest_losers,
        "patterns": patterns[:10],
    }
