"""Routes for benchmarks, stage reviews (ideas to audio), locked references and prompt tools."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, UploadFile
from sqlalchemy import select

from app.api.deps import (
    BenchmarkManageDep,
    CreativeDirectorDep,
    CreativeSubmitDep,
    SessionDep,
    WorkspaceDep,
)
from app.db.models import ApprovedReference, Asset, Finding, Project, ReviewJob, StageReview, User
from app.schemas.reviews import AssetCategory
from app.schemas.studio import (
    BenchmarkSettingsWrite,
    BriefCheck,
    CorrectionPromptRequest,
    ManualRatingsWrite,
    PromptCheck,
    ReferenceUnlock,
    StageDecision,
    StageReviewCreate,
)
from app.services.audit import record_audit_event
from app.services.benchmark import GENERAL_ANCHORS_10, STATUS_BANDS, evaluate_creative_check
from app.services.projects import get_project
from app.services.studio import consistency, settings as benchmark_settings, stages
from app.services.studio.ai_review import load_stage_rubric
from app.services.studio.corrections import METHODS, MODELS, analyse_prompt, build_correction_prompt
from app.services.studio.exports import review_pdf
from app.services.studio.sheet_checks import view_options
from app.services.studio.text_checks import analyse_brief

router = APIRouter(tags=["creative-review"])


def _audit(session: SessionDep, user: Any, action: str, entity_type: str, entity_id: str | None, **details: Any) -> None:
    record_audit_event(session, workspace_id=user.workspace_id, action=action, entity_type=entity_type,
                       entity_id=entity_id, actor_user_id=user.user_id, details=details or None)


def _stage_error(error: stages.StageError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail={"code": error.code, "message": error.message})


def _names(session: SessionDep, workspace_id: str) -> dict[str, str]:
    return {u.id: u.display_name for u in session.scalars(select(User).where(User.workspace_id == workspace_id)).all()}


def _review(session: SessionDep, workspace_id: str, review_id: UUID) -> StageReview:
    review = session.scalar(select(StageReview).where(StageReview.id == str(review_id), StageReview.workspace_id == workspace_id))
    if review is None:
        raise HTTPException(status_code=404, detail={"code": "STAGE_REVIEW_NOT_FOUND"})
    return review


def _job(session: SessionDep, workspace_id: str, job_id: UUID) -> ReviewJob:
    job = session.scalar(select(ReviewJob).where(ReviewJob.id == str(job_id), ReviewJob.workspace_id == workspace_id))
    if job is None:
        raise HTTPException(status_code=404, detail={"code": "JOB_NOT_FOUND"})
    return job


# ---------------------------------------------------------------------------
# Benchmark
# ---------------------------------------------------------------------------


@router.get("/benchmark/settings")
def get_benchmark_settings(user: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    return {
        **benchmark_settings.view(session, user.workspace_id),
        "status_bands": [{"from": threshold, "status": status, "action": action} for threshold, status, action in STATUS_BANDS],
        "levels": [
            {"range": "9.5-10", "status": "Exceptional", "action": "Eligible for the internal benchmark library"},
            {"range": "9.0-9.4", "status": "Excellent", "action": "Eligible for approval"},
            {"range": "benchmark-8.9", "status": "Passed", "action": "Eligible for approval"},
            {"range": "1 point below the benchmark", "status": "Below benchmark", "action": "Targeted revisions required"},
            {"range": "6.0 up to that", "status": "Major revision", "action": "Significant corrections required"},
            {"range": "below 6.0", "status": "Rejected", "action": "Rework or regeneration required"},
        ],
        "general_anchors": GENERAL_ANCHORS_10,
        "categories": [{"id": key, "label": spec["label"]} for key, spec in stages.STAGES.items()],
    }


@router.put("/benchmark/settings")
def put_benchmark_settings(payload: BenchmarkSettingsWrite, user: BenchmarkManageDep, session: SessionDep) -> dict[str, Any]:
    benchmark_settings.save(session, user.workspace_id, user.user_id, payload.model_dump())
    _audit(session, user, "benchmark.settings_updated", "benchmark_settings", user.workspace_id,
           default=payload.default_benchmark, mode=payload.mode, overrides=len(payload.category_overrides) + len(payload.brand_overrides))
    session.commit()
    return get_benchmark_settings(user, session)


@router.get("/jobs/{job_id}/benchmark")
def job_benchmark(job_id: UUID, user: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    job = _job(session, user.workspace_id, job_id)
    settings = benchmark_settings.load(session, user.workspace_id)
    kit = stages.project_brand_kit(session, user.workspace_id, job.project_id)
    open_must_fix = sum(1 for f in session.scalars(select(Finding).where(Finding.job_id == job.id, Finding.severity == "must_fix")).all())
    result = evaluate_creative_check(job.check_results_json, settings, brand_kit_id=kit.id if kit else None, open_must_fix=open_must_fix)
    result["note"] = ("This review was scored on the original 0-4 scale; ratings are converted to 0-10, so only "
                      "'excellent' (4) clears 8.5. Re-run the review to use the 0-10 benchmark rubric.") if result.get("legacy_scale") else None
    return result


# ---------------------------------------------------------------------------
# Stage definitions, rubrics and pipeline
# ---------------------------------------------------------------------------


@router.get("/stages")
def list_stages(user: WorkspaceDep) -> dict[str, Any]:
    rows = []
    for key, spec in stages.STAGES.items():
        rubric = load_stage_rubric(key)
        rows.append({
            "id": key, "label": spec["label"], "accepts_text": spec["text"], "categories": [c.value for c in spec["categories"]],
            "reference_kind": spec["reference_kind"], "views": view_options(key),
            "rubric": {"id": rubric.rubric_id, "version": rubric.version, "criteria": [
                {"id": c.id, "label": c.label, "question": c.question, "weight": c.weight, "mandatory": c.mandatory, "anchors": c.anchors}
                for c in rubric.criteria]},
        })
    return {"stages": rows, "models": [{"id": k, **v} for k, v in MODELS.items()],
            "methods": [{"id": k, **v} for k, v in METHODS.items()]}


@router.get("/projects/{project_id}/pipeline")
def project_pipeline(project_id: UUID, user: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    project = get_project(session, user.workspace_id, project_id)
    references = session.scalars(select(ApprovedReference).where(ApprovedReference.workspace_id == user.workspace_id,
                                                                 ApprovedReference.project_id == project.id)).all()
    return {"project_id": project.id, "stages": stages.pipeline(session, user.workspace_id, project),
            "brief": analyse_brief(project.creative_brief),
            "references": [_reference_view(ref) for ref in references]}


# ---------------------------------------------------------------------------
# Stage reviews
# ---------------------------------------------------------------------------


def _review_summary(review: StageReview, names: dict[str, str]) -> dict[str, Any]:
    benchmark = review.benchmark_json or {}
    return {
        "id": review.id, "project_id": review.project_id, "stage": review.stage, "stage_label": stages.STAGES[review.stage]["label"],
        "title": review.title, "version": review.version, "status": review.status, "ai_status": review.ai_status,
        "overall_score": benchmark.get("overall_score"), "benchmark": benchmark.get("benchmark"),
        "status_label": benchmark.get("status_label"), "meets_benchmark": benchmark.get("meets_benchmark"),
        "below_count": benchmark.get("below_count"), "not_verified_count": benchmark.get("not_verified_count"),
        "asset_count": len(review.asset_ids_json or []), "created_by": names.get(review.created_by_user_id or ""),
        "created_at": review.created_at, "approved_at": review.approved_at,
    }


def _review_view(session: SessionDep, review: StageReview, user: Any) -> dict[str, Any]:
    project = session.get(Project, review.project_id)
    names = _names(session, user.workspace_id)
    references = stages.locked_references(session, review.workspace_id, review.project_id)
    history = session.scalars(select(StageReview).where(StageReview.workspace_id == review.workspace_id, StageReview.project_id == review.project_id,
                                                        StageReview.stage == review.stage, StageReview.title == review.title)
                              .order_by(StageReview.version)).all()
    assets = [session.get(Asset, asset_id) for asset_id in review.asset_ids_json or []]
    settings = benchmark_settings.load(session, user.workspace_id)
    approvable, blockers = stages.can_approve(review, settings)
    details = {k: v for k, v in (review.details_json or {}).items() if k not in {"embeddings", "extracted_text"}}
    return {
        **_review_summary(review, names),
        "project_name": project.name if project else None,
        "text": review.text_content, "extracted_text": (review.details_json or {}).get("extracted_text"),
        "details": details,
        "assets": [{"id": a.id, "filename": a.original_filename, "media_type": a.media_type, "category": a.category}
                   for a in assets if a is not None],
        "checks": review.checks_json or [], "rubric": review.rubric_json or {}, "benchmark_result": review.benchmark_json or {},
        "ai_message": review.ai_message, "cost_usd": round((review.cost_micros or 0) / 1_000_000, 4),
        "cards": stages.correction_cards(review, project, references) if project else [],
        "history": [_review_summary(item, names) for item in history],
        "can_approve": approvable, "approval_blockers": blockers, "benchmark_mode": settings.mode,
        "decision_note": review.decision_note, "approved_by": names.get(review.approved_by_user_id or ""),
        "references": [{"id": r["id"], "kind": r["kind"], "name": r["name"]} for r in references],
    }


@router.get("/projects/{project_id}/stage-reviews")
def list_stage_reviews(project_id: UUID, user: WorkspaceDep, session: SessionDep, stage: str | None = Query(default=None)) -> dict[str, Any]:
    project = get_project(session, user.workspace_id, project_id)
    query = select(StageReview).where(StageReview.workspace_id == user.workspace_id, StageReview.project_id == project.id)
    if stage:
        query = query.where(StageReview.stage == stage)
    names = _names(session, user.workspace_id)
    rows = session.scalars(query.order_by(StageReview.created_at.desc())).all()
    latest: dict[tuple[str, str], StageReview] = {}
    for row in rows:
        latest.setdefault((row.stage, row.title), row)
    return {"items": [_review_summary(r, names) for r in latest.values()], "total_versions": len(rows)}


@router.get("/stage-reviews")
def all_stage_reviews(user: WorkspaceDep, session: SessionDep, stage: str | None = Query(default=None),
                      limit: int = Query(default=100, ge=1, le=300)) -> dict[str, Any]:
    query = select(StageReview, Project.name).join(Project, Project.id == StageReview.project_id).where(StageReview.workspace_id == user.workspace_id)
    if stage:
        query = query.where(StageReview.stage == stage)
    names = _names(session, user.workspace_id)
    rows = session.execute(query.order_by(StageReview.created_at.desc()).limit(limit * 3)).all()
    latest: dict[tuple[str, str, str], dict[str, Any]] = {}
    for review, project_name in rows:
        key = (review.project_id, review.stage, review.title)
        if key not in latest:
            latest[key] = {**_review_summary(review, names), "project_name": project_name}
    return {"items": list(latest.values())[:limit]}


@router.post("/projects/{project_id}/stage-reviews", status_code=201)
def create_stage_review(project_id: UUID, payload: StageReviewCreate, user: CreativeSubmitDep, session: SessionDep) -> dict[str, Any]:
    project = get_project(session, user.workspace_id, project_id)
    settings = benchmark_settings.load(session, user.workspace_id)
    try:
        review = stages.submit_review(session, workspace_id=user.workspace_id, user_id=user.user_id, project=project, stage=payload.stage,
                                      title=payload.title, asset_ids=payload.asset_ids, text=payload.text, details=payload.details,
                                      run_ai=payload.run_ai, settings=settings)
    except stages.StageError as error:
        session.rollback()
        raise _stage_error(error) from error
    _audit(session, user, "stage_review.submitted", "stage_review", review.id, stage=review.stage, version=review.version,
           ai=review.ai_status, cost_micros=review.cost_micros)
    session.commit()
    return _review_view(session, review, user)


@router.get("/stage-reviews/{review_id}")
def get_stage_review(review_id: UUID, user: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    return _review_view(session, _review(session, user.workspace_id, review_id), user)


@router.post("/stage-reviews/{review_id}/ai")
def rerun_stage_ai(review_id: UUID, user: CreativeSubmitDep, session: SessionDep) -> dict[str, Any]:
    review = _review(session, user.workspace_id, review_id)
    if review.status in {"approved", "superseded"}:
        raise HTTPException(status_code=409, detail={"code": "STAGE_REVIEW_CLOSED", "message": "Submit a new version to review again."})
    project = session.get(Project, review.project_id)
    stages.run_ai_review(session, review, project)
    stages.refresh_status(session, review, benchmark_settings.load(session, user.workspace_id))
    _audit(session, user, "stage_review.ai_run", "stage_review", review.id, ai=review.ai_status, cost_micros=review.cost_micros)
    session.commit()
    if review.ai_status not in {"complete", "incomplete"}:
        raise HTTPException(status_code=409, detail={"code": review.ai_status.upper(), "message": review.ai_message or "The AI review did not run."})
    return _review_view(session, review, user)


@router.put("/stage-reviews/{review_id}/ratings")
def put_stage_ratings(review_id: UUID, payload: ManualRatingsWrite, user: CreativeDirectorDep, session: SessionDep) -> dict[str, Any]:
    review = _review(session, user.workspace_id, review_id)
    if review.status in {"approved", "superseded"}:
        raise HTTPException(status_code=409, detail={"code": "STAGE_REVIEW_CLOSED", "message": "This version can no longer be scored."})
    try:
        stages.apply_manual_ratings(review, [item.model_dump() for item in payload.ratings], user.user_id)
    except stages.StageError as error:
        raise _stage_error(error) from error
    stages.refresh_status(session, review, benchmark_settings.load(session, user.workspace_id))
    _audit(session, user, "stage_review.scored", "stage_review", review.id, parameters=len(payload.ratings))
    session.commit()
    return _review_view(session, review, user)


async def _store_approved_script(session: SessionDep, review: StageReview, user: Any) -> Asset | None:
    from app.services.uploads import store_upload

    text = (review.details_json or {}).get("extracted_text") or review.text_content
    if not text:
        return None
    upload = UploadFile(file=BytesIO(text.encode("utf-8")), filename=f"{review.title[:80]} v{review.version} (approved).txt")
    storage_key, size, filename, media_type = await store_upload(upload, AssetCategory.APPROVED_SCRIPT, user.workspace_id, review.project_id)
    from app.db.models import ProjectReference

    asset = Asset(workspace_id=user.workspace_id, project_id=review.project_id, uploaded_by_user_id=user.user_id,
                  idempotency_key=f"approved-script-{review.id}", category=AssetCategory.APPROVED_SCRIPT.value,
                  original_filename=filename, storage_key=storage_key, media_type=media_type, size_bytes=size, version=1)
    session.add(asset)
    session.flush()
    session.add(ProjectReference(workspace_id=user.workspace_id, project_id=review.project_id, asset_id=asset.id,
                                 reference_type=AssetCategory.APPROVED_SCRIPT.value, approved=True))
    return asset


@router.post("/stage-reviews/{review_id}/approve")
async def approve_stage_review(review_id: UUID, payload: StageDecision, user: CreativeDirectorDep, session: SessionDep) -> dict[str, Any]:
    review = _review(session, user.workspace_id, review_id)
    settings = benchmark_settings.load(session, user.workspace_id)
    approvable, blockers = stages.can_approve(review, settings)
    if not approvable:
        raise HTTPException(status_code=409, detail={"code": "BENCHMARK_NOT_MET", "message": " ".join(blockers)[:1000], "blockers": blockers})
    review.status = "approved"
    review.approved_by_user_id = user.user_id
    review.approved_at = stages.utc_now()
    review.decision_note = payload.note
    reference = None
    if payload.lock_reference and review.stage in {"character_sheet", "location_sheet", "prop_sheet", "image", "script", "idea", "audio"}:
        try:
            reference = stages.lock_reference(session, review, user.user_id, payload.reference_name, payload.reference_description)
        except stages.StageError as error:
            session.rollback()
            raise _stage_error(error) from error
    script_asset = await _store_approved_script(session, review, user) if review.stage == "script" else None
    _audit(session, user, "stage_review.approved", "stage_review", review.id, stage=review.stage, version=review.version,
           reference_id=reference.id if reference else None, advisory_blockers=len(blockers))
    session.commit()
    view = _review_view(session, review, user)
    view["approved_script_asset_id"] = script_asset.id if script_asset else None
    return view


@router.post("/stage-reviews/{review_id}/reject")
def reject_stage_review(review_id: UUID, payload: StageDecision, user: CreativeDirectorDep, session: SessionDep) -> dict[str, Any]:
    review = _review(session, user.workspace_id, review_id)
    if review.status == "approved":
        raise HTTPException(status_code=409, detail={"code": "STAGE_REVIEW_APPROVED", "message": "Approved versions cannot be rejected; submit a new version."})
    if not (payload.note or "").strip():
        raise HTTPException(status_code=422, detail={"code": "NOTE_REQUIRED", "message": "Say why it is rejected."})
    review.status = "rejected"
    review.decision_note = payload.note
    _audit(session, user, "stage_review.rejected", "stage_review", review.id, stage=review.stage, version=review.version)
    session.commit()
    return _review_view(session, review, user)


@router.get("/stage-reviews/{review_id}/compare")
def compare_stage_review(review_id: UUID, user: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    review = _review(session, user.workspace_id, review_id)
    previous = session.get(StageReview, review.parent_review_id) if review.parent_review_id else None
    if previous is None or previous.workspace_id != user.workspace_id:
        return {"has_previous": False}

    def params(item: StageReview) -> dict[str, dict[str, Any]]:
        return {p["criterion_id"]: p for p in (item.benchmark_json or {}).get("parameters", [])}

    def finding_titles(item: StageReview) -> set[str]:
        return {f["code"] + "|" + str(f.get("view") or f.get("asset_id") or "") for f in stages.all_findings(item.checks_json or [])}

    old, new = params(previous), params(review)
    rows = []
    for key, item in new.items():
        before = old.get(key, {}).get("score")
        rows.append({"criterion_id": key, "label": item["label"], "before": before, "after": item.get("score"),
                     "change": round(item["score"] - before, 2) if item.get("score") is not None and before is not None else None,
                     "status_before": old.get(key, {}).get("status"), "status_after": item["status"]})
    before_findings, after_findings = finding_titles(previous), finding_titles(review)
    return {
        "has_previous": True, "previous_id": previous.id, "previous_version": previous.version, "version": review.version,
        "overall_before": (previous.benchmark_json or {}).get("overall_score"), "overall_after": (review.benchmark_json or {}).get("overall_score"),
        "parameters": rows,
        "checks_fixed": len(before_findings - after_findings), "checks_new": len(after_findings - before_findings),
        "checks_remaining": len(before_findings & after_findings),
    }


@router.get("/stage-reviews/{review_id}/report.pdf")
def stage_review_pdf(review_id: UUID, user: WorkspaceDep, session: SessionDep) -> Response:
    review = _review(session, user.workspace_id, review_id)
    view = _review_view(session, review, user)
    findings = [{"start": f.get("start_seconds"), "severity": f.get("severity"), "title": f.get("title"), "fix": f.get("fix")}
                for f in stages.all_findings(review.checks_json or [])]
    data = review_pdf(title=f"{review.title} v{review.version}", subtitle=f"{view['stage_label']} review  |  {view['project_name']}",
                      benchmark={**(review.benchmark_json or {})}, cards=view["cards"], findings=findings,
                      notes=["Scores come from the rubric ratings; the benchmark engine, not the AI, decides pass or fail. "
                             "A person approves every asset."])
    _audit(session, user, "stage_review.report_exported", "stage_review", review.id)
    session.commit()
    name = "".join(ch for ch in f"{review.title}-v{review.version}" if ch.isalnum() or ch in " -_")[:80] or "review"
    return Response(content=data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'})


# ---------------------------------------------------------------------------
# References and consistency
# ---------------------------------------------------------------------------


def _reference_view(reference: ApprovedReference) -> dict[str, Any]:
    embedders = sorted({item.get("embedder") for item in (reference.embeddings_json or {}).values() if isinstance(item, dict)})
    return {"id": reference.id, "project_id": reference.project_id, "kind": reference.kind, "name": reference.name,
            "description": reference.description, "stage_review_id": reference.stage_review_id, "asset_ids": reference.asset_ids_json or [],
            "locked": reference.locked, "locked_at": reference.locked_at, "unlock_reason": reference.unlock_reason,
            "embedded_images": len(reference.embeddings_json or {}), "embedders": embedders}


@router.get("/projects/{project_id}/references")
def list_references(project_id: UUID, user: WorkspaceDep, session: SessionDep) -> list[dict[str, Any]]:
    project = get_project(session, user.workspace_id, project_id)
    rows = session.scalars(select(ApprovedReference).where(ApprovedReference.workspace_id == user.workspace_id,
                                                           ApprovedReference.project_id == project.id)
                           .order_by(ApprovedReference.kind, ApprovedReference.name)).all()
    return [_reference_view(row) for row in rows]


def _reference(session: SessionDep, workspace_id: str, reference_id: UUID) -> ApprovedReference:
    row = session.scalar(select(ApprovedReference).where(ApprovedReference.id == str(reference_id), ApprovedReference.workspace_id == workspace_id))
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "REFERENCE_NOT_FOUND"})
    return row


@router.post("/references/{reference_id}/unlock")
def unlock_reference(reference_id: UUID, payload: ReferenceUnlock, user: CreativeDirectorDep, session: SessionDep) -> dict[str, Any]:
    row = _reference(session, user.workspace_id, reference_id)
    row.locked = False
    row.unlock_reason = payload.reason.strip()
    _audit(session, user, "reference.unlocked", "approved_reference", row.id, kind=row.kind, reason=row.unlock_reason[:200])
    session.commit()
    return _reference_view(row)


@router.post("/references/{reference_id}/lock")
def relock_reference(reference_id: UUID, user: CreativeDirectorDep, session: SessionDep) -> dict[str, Any]:
    row = _reference(session, user.workspace_id, reference_id)
    row.locked = True
    row.locked_by_user_id = user.user_id
    row.locked_at = stages.utc_now()
    row.unlock_reason = None
    _audit(session, user, "reference.locked", "approved_reference", row.id, kind=row.kind)
    session.commit()
    return _reference_view(row)


@router.post("/jobs/{job_id}/consistency")
def job_consistency(job_id: UUID, user: CreativeSubmitDep, session: SessionDep) -> dict[str, Any]:
    from app.services.intelligence.paid import video_for_asset

    job = _job(session, user.workspace_id, job_id)
    references = stages.locked_references(session, user.workspace_id, job.project_id, ["character", "location", "product"])
    if not references:
        raise HTTPException(status_code=409, detail={"code": "NO_LOCKED_REFERENCES",
                                                     "message": "Approve and lock a character, location or product sheet in this project first."})
    asset = session.get(Asset, job.main_asset_id)
    try:
        path, duration = video_for_asset(asset)
    except Exception as error:
        raise HTTPException(status_code=409, detail={"code": "VIDEO_UNAVAILABLE", "message": str(error)}) from error
    rhythm = next((c for c in job.check_results_json or [] if isinstance(c, dict) and c.get("check_id") == "motion_cut_rhythm"), None)
    cuts = ((rhythm or {}).get("measured_values") or {}).get("cut_timestamps") or []
    try:
        result = consistency.check_video(path, duration, cuts, references)
    except Exception as error:
        raise HTTPException(status_code=502, detail={"code": "CONSISTENCY_FAILED", "message": f"The consistency check failed: {error}"}) from error
    _audit(session, user, "consistency.checked", "review_job", job.id, shots=len(result["shots"]), flags=len(result["findings"]))
    session.commit()
    return result


# ---------------------------------------------------------------------------
# Prompt and brief tools
# ---------------------------------------------------------------------------


@router.post("/prompt-check")
def prompt_check(payload: PromptCheck, user: WorkspaceDep) -> dict[str, Any]:
    return analyse_prompt(payload.prompt, model=payload.model, references_attached=payload.references_attached)


@router.post("/correction-prompt")
def correction_prompt(payload: CorrectionPromptRequest, user: WorkspaceDep) -> dict[str, Any]:
    return build_correction_prompt(payload.model, problem=payload.problem, correction=payload.correction,
                                   original_prompt=payload.original_prompt, keep_unchanged=payload.keep_unchanged,
                                   references=payload.references, duration_seconds=payload.duration_seconds,
                                   camera=payload.camera, aspect=payload.aspect, style=payload.style)


@router.post("/brief-check")
def brief_check(payload: BriefCheck, user: WorkspaceDep) -> dict[str, Any]:
    return analyse_brief(payload.text)


@router.get("/stage-reviews/{review_id}/asset/{asset_id}/content")
def stage_asset_content(review_id: UUID, asset_id: UUID, user: WorkspaceDep, session: SessionDep) -> Response:
    from app.core.config import get_settings
    from app.services.storage import get_storage_backend

    review = _review(session, user.workspace_id, review_id)
    if str(asset_id) not in (review.asset_ids_json or []):
        raise HTTPException(status_code=404, detail={"code": "ASSET_NOT_FOUND"})
    asset = session.get(Asset, str(asset_id))
    path: Path = get_storage_backend(get_settings()).local_path(asset.storage_key)
    data = path.read_bytes()
    return Response(content=data, media_type=asset.media_type, headers={"Cache-Control": "private, max-age=300"})

