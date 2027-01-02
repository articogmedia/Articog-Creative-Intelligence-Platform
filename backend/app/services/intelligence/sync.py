"""Sync posted-ad results into outcome records, by hand or on the daily schedule."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import AdPlatformLink, Asset, OutcomeRecord, Project, ReviewJob
from app.services.audit import record_audit_event
from app.services.intelligence import connectors
from app.services.outcomes import creative_version_hash, hash_file
from app.services.storage import get_storage_backend

logger = logging.getLogger("articog.intelligence.sync")


class SyncMediaUnavailable(RuntimeError):
    pass


def _video_path(asset: Asset):
    try:
        path = get_storage_backend(get_settings()).local_path(asset.storage_key)
    except Exception:  # noqa: BLE001
        return None
    return path if path.is_file() else None


def sync_ad_link(session: Session, link: AdPlatformLink, actor_user_id: str | None) -> int:
    """Fetch and store results for one linked ad. Raises connectors.ConnectorError or SyncMediaUnavailable."""
    project = session.get(Project, link.project_id)
    asset = session.get(Asset, link.asset_id)
    if project is None or asset is None or asset.deleted_at is not None:
        raise SyncMediaUnavailable("The linked video is no longer available.")
    try:
        metrics = connectors.fetch_meta(link.external_id) if link.platform == "meta" else connectors.fetch_youtube(link.external_id)
    except connectors.ConnectorError as error:
        link.last_synced_at = datetime.now(timezone.utc)
        link.last_sync_status = "failed"
        link.last_sync_message = error.message[:500]
        session.commit()
        raise
    path = _video_path(asset)
    if path is None:
        raise SyncMediaUnavailable("The linked video file is not available on this server.")
    media_hash = hash_file(path)
    job = session.scalar(
        select(ReviewJob).where(ReviewJob.workspace_id == link.workspace_id, ReviewJob.main_asset_id == asset.id)
        .order_by(ReviewJob.created_at.desc())
    )
    spend = next((metric for metric in metrics if metric.name == "spend"), None)
    horizon = connectors.sync_horizon()
    for metric in metrics:
        value_json = (
            {**metric.value, "unit": metric.unit, "source": f"{link.platform}_api"}
            if isinstance(metric.value, dict)
            else {"value": metric.value, "unit": metric.unit, "source": f"{link.platform}_api"}
        )
        session.add(OutcomeRecord(
            workspace_id=link.workspace_id, project_id=project.id, asset_id=asset.id, job_id=job.id if job else None,
            creative_version_hash=creative_version_hash(media_hash, asset.version), platform_account=link.account_id,
            goal=project.objective, metric_definition=metric.definition[:500], observation_horizon=horizon,
            spend=f"{spend.value} {spend.unit}" if spend else "not reported by API", audience=project.audience,
            placements=project.platform_placement, consent=True, client_id=link.client_id, media_hash=media_hash,
            version=asset.version, metric_name=metric.name, value_json=value_json,
        ))
    link.last_synced_at = datetime.now(timezone.utc)
    link.last_sync_status = "ok" if metrics else "no_data"
    link.last_sync_message = f"{len(metrics)} metric(s) saved." if metrics else "The platform returned no results yet."
    record_audit_event(session, workspace_id=link.workspace_id, action="ad_link.synced", entity_type="ad_link",
                       entity_id=link.id, actor_user_id=actor_user_id,
                       details={"metrics": len(metrics), "scheduled": actor_user_id is None})
    session.commit()
    return len(metrics)


def sync_due_links(session: Session, *, now: datetime | None = None, min_age_hours: float = 20.0) -> dict[str, int]:
    """Daily job: sync every linked ad not synced in the last ``min_age_hours`` hours."""
    now = now or datetime.now(timezone.utc)
    synced = failed = skipped = 0
    for link in session.scalars(select(AdPlatformLink).order_by(AdPlatformLink.created_at)).all():
        last = link.last_synced_at
        if last is not None and (last if last.tzinfo else last.replace(tzinfo=timezone.utc)) > now - timedelta(hours=min_age_hours):
            skipped += 1
            continue
        try:
            sync_ad_link(session, link, None)
            synced += 1
        except (connectors.ConnectorError, SyncMediaUnavailable) as error:
            session.rollback()
            failed += 1
            logger.info("Scheduled sync of ad link %s failed: %s", link.id, error)
    return {"synced": synced, "failed": failed, "skipped": skipped}
