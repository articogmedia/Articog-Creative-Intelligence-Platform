"""Read posted results from Meta and YouTube.

Credentials come only from environment settings and are never stored in the
database or written to logs. Each sync adds new outcome records; summaries use
the latest value of each metric.

Meta: the Marketing API's ad insights (lifetime). YouTube: the YouTube
Analytics API for a channel's own videos, including the audience-retention
curve. Ads bought through Google Ads are not covered by the YouTube Analytics
API. Field names should be confirmed on the first live sync.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Mapping

import httpx

from app.core.config import Settings, get_settings

META_FIELDS = (
    "impressions,reach,spend,account_currency,inline_link_clicks,outbound_clicks,actions,action_values,"
    "video_thruplay_watched_actions,video_p25_watched_actions,video_p50_watched_actions,"
    "video_p75_watched_actions,video_p95_watched_actions,video_p100_watched_actions"
)
LEAD_ACTIONS = ("lead", "onsite_conversion.lead_grouped", "offsite_conversion.fb_pixel_lead")
PURCHASE_ACTIONS = ("omni_purchase", "purchase", "offsite_conversion.fb_pixel_purchase")
YOUTUBE_METRICS = "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained"


class ConnectorError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class SyncedMetric:
    name: str
    value: Any
    unit: str
    definition: str


def connector_status(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    return {
        "meta": {
            "configured": bool(settings.meta_access_token),
            "api_version": settings.meta_graph_api_version,
            "message": None if settings.meta_access_token else "Set META_ACCESS_TOKEN on the server to sync Meta results.",
        },
        "youtube": {
            "configured": bool(settings.youtube_oauth_refresh_token and settings.youtube_oauth_client_id and settings.youtube_oauth_client_secret),
            "message": None if settings.youtube_oauth_refresh_token else (
                "Set YOUTUBE_OAUTH_CLIENT_ID, YOUTUBE_OAUTH_CLIENT_SECRET and YOUTUBE_OAUTH_REFRESH_TOKEN to sync YouTube results."
            ),
        },
    }


def _action_value(items: Any, action_type: str = "video_view") -> float | None:
    if not isinstance(items, list):
        return None
    total = None
    for item in items:
        if isinstance(item, Mapping) and item.get("action_type") == action_type:
            try:
                total = (total or 0.0) + float(item.get("value"))
            except (TypeError, ValueError):
                continue
    return total


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_meta_insights(payload: Mapping[str, Any]) -> list[SyncedMetric]:
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise ConnectorError("META_RESPONSE_INVALID", "Meta returned results in an unexpected format.")
    if not rows:
        return []
    row = rows[0] if isinstance(rows[0], Mapping) else {}
    currency = str(row.get("account_currency") or "currency not reported")
    metrics: list[SyncedMetric] = []

    def add(name: str, value: float | None, unit: str, field: str) -> None:
        if value is not None:
            metrics.append(SyncedMetric(name, value, unit, f"Meta Marketing API insights field: {field} (lifetime)"))

    add("impressions", _number(row.get("impressions")), "count", "impressions")
    add("reach", _number(row.get("reach")), "count", "reach")
    add("spend", _number(row.get("spend")), currency, "spend")
    add("link_clicks", _number(row.get("inline_link_clicks")), "count", "inline_link_clicks")
    add("video_3s_views", _action_value(row.get("actions")), "count", "actions[video_view]")
    add("thruplays", _action_value(row.get("video_thruplay_watched_actions")), "count", "video_thruplay_watched_actions")
    add("outbound_clicks", _action_value(row.get("outbound_clicks"), "outbound_click"), "count", "outbound_clicks")
    # Leads and purchases: Meta reports the same conversion under several action types, so take the
    # first one present instead of adding them up (adding would double count).
    for name, types in (("leads", LEAD_ACTIONS), ("purchases", PURCHASE_ACTIONS)):
        for action_type in types:
            value = _action_value(row.get("actions"), action_type)
            if value is not None:
                add(name, value, "count", f"actions[{action_type}]")
                break
    for action_type in PURCHASE_ACTIONS:
        value = _action_value(row.get("action_values"), action_type)
        if value is not None:
            add("purchase_value", value, currency, f"action_values[{action_type}] (Meta's default attribution window)")
            break
    for percent, key in ((25, "video_p25_watched_actions"), (50, "video_p50_watched_actions"),
                         (75, "video_p75_watched_actions"), (95, "video_p95_watched_actions"),
                         (100, "video_p100_watched_actions")):
        add(f"video_{percent}_percent_views", _action_value(row.get(key)), "count", key)
    return metrics


def fetch_meta(ad_id: str, *, settings: Settings | None = None, client: httpx.Client | None = None) -> list[SyncedMetric]:
    settings = settings or get_settings()
    if not settings.meta_access_token:
        raise ConnectorError("META_NOT_CONFIGURED", "Set META_ACCESS_TOKEN on the server to sync Meta results.", 409)
    if not ad_id.isdigit():
        raise ConnectorError("META_AD_ID_INVALID", "A Meta ad ID contains digits only.", 422)
    url = f"https://graph.facebook.com/{settings.meta_graph_api_version}/{ad_id}/insights"
    params = {"fields": META_FIELDS, "date_preset": "maximum", "access_token": settings.meta_access_token}
    owns_client = client is None
    client = client or httpx.Client(timeout=20)
    try:
        response = client.get(url, params=params)
    except httpx.HTTPError as error:
        raise ConnectorError("META_UNREACHABLE", "Meta could not be reached. Try again later.") from error
    finally:
        if owns_client:
            client.close()
    if response.status_code != 200:
        message = "Meta refused the request."
        try:
            message = f"Meta refused the request: {response.json()['error']['message']}"[:300]
        except (ValueError, KeyError, TypeError):
            pass
        raise ConnectorError("META_REQUEST_FAILED", message)
    try:
        return parse_meta_insights(response.json())
    except ValueError as error:
        raise ConnectorError("META_RESPONSE_INVALID", "Meta returned results in an unexpected format.") from error


def _youtube_access_token(settings: Settings, client: httpx.Client) -> str:
    try:
        response = client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": settings.youtube_oauth_client_id,
                "client_secret": settings.youtube_oauth_client_secret,
                "refresh_token": settings.youtube_oauth_refresh_token,
                "grant_type": "refresh_token",
            },
        )
    except httpx.HTTPError as error:
        raise ConnectorError("YOUTUBE_UNREACHABLE", "Google sign-in could not be reached.") from error
    if response.status_code != 200:
        raise ConnectorError("YOUTUBE_AUTH_FAILED", "Google refused the YouTube sign-in. Check the OAuth settings.")
    token = response.json().get("access_token")
    if not isinstance(token, str) or not token:
        raise ConnectorError("YOUTUBE_AUTH_FAILED", "Google returned no access token.")
    return token


def _report(client: httpx.Client, token: str, params: dict[str, str]) -> Mapping[str, Any]:
    try:
        response = client.get(
            "https://youtubeanalytics.googleapis.com/v2/reports",
            params=params,
            headers={"Authorization": f"Bearer {token}"},
        )
    except httpx.HTTPError as error:
        raise ConnectorError("YOUTUBE_UNREACHABLE", "YouTube Analytics could not be reached.") from error
    if response.status_code != 200:
        raise ConnectorError("YOUTUBE_REQUEST_FAILED", "YouTube Analytics refused the request.")
    data = response.json()
    if not isinstance(data, Mapping):
        raise ConnectorError("YOUTUBE_RESPONSE_INVALID", "YouTube returned results in an unexpected format.")
    return data


def parse_youtube(totals: Mapping[str, Any], retention: Mapping[str, Any] | None) -> list[SyncedMetric]:
    headers = [str(item.get("name")) for item in totals.get("columnHeaders", []) if isinstance(item, Mapping)]
    rows = totals.get("rows") or []
    metrics: list[SyncedMetric] = []
    if rows and isinstance(rows[0], list):
        values = dict(zip(headers, rows[0]))
        mapping = (
            ("views", "views", "count", 1.0),
            ("estimatedMinutesWatched", "watch_time_hours", "hours", 1 / 60),
            ("averageViewDuration", "average_view_duration", "seconds", 1.0),
            ("averageViewPercentage", "average_percentage_viewed", "percent", 1.0),
            ("subscribersGained", "subscribers_gained", "count", 1.0),
        )
        for source, name, unit, factor in mapping:
            number = _number(values.get(source))
            if number is not None:
                metrics.append(SyncedMetric(name, round(number * factor, 4), unit, f"YouTube Analytics metric: {source} (lifetime)"))
    if retention:
        points = []
        for row in retention.get("rows") or []:
            if isinstance(row, list) and len(row) >= 2:
                ratio, watch = _number(row[0]), _number(row[1])
                if ratio is not None and watch is not None:
                    points.append([round(ratio, 4), round(watch, 4)])
        if points:
            metrics.append(SyncedMetric(
                "retention_curve", {"points": points}, "share of viewers",
                "YouTube Analytics audienceWatchRatio by elapsedVideoTimeRatio",
            ))
    return metrics


def fetch_youtube(video_id: str, *, settings: Settings | None = None, client: httpx.Client | None = None) -> list[SyncedMetric]:
    settings = settings or get_settings()
    if not (settings.youtube_oauth_refresh_token and settings.youtube_oauth_client_id and settings.youtube_oauth_client_secret):
        raise ConnectorError(
            "YOUTUBE_NOT_CONFIGURED",
            "Set YOUTUBE_OAUTH_CLIENT_ID, YOUTUBE_OAUTH_CLIENT_SECRET and YOUTUBE_OAUTH_REFRESH_TOKEN to sync YouTube results.",
            409,
        )
    if not (6 <= len(video_id) <= 20) or not all(character.isalnum() or character in "-_" for character in video_id):
        raise ConnectorError("YOUTUBE_VIDEO_ID_INVALID", "That does not look like a YouTube video ID.", 422)
    owns_client = client is None
    client = client or httpx.Client(timeout=20)
    try:
        token = _youtube_access_token(settings, client)
        base = {
            "ids": "channel==MINE",
            "startDate": "2005-01-01",
            "endDate": date.today().isoformat(),
            "filters": f"video=={video_id}",
        }
        totals = _report(client, token, {**base, "metrics": YOUTUBE_METRICS})
        try:
            retention = _report(client, token, {**base, "metrics": "audienceWatchRatio", "dimensions": "elapsedVideoTimeRatio"})
        except ConnectorError:
            retention = None
    finally:
        if owns_client:
            client.close()
    return parse_youtube(totals, retention)


def sync_horizon() -> str:
    return f"lifetime to {datetime.now(timezone.utc).date().isoformat()}"
