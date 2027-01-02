"""Revision tasks: every finding or below-benchmark parameter becomes a task an editor can act on."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Sequence

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import EvidenceRecord, Finding, Project, ReviewJob, RevisionTask, StageReview
from app.services.benchmark import BenchmarkSettingsView, evaluate_creative_check
from app.services.studio.corrections import (
    METHODS,
    build_correction_prompt,
    estimate_cost,
    method_for_finding,
    method_for_parameter,
)

logger = logging.getLogger("articog.studio.revisions")
OPEN_STATUSES = {"open", "in_progress"}
TASK_STATUSES = {"open", "in_progress", "fixed", "verified", "wont_fix"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _finding_times(session: Session, finding: Finding) -> tuple[float | None, float | None]:
    evidence = session.scalars(select(EvidenceRecord).where(EvidenceRecord.finding_id == finding.id)).all()
    starts = [e.start_seconds for e in evidence if e.start_seconds is not None]
    ends = [e.end_seconds for e in evidence if e.end_seconds is not None]
    return (min(starts) if starts else None, max(ends) if ends else None)


def _upsert(session: Session, workspace_id: str, source_type: str, source_id: str, values: dict[str, Any]) -> tuple[RevisionTask, bool]:
    task = session.scalar(select(RevisionTask).where(RevisionTask.workspace_id == workspace_id,
                                                     RevisionTask.source_type == source_type, RevisionTask.source_id == source_id))
    if task is not None:
        return task, False
    task = RevisionTask(workspace_id=workspace_id, source_type=source_type, source_id=source_id, **values)
    session.add(task)
    return task, True


def tasks_from_job(session: Session, job: ReviewJob, project: Project, settings: BenchmarkSettingsView, *,
                   user_id: str | None, target_model: str | None, rates: dict[str, Any], references: Sequence[str]) -> list[RevisionTask]:
    created: list[RevisionTask] = []
    findings = session.scalars(select(Finding).where(Finding.job_id == job.id, Finding.workspace_id == job.workspace_id)).all()
    from app.db.models import ReviewerDecision

    decided = {
        d.finding_id for d in session.scalars(select(ReviewerDecision).where(
            ReviewerDecision.workspace_id == job.workspace_id,
            ReviewerDecision.finding_id.in_([f.id for f in findings] or [""]),
        )).all()
        if getattr(d, "decision", None) in {"rejected", "intentional"}
    }
    for finding in findings:
        if finding.severity not in {"must_fix", "should_fix"} or finding.id in decided:
            continue
        start, end = _finding_times(session, finding)
        duration = (end - start) if start is not None and end is not None else None
        method, area = method_for_finding(f"{finding.title} {finding.description} {finding.code}",
                                          ai_generated_shot=bool(finding.ai_generated_shot), duration_seconds=duration)
        values = {
            "project_id": project.id, "job_id": job.id, "asset_id": job.main_asset_id, "title": finding.title[:240],
            "problem": finding.description, "why_it_matters": None, "required_correction": finding.suggested_fix,
            "correction_method": method, "severity": finding.severity, "area": area, "start_seconds": start, "end_seconds": end,
            "created_by_user_id": user_id, "reference_ids_json": list(references),
        }
        if METHODS[method]["generation"]:
            model = target_model or "seedance"
            generated = build_correction_prompt(model, problem=finding.title, correction=finding.suggested_fix,
                                                original_prompt=finding.regeneration_prompt, references=references,
                                                duration_seconds=duration, keep_unchanged=["camera angle", "lighting", "character position"])
            values.update({"target_model": model, "original_prompt": finding.regeneration_prompt, "prompt": generated["prompt"],
                           "negative_prompt": generated["negative_prompt"],
                           "keep_unchanged_json": ["camera angle", "lighting", "character position"],
                           "estimated_cost_usd": estimate_cost(method, model, duration, rates)})
        task, is_new = _upsert(session, job.workspace_id, "finding", finding.id, values)
        if is_new:
            created.append(task)
    benchmark = evaluate_creative_check(job.check_results_json, settings)
    for parameter in benchmark.get("parameters", []):
        if parameter["status"] != "below_benchmark":
            continue
        method, area = method_for_parameter(parameter["criterion_id"])
        values = {
            "project_id": project.id, "job_id": job.id, "asset_id": job.main_asset_id,
            "title": f"{parameter['label']}: {parameter['score']:.1f} against {benchmark['benchmark']:.1f}",
            "problem": "; ".join(str(e.get("observation", e)) if isinstance(e, dict) else str(e) for e in parameter.get("evidence") or [])
                       or f"{parameter['label']} is below the benchmark.",
            "why_it_matters": "Mandatory parameter: approval is blocked until it reaches the benchmark." if parameter["mandatory"]
                              else "Below Articog's quality benchmark.",
            "required_correction": parameter.get("suggested_fix") or f"Raise {parameter['label'].lower()} to the benchmark.",
            "correction_method": method, "severity": "must_fix" if parameter["mandatory"] else "should_fix", "area": area,
            "parameter_id": parameter["criterion_id"], "current_score": parameter["score"], "required_score": benchmark["benchmark"],
            "created_by_user_id": user_id,
        }
        task, is_new = _upsert(session, job.workspace_id, "parameter", f"{job.id}:{parameter['criterion_id']}", values)
        if is_new:
            created.append(task)
    return created


def tasks_from_stage_review(session: Session, review: StageReview, cards: Sequence[dict[str, Any]], *, user_id: str | None,
                            rates: dict[str, Any]) -> list[RevisionTask]:
    created = []
    for card in cards:
        if card["severity"] not in {"must_fix", "should_fix"}:
            continue
        generation = card.get("generation") or {}
        values = {
            "project_id": review.project_id, "stage_review_id": review.id, "asset_id": card.get("asset_id"),
            "title": f"{review.title} v{review.version}: {card['title']}"[:240], "problem": card.get("problem") or card["title"],
            "why_it_matters": card.get("why_it_matters"), "required_correction": card.get("required_correction") or "",
            "correction_method": card["method"], "severity": card["severity"], "area": card.get("area") or "other",
            "parameter_id": card["id"].removeprefix("parameter-") if card["source"] == "parameter" else None,
            "current_score": card.get("current_score"), "required_score": card.get("required_score"),
            "start_seconds": card.get("start_seconds"), "target_model": generation.get("model"),
            "prompt": card.get("prompt") or generation.get("prompt"), "negative_prompt": generation.get("negative_prompt"),
            "estimated_cost_usd": estimate_cost(card["method"], generation.get("model"), None, rates),
            "created_by_user_id": user_id,
        }
        task, is_new = _upsert(session, review.workspace_id, "stage_card", f"{review.id}:{card['id']}", values)
        if is_new:
            created.append(task)
    return created


def tasks_from_consistency(session: Session, job: ReviewJob, findings: Sequence[dict[str, Any]], *, user_id: str | None,
                           target_model: str | None, references: Sequence[str], rates: dict[str, Any]) -> list[RevisionTask]:
    created = []
    for finding in findings:
        model = target_model or "seedance"
        duration = (finding.get("end_seconds") or 0) - (finding.get("start_seconds") or 0) or None
        generated = build_correction_prompt(model, problem=finding["title"], correction=finding["fix"], references=references,
                                            duration_seconds=duration, keep_unchanged=["camera angle", "lighting", "framing"])
        values = {
            "project_id": job.project_id, "job_id": job.id, "asset_id": job.main_asset_id, "title": finding["title"][:240],
            "problem": finding["detail"], "why_it_matters": "Consistency with the locked references.", "required_correction": finding["fix"],
            "correction_method": finding.get("method") or "regenerate_shot", "severity": finding.get("severity") or "should_fix",
            "area": finding.get("area") or "visual_quality", "start_seconds": finding.get("start_seconds"), "end_seconds": finding.get("end_seconds"),
            "shot_label": finding.get("shot_label"), "target_model": model, "prompt": generated["prompt"],
            "negative_prompt": generated["negative_prompt"], "keep_unchanged_json": ["camera angle", "lighting", "framing"],
            "reference_ids_json": [finding["reference_id"]] if finding.get("reference_id") else [],
            "estimated_cost_usd": estimate_cost("regenerate_shot", model, duration, rates), "created_by_user_id": user_id,
        }
        key = f"{job.id}:{finding['code']}:{finding.get('shot_label') or finding.get('start_seconds')}:{finding.get('reference_id') or ''}"
        task, is_new = _upsert(session, job.workspace_id, "consistency", key[:120], values)
        if is_new:
            created.append(task)
    return created


def verify_against_job(session: Session, task: RevisionTask, new_job: ReviewJob, settings: BenchmarkSettingsView) -> dict[str, Any]:
    """Compare a fixed task with the review of the next version."""
    if task.source_type == "finding" and task.source_id:
        old = session.get(Finding, task.source_id)
        if old is None:
            return {"verdict": "unknown", "detail": "The original finding no longer exists."}
        same = session.scalars(select(Finding).where(Finding.job_id == new_job.id, Finding.code == old.code)).all()
        for candidate in same:
            start, end = _finding_times(session, candidate)
            if task.start_seconds is None or start is None or (start <= (task.end_seconds or task.start_seconds) + 1 and (end or start) >= task.start_seconds - 1):
                return {"verdict": "still_present", "detail": f"“{candidate.title}” appears again in the new version."}
        return {"verdict": "fixed", "detail": "The finding does not appear in the new version."}
    if task.source_type == "parameter" and task.parameter_id:
        benchmark = evaluate_creative_check(new_job.check_results_json, settings)
        parameter = next((p for p in benchmark.get("parameters", []) if p["criterion_id"] == task.parameter_id), None)
        if parameter is None or parameter["score"] is None:
            return {"verdict": "unknown", "detail": "The new version has no score for this parameter yet."}
        if parameter["status"] == "passed":
            return {"verdict": "fixed", "detail": f"Now {parameter['score']:.1f}, at or above the benchmark."}
        return {"verdict": "still_present", "detail": f"Still {parameter['score']:.1f}, below {benchmark['benchmark']:.1f}."}
    return {"verdict": "unknown", "detail": "Check this task by eye against the new version."}


def task_view(task: RevisionTask, names: dict[str, str] | None = None) -> dict[str, Any]:
    names = names or {}
    return {
        "id": task.id, "project_id": task.project_id, "source_type": task.source_type, "job_id": task.job_id,
        "stage_review_id": task.stage_review_id, "asset_id": task.asset_id, "title": task.title, "problem": task.problem,
        "why_it_matters": task.why_it_matters, "required_correction": task.required_correction,
        "correction_method": task.correction_method, "method_label": METHODS.get(task.correction_method, METHODS["other"])["label"],
        "method_cost": METHODS.get(task.correction_method, METHODS["other"])["cost"], "severity": task.severity, "area": task.area,
        "parameter_id": task.parameter_id, "current_score": task.current_score, "required_score": task.required_score,
        "gap": round(task.required_score - task.current_score, 2) if task.required_score is not None and task.current_score is not None else None,
        "start_seconds": task.start_seconds, "end_seconds": task.end_seconds, "shot_label": task.shot_label,
        "target_model": task.target_model, "original_prompt": task.original_prompt, "prompt": task.prompt,
        "negative_prompt": task.negative_prompt, "keep_unchanged": task.keep_unchanged_json or [],
        "reference_ids": task.reference_ids_json or [], "assignee_user_id": task.assignee_user_id,
        "assignee_name": names.get(task.assignee_user_id or ""), "status": task.status, "due_date": task.due_date,
        "estimated_cost_usd": task.estimated_cost_usd, "verification_note": task.verification_note,
        "created_at": task.created_at, "resolved_at": task.resolved_at, "verified_at": task.verified_at,
    }


def notify_slack(text: str) -> bool:
    url = get_settings().slack_webhook_url
    if not url or not url.startswith("https://hooks.slack.com/"):
        return False
    try:
        response = httpx.post(url, content=json.dumps({"text": text[:3000]}), headers={"Content-Type": "application/json"}, timeout=10)
        return response.status_code < 300
    except httpx.HTTPError:
        logger.warning("Slack notification failed.")
        return False
