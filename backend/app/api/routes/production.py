"""Routes for revision tasks, team quality, AI calibration, review exports and provenance."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import select

from app.api.deps import (
    CalibrationManageDep,
    CreativeSubmitDep,
    SessionDep,
    TaskManageDep,
    TeamReadDep,
    WorkspaceDep,
)
from app.core.config import get_settings
from app.core.permissions import Permission, has_permission
from app.db.models import (
    Asset,
    CalibrationCase,
    EvidenceRecord,
    Finding,
    GenerationRecord,
    Project,
    ReviewJob,
    RevisionTask,
    StageReview,
    User,
)
from app.schemas.studio import (
    CalibrationCaseCreate,
    CalibrationRatingsWrite,
    ExpectedFindingsWrite,
    GenerationRecordWrite,
    TaskCreateFromJob,
    TaskManualCreate,
    TaskUpdate,
    TaskVerify,
)
from app.services.audit import record_audit_event
from app.services.benchmark import evaluate_creative_check
from app.services.projects import get_project
from app.services.studio import calibration, revisions, settings as benchmark_settings, stages, team
from app.services.studio.corrections import METHODS, build_correction_prompt, estimate_cost
from app.services.studio.exports import markers_csv, premiere_xml, resolve_edl, review_pdf

router = APIRouter(tags=["production"])


def _audit(session: SessionDep, user: Any, action: str, entity_type: str, entity_id: str | None, **details: Any) -> None:
    record_audit_event(session, workspace_id=user.workspace_id, action=action, entity_type=entity_type,
                       entity_id=entity_id, actor_user_id=user.user_id, details=details or None)


def _names(session: SessionDep, workspace_id: str) -> dict[str, str]:
    return {u.id: u.display_name for u in session.scalars(select(User).where(User.workspace_id == workspace_id)).all()}


def _job(session: SessionDep, workspace_id: str, job_id: UUID | str) -> ReviewJob:
    job = session.scalar(select(ReviewJob).where(ReviewJob.id == str(job_id), ReviewJob.workspace_id == workspace_id))
    if job is None:
        raise HTTPException(status_code=404, detail={"code": "JOB_NOT_FOUND"})
    return job


def _reference_labels(session: SessionDep, workspace_id: str, project_id: str) -> list[str]:
    return [f"{ref['kind']}: {ref['name']}" for ref in stages.locked_references(session, workspace_id, project_id)]


# ---------------------------------------------------------------------------
# Revision tasks
# ---------------------------------------------------------------------------


@router.get("/tasks")
def list_tasks(user: WorkspaceDep, session: SessionDep, project_id: str | None = Query(default=None),
               status: str | None = Query(default=None), mine: bool = Query(default=False),
               job_id: str | None = Query(default=None)) -> dict[str, Any]:
    query = select(RevisionTask, Project.name).join(Project, Project.id == RevisionTask.project_id).where(RevisionTask.workspace_id == user.workspace_id)
    if project_id:
        query = query.where(RevisionTask.project_id == project_id)
    if job_id:
        query = query.where(RevisionTask.job_id == job_id)
    if status == "active":
        query = query.where(RevisionTask.status.in_(["open", "in_progress", "fixed"]))
    elif status:
        query = query.where(RevisionTask.status == status)
    if mine:
        query = query.where(RevisionTask.assignee_user_id == user.user_id)
    names = _names(session, user.workspace_id)
    rows = session.execute(query.order_by(RevisionTask.created_at.desc()).limit(500)).all()
    order = {"must_fix": 0, "should_fix": 1, "can_accept": 2}
    items = [{**revisions.task_view(task, names), "project_name": project_name} for task, project_name in rows]
    items.sort(key=lambda item: ({"open": 0, "in_progress": 1, "fixed": 2, "verified": 3, "wont_fix": 4}.get(item["status"], 5),
                                 order.get(item["severity"], 3)))
    counts: dict[str, int] = {}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    people = [{"id": uid, "name": name} for uid, name in sorted(names.items(), key=lambda pair: pair[1].casefold())]
    return {"items": items, "counts": counts, "people": people,
            "estimated_open_cost_usd": round(sum(i["estimated_cost_usd"] or 0 for i in items if i["status"] in {"open", "in_progress"}), 2)}


@router.post("/jobs/{job_id}/tasks", status_code=201)
def create_tasks_from_job(job_id: UUID, payload: TaskCreateFromJob, user: TaskManageDep, session: SessionDep) -> dict[str, Any]:
    job = _job(session, user.workspace_id, job_id)
    project = session.get(Project, job.project_id)
    settings = benchmark_settings.load(session, user.workspace_id)
    created = revisions.tasks_from_job(session, job, project, settings, user_id=user.user_id, target_model=payload.target_model,
                                       rates=benchmark_settings.rates(session, user.workspace_id),
                                       references=_reference_labels(session, user.workspace_id, project.id))
    _audit(session, user, "tasks.created_from_review", "review_job", job.id, created=len(created))
    session.commit()
    names = _names(session, user.workspace_id)
    return {"created": len(created), "items": [revisions.task_view(task, names) for task in created]}


@router.post("/jobs/{job_id}/consistency/tasks", status_code=201)
def create_tasks_from_consistency(job_id: UUID, payload: TaskCreateFromJob, user: TaskManageDep, session: SessionDep) -> dict[str, Any]:
    from app.api.routes.studio import job_consistency

    job = _job(session, user.workspace_id, job_id)
    result = job_consistency(UUID(job.id), user, session)
    created = revisions.tasks_from_consistency(session, job, result["findings"], user_id=user.user_id, target_model=payload.target_model,
                                               references=_reference_labels(session, user.workspace_id, job.project_id),
                                               rates=benchmark_settings.rates(session, user.workspace_id))
    _audit(session, user, "tasks.created_from_consistency", "review_job", job.id, created=len(created))
    session.commit()
    names = _names(session, user.workspace_id)
    return {"created": len(created), "items": [revisions.task_view(task, names) for task in created], "consistency": result}


@router.post("/stage-reviews/{review_id}/tasks", status_code=201)
def create_tasks_from_stage(review_id: UUID, user: TaskManageDep, session: SessionDep) -> dict[str, Any]:
    review = session.scalar(select(StageReview).where(StageReview.id == str(review_id), StageReview.workspace_id == user.workspace_id))
    if review is None:
        raise HTTPException(status_code=404, detail={"code": "STAGE_REVIEW_NOT_FOUND"})
    project = session.get(Project, review.project_id)
    cards = stages.correction_cards(review, project, stages.locked_references(session, user.workspace_id, project.id))
    created = revisions.tasks_from_stage_review(session, review, cards, user_id=user.user_id,
                                                rates=benchmark_settings.rates(session, user.workspace_id))
    _audit(session, user, "tasks.created_from_stage_review", "stage_review", review.id, created=len(created))
    session.commit()
    names = _names(session, user.workspace_id)
    return {"created": len(created), "items": [revisions.task_view(task, names) for task in created]}


@router.post("/tasks", status_code=201)
def create_task(payload: TaskManualCreate, user: TaskManageDep, session: SessionDep) -> dict[str, Any]:
    project = get_project(session, user.workspace_id, UUID(payload.project_id))
    if payload.correction_method not in METHODS:
        raise HTTPException(status_code=422, detail={"code": "METHOD_UNKNOWN", "message": "Unknown correction method."})
    if payload.job_id:
        _job(session, user.workspace_id, payload.job_id)
    if payload.assignee_user_id:
        _assignee(session, user.workspace_id, payload.assignee_user_id)
    task = RevisionTask(workspace_id=user.workspace_id, project_id=project.id, source_type="manual", source_id=None,
                        job_id=payload.job_id, title=payload.title, problem=payload.problem, required_correction=payload.required_correction,
                        correction_method=payload.correction_method, severity=payload.severity, area="other",
                        start_seconds=payload.start_seconds, end_seconds=payload.end_seconds, assignee_user_id=payload.assignee_user_id,
                        due_date=payload.due_date, created_by_user_id=user.user_id)
    session.add(task)
    session.flush()
    _audit(session, user, "task.created", "revision_task", task.id)
    session.commit()
    if task.assignee_user_id:
        _notify_assignment(session, task, user)
    return revisions.task_view(task, _names(session, user.workspace_id))


def _assignee(session: SessionDep, workspace_id: str, user_id: str) -> User:
    person = session.scalar(select(User).where(User.id == user_id, User.workspace_id == workspace_id))
    if person is None:
        raise HTTPException(status_code=422, detail={"code": "ASSIGNEE_UNKNOWN", "message": "That person is not in this workspace."})
    return person


def _task(session: SessionDep, workspace_id: str, task_id: UUID) -> RevisionTask:
    task = session.scalar(select(RevisionTask).where(RevisionTask.id == str(task_id), RevisionTask.workspace_id == workspace_id))
    if task is None:
        raise HTTPException(status_code=404, detail={"code": "TASK_NOT_FOUND"})
    return task


def _notify_assignment(session: SessionDep, task: RevisionTask, user: Any) -> None:
    names = _names(session, task.workspace_id)
    project = session.get(Project, task.project_id)
    revisions.notify_slack(f"Revision task for {names.get(task.assignee_user_id or '', 'someone')} on {project.name if project else 'a project'}: "
                           f"{task.title} ({task.severity.replace('_', ' ')}). Assigned by {user.display_name}.")


@router.patch("/tasks/{task_id}")
def update_task(task_id: UUID, payload: TaskUpdate, user: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    task = _task(session, user.workspace_id, task_id)
    manager = has_permission(user.role, Permission.TASK_MANAGE)
    is_assignee = task.assignee_user_id == user.user_id
    changes = payload.model_dump(exclude_unset=True)
    manager_fields = {"assignee_user_id", "clear_assignee", "due_date", "target_model", "correction_method", "keep_unchanged"}
    if not manager and (set(changes) & manager_fields or not is_assignee):
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "Only the assignee can update this task's status."})
    if payload.status:
        if not manager and payload.status in {"verified"}:
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "A producer or creative director verifies fixes."})
        task.status = payload.status
        if payload.status in {"fixed", "wont_fix"}:
            task.resolved_at = datetime.now(timezone.utc)
        if payload.status == "verified":
            task.verified_at = datetime.now(timezone.utc)
            task.resolved_at = task.resolved_at or task.verified_at
        if payload.status in {"open", "in_progress"}:
            task.resolved_at = None
            task.verified_at = None
    assigned = False
    if payload.clear_assignee:
        task.assignee_user_id = None
    elif payload.assignee_user_id:
        _assignee(session, user.workspace_id, payload.assignee_user_id)
        assigned = task.assignee_user_id != payload.assignee_user_id
        task.assignee_user_id = payload.assignee_user_id
    if payload.due_date is not None:
        task.due_date = payload.due_date
    if payload.correction_method:
        if payload.correction_method not in METHODS:
            raise HTTPException(status_code=422, detail={"code": "METHOD_UNKNOWN", "message": "Unknown correction method."})
        task.correction_method = payload.correction_method
    if payload.keep_unchanged is not None:
        task.keep_unchanged_json = [item.strip()[:120] for item in payload.keep_unchanged if item.strip()]
    if payload.target_model or payload.keep_unchanged is not None:
        if METHODS.get(task.correction_method, {}).get("generation"):
            model = payload.target_model or task.target_model or "seedance"
            duration = (task.end_seconds - task.start_seconds) if task.start_seconds is not None and task.end_seconds is not None else None
            generated = build_correction_prompt(model, problem=task.title, correction=task.required_correction,
                                                original_prompt=task.original_prompt, keep_unchanged=task.keep_unchanged_json or [],
                                                references=_reference_labels(session, user.workspace_id, task.project_id), duration_seconds=duration)
            task.target_model = model
            task.prompt = generated["prompt"]
            task.negative_prompt = generated["negative_prompt"]
            task.estimated_cost_usd = estimate_cost(task.correction_method, model, duration, benchmark_settings.rates(session, user.workspace_id))
    if payload.note:
        task.verification_note = payload.note
    _audit(session, user, "task.updated", "revision_task", task.id, fields=sorted(changes))
    session.commit()
    if assigned:
        _notify_assignment(session, task, user)
    return revisions.task_view(task, _names(session, user.workspace_id))


@router.post("/tasks/{task_id}/verify")
def verify_task(task_id: UUID, payload: TaskVerify, user: TaskManageDep, session: SessionDep) -> dict[str, Any]:
    task = _task(session, user.workspace_id, task_id)
    new_job = _job(session, user.workspace_id, payload.job_id)
    if new_job.project_id != task.project_id:
        raise HTTPException(status_code=422, detail={"code": "JOB_OTHER_PROJECT", "message": "Pick a review of the same project."})
    if task.job_id and new_job.id == task.job_id:
        raise HTTPException(status_code=422, detail={"code": "SAME_REVIEW", "message": "Pick the review of the new version."})
    result = revisions.verify_against_job(session, task, new_job, benchmark_settings.load(session, user.workspace_id))
    if result["verdict"] == "fixed":
        task.status = "verified"
        task.verified_at = datetime.now(timezone.utc)
        task.resolved_at = task.resolved_at or task.verified_at
    elif result["verdict"] == "still_present":
        task.status = "open"
        task.resolved_at = None
    task.verification_note = result["detail"]
    _audit(session, user, "task.verified", "revision_task", task.id, verdict=result["verdict"], job_id=new_job.id)
    session.commit()
    return {**revisions.task_view(task, _names(session, user.workspace_id)), "verification": result}


# ---------------------------------------------------------------------------
# Team quality
# ---------------------------------------------------------------------------


@router.get("/team/quality")
def team_quality(user: TeamReadDep, session: SessionDep, days: int = Query(default=90, ge=7, le=365)) -> dict[str, Any]:
    return team.team_report(session, user.workspace_id, benchmark_settings.load(session, user.workspace_id), days=days)


@router.get("/team/me")
def my_quality(user: WorkspaceDep, session: SessionDep, days: int = Query(default=90, ge=7, le=365)) -> dict[str, Any]:
    return team.team_report(session, user.workspace_id, benchmark_settings.load(session, user.workspace_id), days=days, user_id=user.user_id)


# ---------------------------------------------------------------------------
# AI calibration
# ---------------------------------------------------------------------------


def _subject(session: SessionDep, workspace_id: str, subject_type: str, subject_id: str) -> tuple[str, Any]:
    if subject_type == "job":
        job = _job(session, workspace_id, subject_id)
        values = next((c.get("measured_values") for c in job.check_results_json or [] if isinstance(c, dict) and c.get("check_id") == "creative_effectiveness"), None) or {}
        rubric_id = values.get("rubric_id") or session.get(Project, job.project_id).video_type
        return rubric_id, job
    review = session.scalar(select(StageReview).where(StageReview.id == subject_id, StageReview.workspace_id == workspace_id))
    if review is None:
        raise HTTPException(status_code=404, detail={"code": "STAGE_REVIEW_NOT_FOUND"})
    return review.stage, review


def _case_view(case: CalibrationCase, names: dict[str, str]) -> dict[str, Any]:
    reference, disputes = calibration.reference_ratings({"ratings": case.ratings_json, "adjudicated": case.adjudicated_json})
    return {"id": case.id, "name": case.name, "rubric_id": case.rubric_id, "subject_type": case.subject_type, "subject_id": case.subject_id,
            "tags": case.case_tags_json or [], "notes": case.notes,
            "reviewers": [{"user_id": uid, "name": names.get(uid, "Former member"), "ratings": ratings} for uid, ratings in (case.ratings_json or {}).items()],
            "adjudicated": case.adjudicated_json or {}, "reference": reference, "disputes": disputes,
            "expected_findings": case.expected_findings_json or [], "created_at": case.created_at}


def _ai_side(session: SessionDep, case: CalibrationCase) -> dict[str, Any]:
    if case.subject_type == "job":
        job = session.get(ReviewJob, case.subject_id)
        if job is None:
            return {}
        values = next((c.get("measured_values") for c in job.check_results_json or [] if isinstance(c, dict) and c.get("check_id") == "creative_effectiveness"), None) or {}
        scale = values.get("rating_scale_max") if values.get("rating_scale_max") in (4, 10) else 4
        ratings = {c["criterion_id"]: round(float(c["rating"]) * 10 / scale, 2) for c in values.get("criteria") or []
                   if c.get("assessed_by") == "ai" and isinstance(c.get("rating"), (int, float))}
        findings = []
        for finding in session.scalars(select(Finding).where(Finding.job_id == job.id)).all():
            evidence = session.scalars(select(EvidenceRecord).where(EvidenceRecord.finding_id == finding.id)).all()
            findings.append({"title": finding.title, "severity": finding.severity,
                             "start": min((e.start_seconds for e in evidence), default=None), "end": max((e.end_seconds for e in evidence), default=None)})
        asset = session.get(Asset, job.main_asset_id)
        duration = ((asset.metadata_json or {}).get("duration_seconds") if asset else None) or 0
        return {"ratings": ratings, "findings": findings, "duration": duration}
    review = session.get(StageReview, case.subject_id)
    if review is None:
        return {}
    ratings = {c["criterion_id"]: float(c["rating"]) for c in (review.rubric_json or {}).get("criteria") or []
               if c.get("assessed_by") == "ai" and isinstance(c.get("rating"), (int, float))}
    return {"ratings": ratings, "findings": [], "duration": 0}


@router.get("/calibration/cases")
def list_cases(user: WorkspaceDep, session: SessionDep) -> list[dict[str, Any]]:
    names = _names(session, user.workspace_id)
    rows = session.scalars(select(CalibrationCase).where(CalibrationCase.workspace_id == user.workspace_id).order_by(CalibrationCase.created_at.desc())).all()
    return [_case_view(row, names) for row in rows]


@router.post("/calibration/cases", status_code=201)
def create_case(payload: CalibrationCaseCreate, user: CalibrationManageDep, session: SessionDep) -> dict[str, Any]:
    rubric_id, _subject_row = _subject(session, user.workspace_id, payload.subject_type, payload.subject_id)
    case = CalibrationCase(workspace_id=user.workspace_id, name=payload.name, rubric_id=rubric_id, subject_type=payload.subject_type,
                           subject_id=payload.subject_id, case_tags_json=payload.tags, notes=payload.notes, created_by_user_id=user.user_id)
    session.add(case)
    session.flush()
    _audit(session, user, "calibration.case_created", "calibration_case", case.id)
    session.commit()
    return _case_view(case, _names(session, user.workspace_id))


def _case(session: SessionDep, workspace_id: str, case_id: UUID) -> CalibrationCase:
    case = session.scalar(select(CalibrationCase).where(CalibrationCase.id == str(case_id), CalibrationCase.workspace_id == workspace_id))
    if case is None:
        raise HTTPException(status_code=404, detail={"code": "CALIBRATION_CASE_NOT_FOUND"})
    return case


@router.put("/calibration/cases/{case_id}/ratings")
def rate_case(case_id: UUID, payload: CalibrationRatingsWrite, user: CalibrationManageDep, session: SessionDep) -> dict[str, Any]:
    case = _case(session, user.workspace_id, case_id)
    ratings = dict(case.ratings_json or {})
    ratings[user.user_id] = payload.ratings
    case.ratings_json = ratings
    _audit(session, user, "calibration.rated", "calibration_case", case.id, parameters=len(payload.ratings))
    session.commit()
    return _case_view(case, _names(session, user.workspace_id))


@router.put("/calibration/cases/{case_id}/adjudication")
def adjudicate_case(case_id: UUID, payload: CalibrationRatingsWrite, user: CalibrationManageDep, session: SessionDep) -> dict[str, Any]:
    case = _case(session, user.workspace_id, case_id)
    case.adjudicated_json = {**(case.adjudicated_json or {}), **payload.ratings}
    _audit(session, user, "calibration.adjudicated", "calibration_case", case.id, parameters=len(payload.ratings))
    session.commit()
    return _case_view(case, _names(session, user.workspace_id))


@router.put("/calibration/cases/{case_id}/expected-findings")
def expected_findings(case_id: UUID, payload: ExpectedFindingsWrite, user: CalibrationManageDep, session: SessionDep) -> dict[str, Any]:
    case = _case(session, user.workspace_id, case_id)
    case.expected_findings_json = [item.model_dump() for item in payload.findings]
    _audit(session, user, "calibration.expected_findings_set", "calibration_case", case.id, findings=len(payload.findings))
    session.commit()
    return _case_view(case, _names(session, user.workspace_id))


@router.delete("/calibration/cases/{case_id}", status_code=204)
def delete_case(case_id: UUID, user: CalibrationManageDep, session: SessionDep) -> Response:
    case = _case(session, user.workspace_id, case_id)
    _audit(session, user, "calibration.case_deleted", "calibration_case", case.id)
    session.delete(case)
    session.commit()
    return Response(status_code=204)


@router.get("/calibration/report")
def calibration_report(user: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    cases = session.scalars(select(CalibrationCase).where(CalibrationCase.workspace_id == user.workspace_id)).all()
    payloads = [{"id": c.id, "name": c.name, "ratings": c.ratings_json, "adjudicated": c.adjudicated_json,
                 "expected_findings": c.expected_findings_json} for c in cases]
    results = [calibration.evaluate_case(payload, _ai_side(session, case)) for payload, case in zip(payloads, cases)]
    gate = calibration.benchmark_gate_self_test(benchmark_settings.load(session, user.workspace_id).default_benchmark)
    return {"summary": calibration.summarise(results, gate, calibration.inter_rater(payloads)), "cases": results, "benchmark_gate": gate,
            "targets": calibration.TARGETS}


@router.get("/calibration/promptfoo.yaml")
def calibration_export(user: CalibrationManageDep, session: SessionDep) -> Response:
    cases = session.scalars(select(CalibrationCase).where(CalibrationCase.workspace_id == user.workspace_id)).all()
    payloads = [{"id": c.id, "name": c.name, "subject_id": c.subject_id, "ratings": c.ratings_json, "adjudicated": c.adjudicated_json} for c in cases]
    settings = get_settings()
    model = settings.gemini_model if getattr(settings, "gemini_model", None) else "gemini"
    content = calibration.promptfoo_config(payloads, "Articog rubric prompt (export it from the review pipeline for the live step)", str(model))
    _audit(session, user, "calibration.exported", "calibration_case", None, cases=len(payloads))
    session.commit()
    return Response(content=content, media_type="application/x-yaml",
                    headers={"Content-Disposition": 'attachment; filename="promptfooconfig.yaml"'})


# ---------------------------------------------------------------------------
# Exports for a video review
# ---------------------------------------------------------------------------


def _job_markers(session: SessionDep, job: ReviewJob) -> list[dict[str, Any]]:
    rows = []
    for finding in session.scalars(select(Finding).where(Finding.job_id == job.id)).all():
        evidence = session.scalars(select(EvidenceRecord).where(EvidenceRecord.finding_id == finding.id)).all()
        if not evidence:
            continue
        rows.append({"name": f"[{finding.severity.replace('_', ' ')}] {finding.title}", "start": min(e.start_seconds for e in evidence),
                     "end": max(e.end_seconds for e in evidence), "severity": finding.severity, "comment": finding.suggested_fix, "title": finding.title,
                     "fix": finding.suggested_fix})
    for task in session.scalars(select(RevisionTask).where(RevisionTask.job_id == job.id, RevisionTask.source_type != "finding",
                                                           RevisionTask.start_seconds.is_not(None))).all():
        rows.append({"name": f"[task] {task.title}", "start": task.start_seconds, "end": task.end_seconds, "severity": task.severity,
                     "comment": task.required_correction, "title": task.title, "fix": task.required_correction})
    return sorted(rows, key=lambda row: row["start"])


@router.get("/jobs/{job_id}/markers")
def job_markers(job_id: UUID, user: WorkspaceDep, session: SessionDep,
                format: str = Query(default="resolve_edl", pattern="^(resolve_edl|premiere_xml|csv)$")) -> Response:
    job = _job(session, user.workspace_id, job_id)
    project = session.get(Project, job.project_id)
    asset = session.get(Asset, job.main_asset_id)
    metadata = (asset.metadata_json or {}) if asset else {}
    fps_value = metadata.get("frame_rate") or metadata.get("fps") or 25
    try:
        fps = max(1, int(round(float(fps_value))))
    except (TypeError, ValueError):
        fps = 25
    duration = float(metadata.get("duration_seconds") or 0)
    markers = _job_markers(session, job)
    title = project.name if project else "Review"
    if format == "resolve_edl":
        content, media, name = resolve_edl(markers, title=title, fps=fps), "text/plain", "markers-resolve.edl"
    elif format == "premiere_xml":
        content, media, name = premiere_xml(markers, title=title, fps=fps, duration=duration), "application/xml", "markers-premiere.xml"
    else:
        content, media, name = markers_csv(markers, fps), "text/csv", "markers.csv"
    _audit(session, user, "review.markers_exported", "review_job", job.id, format=format, markers=len(markers))
    session.commit()
    return Response(content=content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/jobs/{job_id}/report.pdf")
def job_report(job_id: UUID, user: WorkspaceDep, session: SessionDep) -> Response:
    job = _job(session, user.workspace_id, job_id)
    project = session.get(Project, job.project_id)
    asset = session.get(Asset, job.main_asset_id)
    settings = benchmark_settings.load(session, user.workspace_id)
    kit = stages.project_brand_kit(session, user.workspace_id, job.project_id)
    markers = _job_markers(session, job)
    open_must = sum(1 for m in markers if m["severity"] == "must_fix")
    benchmark = {**evaluate_creative_check(job.check_results_json, settings, brand_kit_id=kit.id if kit else None, open_must_fix=open_must)}
    tasks = session.scalars(select(RevisionTask).where(RevisionTask.job_id == job.id)).all()
    cards = [{**revisions.task_view(task), "required_correction": task.required_correction} for task in tasks]
    data = review_pdf(title=f"{project.name} v{asset.version if asset else ''}", subtitle=f"Video review  |  {project.video_type.replace('_', ' ')}  |  {job.status}",
                      benchmark=benchmark, cards=cards, findings=markers,
                      notes=["The benchmark engine, not the AI, computes the score. A creative director approves every version."])
    _audit(session, user, "review.report_exported", "review_job", job.id)
    session.commit()
    return Response(content=data, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="review-report.pdf"'})


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------


def _read_content_credentials(asset: Asset) -> dict[str, Any] | None:
    """Read C2PA content credentials when the optional c2pa-python package is installed."""
    try:
        import c2pa  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        from app.services.storage import get_storage_backend

        path = get_storage_backend(get_settings()).local_path(asset.storage_key)
        with c2pa.Reader(str(path)) as reader:  # c2pa-python 0.6+ API
            import json

            return json.loads(reader.json())
    except Exception:  # no manifest, unsupported format or library error
        return {"present": False}


def _generation_view(record: GenerationRecord | None, asset: Asset) -> dict[str, Any]:
    if record is None:
        return {"asset_id": asset.id, "recorded": False}
    return {"asset_id": asset.id, "recorded": True, "tool": record.tool, "model_version": record.model_version, "prompt": record.prompt,
            "negative_prompt": record.negative_prompt, "reference_ids": record.reference_ids_json or [], "parent_asset_id": record.parent_asset_id,
            "settings": record.settings_json or {}, "content_credentials": record.content_credentials_json, "created_at": record.created_at}


def _asset(session: SessionDep, workspace_id: str, asset_id: UUID) -> Asset:
    asset = session.scalar(select(Asset).where(Asset.id == str(asset_id), Asset.workspace_id == workspace_id))
    if asset is None:
        raise HTTPException(status_code=404, detail={"code": "ASSET_NOT_FOUND"})
    return asset


@router.get("/assets/{asset_id}/generation")
def get_generation(asset_id: UUID, user: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    asset = _asset(session, user.workspace_id, asset_id)
    record = session.scalar(select(GenerationRecord).where(GenerationRecord.asset_id == asset.id))
    return _generation_view(record, asset)


@router.put("/assets/{asset_id}/generation")
def put_generation(asset_id: UUID, payload: GenerationRecordWrite, user: CreativeSubmitDep, session: SessionDep) -> dict[str, Any]:
    asset = _asset(session, user.workspace_id, asset_id)
    if payload.parent_asset_id:
        _asset(session, user.workspace_id, UUID(payload.parent_asset_id))
    record = session.scalar(select(GenerationRecord).where(GenerationRecord.asset_id == asset.id))
    if record is None:
        record = GenerationRecord(workspace_id=user.workspace_id, asset_id=asset.id, tool=payload.tool, created_by_user_id=user.user_id)
        session.add(record)
    record.tool = payload.tool
    record.model_version = payload.model_version
    record.prompt = payload.prompt
    record.negative_prompt = payload.negative_prompt
    record.reference_ids_json = payload.reference_ids
    record.parent_asset_id = payload.parent_asset_id
    record.settings_json = payload.settings
    record.content_credentials_json = _read_content_credentials(asset)
    _audit(session, user, "asset.generation_recorded", "asset", asset.id, tool=payload.tool)
    session.commit()
    return _generation_view(record, asset)
