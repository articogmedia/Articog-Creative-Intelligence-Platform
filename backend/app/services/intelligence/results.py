"""Summaries of real posted results (from CSV imports or the Meta and YouTube connectors)."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from app.db.models import OutcomeRecord

# Below these volumes a rate is too noisy to compare ads with.
MIN_IMPRESSIONS = 1000
MIN_VIEWS = 100

SCORE_METRICS = (
    ("average_percentage_viewed", "Average share of the video watched (YouTube)"),
    ("thruplay_rate", "ThruPlays per impression (Meta)"),
    ("hook_rate", "3-second views per impression (Meta)"),
    ("ctr", "Link clicks per impression"),
)


def _value(record: OutcomeRecord) -> float | None:
    data = record.value_json if isinstance(record.value_json, Mapping) else {}
    value = data.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def latest_metrics(records: Sequence[OutcomeRecord]) -> dict[str, float]:
    latest: dict[str, tuple[Any, float]] = {}
    for record in records:
        if record.metric_name == "retention_curve":
            continue
        value = _value(record)
        if value is None:
            continue
        current = latest.get(record.metric_name)
        if current is None or (record.observed_at and current[0] and record.observed_at > current[0]):
            latest[record.metric_name] = (record.observed_at, value)
    return {name: value for name, (_, value) in latest.items()}


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or not denominator or denominator <= 0:
        return None
    return round(numerator / denominator, 4)


def derived_rates(metrics: Mapping[str, float]) -> dict[str, float]:
    impressions = metrics.get("impressions")
    rates = {
        "hook_rate": _ratio(metrics.get("video_3s_views"), impressions),
        "hold_rate": _ratio(metrics.get("thruplays"), metrics.get("video_3s_views")),
        "thruplay_rate": _ratio(metrics.get("thruplays"), impressions),
        "ctr": _ratio(metrics.get("link_clicks"), impressions),
        "cost_per_thruplay": _ratio(metrics.get("spend"), metrics.get("thruplays")),
        "outbound_ctr": _ratio(metrics.get("outbound_clicks"), impressions),
        "completion_rate": _ratio(metrics.get("video_100_percent_views"), metrics.get("video_3s_views")),
        "cost_per_click": _ratio(metrics.get("spend"), metrics.get("link_clicks")),
        "cost_per_lead": _ratio(metrics.get("spend"), metrics.get("leads")),
        "cost_per_acquisition": _ratio(metrics.get("spend"), metrics.get("purchases")),
        "conversion_rate": _ratio(metrics.get("leads") or metrics.get("purchases"), metrics.get("link_clicks")),
        # Return on ad spend only when Meta reported purchase value; it depends on the attribution window.
        "roas": _ratio(metrics.get("purchase_value"), metrics.get("spend")),
    }
    if metrics.get("average_percentage_viewed") is not None:
        rates["average_percentage_viewed"] = round(metrics["average_percentage_viewed"] / 100.0, 4)
    return {key: value for key, value in rates.items() if value is not None}


def result_summary(records: Sequence[OutcomeRecord]) -> dict[str, Any]:
    metrics = latest_metrics(records)
    rates = derived_rates(metrics)
    accounts = sorted({record.platform_account for record in records if record.platform_account})
    volume_ok = (metrics.get("impressions") or 0) >= MIN_IMPRESSIONS or (metrics.get("views") or 0) >= MIN_VIEWS
    score = None
    score_metric = None
    for key, label in SCORE_METRICS:
        if key in rates:
            score_metric = label
            score = rates[key] if volume_ok else None
            break
    reason = None
    if not records:
        reason = "No posted results yet."
    elif score_metric is None:
        reason = "The results have none of the metrics used for comparison."
    elif not volume_ok:
        reason = f"Too few impressions to compare (needs {MIN_IMPRESSIONS:,} impressions or {MIN_VIEWS} views)."
    return {
        "has_results": bool(records),
        "accounts": accounts,
        "metrics": metrics,
        "rates": rates,
        "score": score,
        "score_key": next((key for key, _ in SCORE_METRICS if key in rates), None),
        "score_metric": score_metric,
        "reason": reason,
    }


def retention_points(records: Sequence[OutcomeRecord], duration_seconds: float | None) -> list[dict[str, float]]:
    """Share of viewers still watching at points through the video, from real results.

    Uses a YouTube audience-retention curve when one was synced; otherwise builds a
    coarse curve from Meta's 3-second and 25/50/75/95/100% view counts.
    """

    if not duration_seconds or duration_seconds <= 0:
        return []
    curves = [record for record in records if record.metric_name == "retention_curve"]
    if curves:
        latest = max(curves, key=lambda record: record.observed_at or 0)
        points = (latest.value_json or {}).get("points") if isinstance(latest.value_json, Mapping) else None
        if isinstance(points, list):
            cleaned = []
            for item in points:
                if (
                    isinstance(item, (list, tuple)) and len(item) == 2
                    and all(isinstance(part, (int, float)) and not isinstance(part, bool) for part in item)
                    and 0 <= item[0] <= 1 and 0 <= item[1] <= 2
                ):
                    cleaned.append({"seconds": round(item[0] * duration_seconds, 2), "share": round(float(item[1]), 4)})
            if cleaned:
                return sorted(cleaned, key=lambda point: point["seconds"])
    metrics = latest_metrics(records)
    base = metrics.get("impressions")
    if not base:
        return []
    points = []
    if metrics.get("video_3s_views") is not None:
        points.append({"seconds": min(3.0, duration_seconds), "share": round(metrics["video_3s_views"] / base, 4)})
    for key, ratio in (
        ("video_25_percent_views", 0.25),
        ("video_50_percent_views", 0.5),
        ("video_75_percent_views", 0.75),
        ("video_95_percent_views", 0.95),
        ("video_100_percent_views", 1.0),
    ):
        if metrics.get(key) is not None:
            points.append({"seconds": round(duration_seconds * ratio, 2), "share": round(metrics[key] / base, 4)})
    return sorted(points, key=lambda point: point["seconds"])
