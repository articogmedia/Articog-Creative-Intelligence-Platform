"""Creative diversity for a set of ads.

Meta's delivery system groups ads it considers alike and lets them compete as
one. This check estimates which ads in a set look or read alike, how many truly
different ideas the set contains, and which dimensions have no variety.
It is an estimate from our own measurements, not Meta's own rating.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any, Mapping, Sequence

from app.db.models import CreativeProfile
from app.services.intelligence.fingerprint import visual_similarity
from app.services.intelligence.tags import AI_TAG_DIMENSIONS, ALL_TAG_LABELS, tag_set, tag_similarity

LOOK_ALIKE_THRESHOLD = 0.75
CONTENT_DIMENSIONS = set(AI_TAG_DIMENSIONS) | {"format", "pace", "speech"}
VARIETY_DIMENSIONS = ("hook_type", "persona", "setting", "angle", "style", "offer", "format", "pace")


def pair_similarity(first: CreativeProfile, second: CreativeProfile) -> dict[str, Any]:
    visual = visual_similarity(first.fingerprint_json, second.fingerprint_json)
    has_ai = bool(first.ai_tags_json) and bool(second.ai_tags_json)
    content = (
        tag_similarity(
            tag_set(first.measured_tags_json, first.ai_tags_json),
            tag_set(second.measured_tags_json, second.ai_tags_json),
            CONTENT_DIMENSIONS,
        )
        if has_ai
        else None
    )
    if visual is not None and content is not None:
        combined = round(0.5 * visual + 0.5 * content, 4)
        basis = "look and content"
    elif visual is not None:
        combined = visual
        basis = "look only"
    elif content is not None:
        combined = content
        basis = "content only"
    else:
        combined = None
        basis = "not compared"
    return {
        "first_id": first.id,
        "second_id": second.id,
        "visual": visual,
        "content": content,
        "similarity": combined,
        "basis": basis,
        "look_alike": combined is not None and combined >= LOOK_ALIKE_THRESHOLD,
    }


def _clusters(ids: Sequence[str], pairs: Sequence[Mapping[str, Any]]) -> list[list[str]]:
    parent = {item: item for item in ids}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for pair in pairs:
        if pair["look_alike"]:
            parent[find(pair["first_id"])] = find(pair["second_id"])
    groups: dict[str, list[str]] = {}
    for item in ids:
        groups.setdefault(find(item), []).append(item)
    return sorted(groups.values(), key=lambda group: (-len(group), ids.index(group[0])))


def _variety(profiles: Sequence[CreativeProfile]) -> list[dict[str, Any]]:
    rows = []
    for dimension in VARIETY_DIMENSIONS:
        values_by_ad = []
        for profile in profiles:
            tags = {**(profile.measured_tags_json or {}), **(profile.ai_tags_json or {})}
            values = tags.get(dimension)
            if values:
                values_by_ad.append(tuple(sorted(values)))
        if len(values_by_ad) < 2:
            continue
        distinct = sorted({value for values in values_by_ad for value in values})
        same_everywhere = len(set(values_by_ad)) == 1
        row = {
            "dimension": dimension,
            "label": ALL_TAG_LABELS.get(dimension, dimension),
            "ads_tagged": len(values_by_ad),
            "distinct_values": distinct,
            "same_everywhere": same_everywhere,
            "suggestion": None,
        }
        if same_everywhere and len(values_by_ad) >= 3:
            examples = [
                example for example in AI_TAG_DIMENSIONS.get(dimension, {}).get("examples", [])
                if example not in distinct and example != "none"
            ][:3]
            row["suggestion"] = (
                f"All {len(values_by_ad)} ads share the same {row['label'].lower()} ({', '.join(distinct)})."
                + (f" Try {', '.join(examples)}." if examples else " Try a clearly different option.")
            )
        rows.append(row)
    return rows


def set_diversity(profiles: Sequence[CreativeProfile]) -> dict[str, Any]:
    ids = [profile.id for profile in profiles]
    pairs = [pair_similarity(first, second) for first, second in combinations(profiles, 2)]
    groups = _clusters(ids, pairs)
    count = len(profiles)
    distinct = len(groups)
    share = round(distinct / count, 3) if count else None
    if count < 2:
        rating = "not_enough_ads"
    elif share is not None and share >= 0.8:
        rating = "high"
    elif share is not None and share >= 0.5:
        rating = "medium"
    else:
        rating = "low"
    warnings = []
    missing_look = [profile.id for profile in profiles if not profile.fingerprint_json]
    if missing_look:
        warnings.append(f"{len(missing_look)} ad(s) have no visual fingerprint, so their look was not compared.")
    missing_ai = [profile.id for profile in profiles if not profile.ai_tags_json]
    if missing_ai:
        warnings.append(
            f"{len(missing_ai)} ad(s) have no AI tags yet, so hook, persona and message were not compared. "
            "Run AI tagging in the library to include them."
        )
    return {
        "ad_count": count,
        "distinct_ideas": distinct,
        "diversity_share": share,
        "rating": rating,
        "look_alike_groups": [group for group in groups if len(group) > 1],
        "groups": groups,
        "pairs": sorted(pairs, key=lambda pair: -(pair["similarity"] or 0)),
        "variety": _variety(profiles),
        "threshold": LOOK_ALIKE_THRESHOLD,
        "warnings": warnings,
        "note": (
            "An estimate from Articog's own look and tag comparison. Meta's own grouping is not published "
            "and may differ; use this to spot near-copies before launch."
        ),
    }
