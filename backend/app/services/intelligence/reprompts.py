"""Re-prompt pack: approved regeneration prompts handed to the generator.

The pack lists every finding on an AI-generated shot that has a saved
regeneration prompt. It can be downloaded, or sent to a generation platform
through a webhook signed with a shared secret.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.models import Asset, EvidenceRecord, Finding, Project, ReviewJob


class RepromptError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def reprompt_pack(session: Session, job: ReviewJob) -> dict[str, Any]:
    project = session.get(Project, job.project_id)
    asset = session.get(Asset, job.main_asset_id)
    findings = session.scalars(
        select(Finding).where(Finding.workspace_id == job.workspace_id, Finding.job_id == job.id).order_by(Finding.created_at)
    ).all()
    shots = []
    for finding in findings:
        prompt = (finding.regeneration_prompt or "").strip()
        if not finding.ai_generated_shot or not prompt:
            continue
        evidence = session.scalars(
            select(EvidenceRecord).where(EvidenceRecord.finding_id == finding.id).order_by(EvidenceRecord.start_seconds)
        ).all()
        start = min((item.start_seconds for item in evidence), default=None)
        end = max((item.end_seconds for item in evidence), default=None)
        shots.append({
            "finding_id": finding.id,
            "severity": finding.severity,
            "title": finding.title,
            "problem": finding.description,
            "start_seconds": start,
            "end_seconds": end,
            "regeneration_prompt": prompt,
        })
    return {
        "pack_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "project": {"id": job.project_id, "name": project.name if project else None, "video_type": project.video_type if project else None},
        "video": {"asset_id": job.main_asset_id, "version": asset.version if asset else None, "file_name": asset.original_filename if asset else None},
        "review_job_id": job.id,
        "shots": shots,
    }


def pack_as_text(pack: dict[str, Any]) -> str:
    lines = [f"Re-prompt pack: {pack['project']['name']} (version {pack['video']['version']})", ""]
    for index, shot in enumerate(pack["shots"], start=1):
        when = (
            f"{shot['start_seconds']:.2f}–{shot['end_seconds']:.2f}s"
            if isinstance(shot["start_seconds"], (int, float)) and isinstance(shot["end_seconds"], (int, float))
            else "time not recorded"
        )
        lines += [f"{index}. {shot['title']} ({when}, {shot['severity'].replace('_', ' ')})",
                  f"   Problem: {shot['problem']}", "   Prompt:", *[f"   {line}" for line in shot["regeneration_prompt"].splitlines()], ""]
    return "\n".join(lines)


def send_pack(pack: dict[str, Any], settings: Settings | None = None, client: httpx.Client | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    if not settings.generation_webhook_url:
        raise RepromptError("GENERATION_WEBHOOK_NOT_CONFIGURED", "Set GENERATION_WEBHOOK_URL on the server to send packs.")
    from urllib.parse import urlsplit

    target = urlsplit(settings.generation_webhook_url)
    local = target.hostname in {"localhost", "127.0.0.1", "::1"}
    if target.scheme != "https" and not (target.scheme == "http" and local):
        raise RepromptError("GENERATION_WEBHOOK_INSECURE", "GENERATION_WEBHOOK_URL must use https://.")
    if not settings.generation_webhook_secret:
        raise RepromptError("GENERATION_WEBHOOK_SECRET_MISSING", "Set GENERATION_WEBHOOK_SECRET so the receiver can verify packs.")
    if not pack["shots"]:
        raise RepromptError("REPROMPT_PACK_EMPTY", "Save at least one regeneration prompt before sending a pack.", 422)
    body = json.dumps(pack, ensure_ascii=False, sort_keys=True).encode("utf-8")
    signature = hmac.new(settings.generation_webhook_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    owns_client = client is None
    client = client or httpx.Client(timeout=15)
    try:
        response = client.post(
            settings.generation_webhook_url,
            content=body,
            headers={"Content-Type": "application/json", "X-Articog-Signature": f"sha256={signature}"},
        )
    except httpx.HTTPError as error:
        raise RepromptError("GENERATION_WEBHOOK_UNREACHABLE", "The generation platform could not be reached.", 502) from error
    finally:
        if owns_client:
            client.close()
    if response.status_code >= 300:
        raise RepromptError("GENERATION_WEBHOOK_REJECTED", f"The generation platform answered {response.status_code}.", 502)
    return {"sent": True, "shots": len(pack["shots"]), "status_code": response.status_code}
