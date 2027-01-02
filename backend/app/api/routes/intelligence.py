"""Creative intelligence: library, ad sets, script checks, brand kits, results
connectors, per-review insights, version families and the re-prompt pack."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import select

from app.api.deps import (
    FindingResolveDep,
    InsightsManageDep,
    OutcomeReadDep,
    OutcomeWriteDep,
    RegenerationManageDep,
    SessionDep,
    WorkspaceDep,
)
from app.core.config import get_settings
from app.db.models import (
    AdPlatformLink,
    Asset,
    BrandKit,
    ConsentRecord,
    CreativeProfile,
    CreativeSet,
    EvidenceRecord,
    Finding,
    FindingArtifactLabel,
    Project,
    ProjectBrandKit,
    ReviewerDecision,
    ReviewJob,
    VersionFamily,
)
from app.schemas.intelligence import (
    AdLinkCreate,
    ArtifactLabelWrite,
    BrandKitWrite,
    CompetitorAdCreate,
    CreativeSetWrite,
    LibraryQuestion,
    ProjectBrandKitWrite,
    ScriptCheckRequest,
    VersionFamilyWrite,
)
from app.schemas.reviews import AssetCategory
from app.services.audit import record_audit_event
from app.services.intelligence import connectors
from app.services.intelligence.artifacts import ARTIFACT_CATEGORIES, ai_label_visibility, artifact_check
from app.services.intelligence.brand import brand_compliance
from app.services.intelligence.constants import LIBRARY_PROJECT_NAME, LIBRARY_PROJECT_STAGE
from app.services.intelligence.diversity import set_diversity
from app.services.intelligence.library import (
    ai_tag_profile,
    ask_library,
    backfill_library,
    build_competitor_profile,
    outcome_records_by_asset,
    profile_view,
    search_library,
    tag_dimensions,
)
from app.services.intelligence.paid import InsightError, run_paid_ai_call
from app.services.intelligence.reprompts import RepromptError, pack_as_text, reprompt_pack, send_pack
from app.services.intelligence.results import retention_points
from app.services.intelligence.risk_curve import risk_curve
from app.services.intelligence.script_check import SCRIPT_AI_SCHEMA, build_script_ai_prompt, check_script
from app.services.intelligence.version_family import ROLES, family_summary, member_checks
from app.services.intelligence.winners import scored_pool, tag_patterns, winners_verdict
from app.services.intelligence.sync import SyncMediaUnavailable, sync_ad_link
from app.services.projects import get_project
from app.services.storage import get_storage_backend

router = APIRouter(tags=["creative intelligence"])


def _error(error: Exception) -> HTTPException:
    code = getattr(error, "code", "INSIGHT_ERROR")
    message = getattr(error, "message", str(error))
    status_code = getattr(error, "status_code", 409)
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _job(session: SessionDep, workspace_id: str, job_id: UUID) -> ReviewJob:
    job = session.scalar(select(ReviewJob).where(ReviewJob.id == str(job_id), ReviewJob.workspace_id == workspace_id))
    if job is None:
        raise HTTPException(status_code=404, detail={"code": "JOB_NOT_FOUND"})
    return job


def _profile(session: SessionDep, workspace_id: str, profile_id: UUID) -> CreativeProfile:
    profile = session.scalar(
        select(CreativeProfile).where(CreativeProfile.id == str(profile_id), CreativeProfile.workspace_id == workspace_id)
    )
    if profile is None:
        raise HTTPException(status_code=404, detail={"code": "LIBRARY_ITEM_NOT_FOUND"})
    return profile


def _asset(session: SessionDep, workspace_id: str, asset_id: UUID | str, project_id: str | None = None) -> Asset:
    query = select(Asset).where(
        Asset.id == str(asset_id),
        Asset.workspace_id == workspace_id,
        Asset.deleted_at.is_(None),
    )
    if project_id is not None:
        query = query.where(Asset.project_id == project_id)
    asset = session.scalar(query)
    if asset is None:
        raise HTTPException(status_code=404, detail={"code": "ASSET_NOT_FOUND", "message": "That video is not available."})
    return asset


def _video_path(asset: Asset):
    try:
        path = get_storage_backend(get_settings()).local_path(asset.storage_key)
    except Exception:  # noqa: BLE001
        return None
    return path if path.is_file() else None


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------



def _audit(session: SessionDep, workspace: Any, action: str, entity_type: str, entity_id: str | None, **details: Any) -> None:
    record_audit_event(
        session, workspace_id=workspace.workspace_id, action=action, entity_type=entity_type,
        entity_id=entity_id, actor_user_id=workspace.user_id, details=details or None,
    )

@router.get("/library")
def list_library(
    workspace: WorkspaceDep,
    session: SessionDep,
    text: str = Query(default="", max_length=200),
    tags: list[str] = Query(default=[]),
    source: str | None = Query(default=None, pattern="^(internal|competitor)$"),
    video_type: str | None = Query(default=None, max_length=40),
    with_results: bool | None = None,
    sort: str = Query(default="newest", pattern="^(newest|best_results)$"),
) -> dict[str, Any]:
    return search_library(
        session,
        workspace.workspace_id,
        text=text,
        tags=tags[:10],
        source=source,
        video_type=video_type,
        with_results=with_results,
        sort=sort,
    )


@router.get("/library/tag-dimensions")
def library_tag_dimensions(workspace: WorkspaceDep) -> dict[str, Any]:
    del workspace
    return {"dimensions": tag_dimensions(), "artifact_categories": ARTIFACT_CATEGORIES}


@router.post("/library/refresh")
def refresh_library(workspace: InsightsManageDep, session: SessionDep) -> dict[str, Any]:
    added = backfill_library(session, workspace.workspace_id)
    _audit(session, workspace, "library.refreshed", "creative_profile", None, added=added)
    session.commit()
    return {"added": added}


@router.post("/library/{profile_id}/ai-tags")
def tag_library_item(profile_id: UUID, workspace: InsightsManageDep, session: SessionDep) -> dict[str, Any]:
    profile = _profile(session, workspace.workspace_id, profile_id)
    try:
        profile, model, cost = ai_tag_profile(session, profile)
    except InsightError as error:
        session.commit()
        raise _error(error) from error
    record_audit_event(
        session, workspace_id=workspace.workspace_id, action="library.ai_tagged", entity_type="creative_profile",
        entity_id=profile.id, actor_user_id=workspace.user_id, details={"model": model, "cost_micros": cost},
    )
    session.commit()
    project = session.get(Project, profile.project_id)
    records = outcome_records_by_asset(session, workspace.workspace_id, [profile.asset_id]).get(profile.asset_id, [])
    return {**profile_view(profile, project, records), "cost_micros": cost}


@router.post("/library/competitor-ads/project")
def competitor_project(workspace: InsightsManageDep, session: SessionDep) -> dict[str, str]:
    """The hidden project that holds competitor uploads (created on first use)."""

    project = session.scalar(
        select(Project).where(
            Project.workspace_id == workspace.workspace_id,
            Project.production_stage == LIBRARY_PROJECT_STAGE,
        )
    )
    if project is None:
        project = Project(
            workspace_id=workspace.workspace_id,
            idempotency_key=f"library-reference-{workspace.workspace_id}"[:128],
            name=LIBRARY_PROJECT_NAME,
            video_type="meta_ad",
            objective="Competitor reference",
            audience="Not applicable",
            platform_placement="Various",
            territory="Various",
            language="Various",
            production_stage=LIBRARY_PROJECT_STAGE,
            retention_days=365,
        )
        session.add(project)
        session.flush()
        _audit(session, workspace, "library.competitor_project_created", "project", project.id)
        session.commit()
    return {"project_id": project.id}


@router.post("/library/competitor-ads", status_code=status.HTTP_201_CREATED)
def add_competitor_ad(payload: CompetitorAdCreate, workspace: InsightsManageDep, session: SessionDep) -> dict[str, Any]:
    asset = _asset(session, workspace.workspace_id, payload.asset_id)
    project = session.get(Project, asset.project_id)
    if project is None or project.production_stage != LIBRARY_PROJECT_STAGE:
        raise HTTPException(status_code=422, detail={"code": "NOT_A_LIBRARY_UPLOAD",
                                                     "message": "Upload competitor ads to the library project."})
    if asset.category != AssetCategory.MAIN_VIDEO.value or not asset.validated:
        raise HTTPException(status_code=422, detail={"code": "VIDEO_NOT_VALIDATED", "message": "Validate the video first."})
    if session.scalar(select(CreativeProfile.id).where(CreativeProfile.asset_id == asset.id)):
        raise HTTPException(status_code=409, detail={"code": "ALREADY_IN_LIBRARY"})
    profile = build_competitor_profile(
        session,
        workspace_id=workspace.workspace_id,
        project=project,
        asset=asset,
        brand=payload.brand,
        source_url=payload.source_url,
        video_type=payload.video_type.value,
        platform=payload.platform,
    )
    record_audit_event(
        session, workspace_id=workspace.workspace_id, action="library.competitor_added", entity_type="creative_profile",
        entity_id=profile.id, actor_user_id=workspace.user_id, details={"brand": payload.brand},
    )
    session.commit()
    return profile_view(profile, project)


@router.delete("/library/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_competitor_ad(profile_id: UUID, workspace: InsightsManageDep, session: SessionDep) -> Response:
    profile = _profile(session, workspace.workspace_id, profile_id)
    if profile.source != "competitor":
        raise HTTPException(status_code=409, detail={"code": "ONLY_COMPETITOR_ADS",
                                                     "message": "Only competitor ads can be removed here."})
    asset = session.get(Asset, profile.asset_id)
    _audit(session, workspace, "library.competitor_removed", "creative_profile", profile.id, brand=profile.brand)
    session.delete(profile)
    session.flush()
    if asset is not None:
        from app.services.uploads import delete_storage_file

        storage_key = asset.storage_key
        session.delete(asset)
        session.commit()
        delete_storage_file(storage_key)
    else:
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/library/ask")
def ask(payload: LibraryQuestion, workspace: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    if payload.use_ai:
        from app.core.permissions import Permission, has_permission

        if not has_permission(workspace.role, Permission.INSIGHTS_MANAGE):
            raise HTTPException(status_code=403, detail={"code": "ROLE_PERMISSION_REQUIRED"})
    try:
        answer = ask_library(session, workspace.workspace_id, payload.question, use_ai=payload.use_ai)
    except InsightError as error:
        raise _error(error) from error
    if payload.use_ai:
        record_audit_event(
            session, workspace_id=workspace.workspace_id, action="library.question", entity_type="library",
            entity_id=None, actor_user_id=workspace.user_id,
            details={"model": answer["model"], "cost_micros": answer["cost_micros"]},
        )
        session.commit()
    return answer


@router.get("/library/patterns")
def library_patterns(
    workspace: WorkspaceDep,
    session: SessionDep,
    brand: str | None = Query(default=None, max_length=160),
    video_type: str | None = Query(default=None, max_length=40),
) -> dict[str, Any]:
    profiles = session.scalars(select(CreativeProfile).where(CreativeProfile.workspace_id == workspace.workspace_id)).all()
    records = outcome_records_by_asset(session, workspace.workspace_id, [profile.asset_id for profile in profiles])
    pool = scored_pool(profiles, records)
    if brand:
        pool = [item for item in pool if (item[0].brand or "").casefold() == brand.casefold()]
    if video_type:
        pool = [item for item in pool if item[0].video_type == video_type]
    return {"scored_ads": len(pool), "minimum_needed": 8, "patterns": tag_patterns(pool)}


# ---------------------------------------------------------------------------
# Ad sets (diversity)
# ---------------------------------------------------------------------------


def _set_view(session: SessionDep, workspace_id: str, item: CreativeSet, with_diversity: bool) -> dict[str, Any]:
    profiles = session.scalars(
        select(CreativeProfile).where(
            CreativeProfile.workspace_id == workspace_id,
            CreativeProfile.id.in_(item.profile_ids_json or []),
        )
    ).all()
    by_id = {profile.id: profile for profile in profiles}
    ordered = [by_id[profile_id] for profile_id in item.profile_ids_json or [] if profile_id in by_id]
    projects = {project.id: project for project in session.scalars(select(Project).where(Project.id.in_([p.project_id for p in ordered]))).all()} if ordered else {}
    view: dict[str, Any] = {
        "id": item.id,
        "name": item.name,
        "platform": item.platform,
        "profile_ids": [profile.id for profile in ordered],
        "items": [profile_view(profile, projects.get(profile.project_id)) for profile in ordered],
        "created_at": item.created_at.isoformat() if item.created_at else None,
    }
    if with_diversity:
        view["diversity"] = set_diversity(ordered)
    return view


def _check_profiles(session: SessionDep, workspace_id: str, ids: list[UUID]) -> list[str]:
    wanted = list(dict.fromkeys(str(item) for item in ids))
    found = set(session.scalars(
        select(CreativeProfile.id).where(CreativeProfile.workspace_id == workspace_id, CreativeProfile.id.in_(wanted))
    ).all())
    missing = [item for item in wanted if item not in found]
    if missing:
        raise HTTPException(status_code=422, detail={"code": "LIBRARY_ITEM_NOT_FOUND",
                                                     "message": f"{len(missing)} selected ad(s) are not in the library."})
    return wanted


@router.get("/creative-sets")
def list_sets(workspace: WorkspaceDep, session: SessionDep) -> list[dict[str, Any]]:
    items = session.scalars(
        select(CreativeSet).where(CreativeSet.workspace_id == workspace.workspace_id).order_by(CreativeSet.created_at.desc())
    ).all()
    return [_set_view(session, workspace.workspace_id, item, False) for item in items]


@router.post("/creative-sets", status_code=status.HTTP_201_CREATED)
def create_set(payload: CreativeSetWrite, workspace: InsightsManageDep, session: SessionDep) -> dict[str, Any]:
    item = CreativeSet(
        workspace_id=workspace.workspace_id,
        name=payload.name.strip(),
        platform=payload.platform,
        profile_ids_json=_check_profiles(session, workspace.workspace_id, payload.profile_ids),
        created_by_user_id=workspace.user_id,
    )
    session.add(item)
    session.flush()
    _audit(session, workspace, "ad_set.created", "creative_set", item.id, ads=len(item.profile_ids_json or []))
    session.commit()
    return _set_view(session, workspace.workspace_id, item, True)


def _set(session: SessionDep, workspace_id: str, set_id: UUID) -> CreativeSet:
    item = session.scalar(select(CreativeSet).where(CreativeSet.id == str(set_id), CreativeSet.workspace_id == workspace_id))
    if item is None:
        raise HTTPException(status_code=404, detail={"code": "AD_SET_NOT_FOUND"})
    return item


@router.get("/creative-sets/{set_id}")
def read_set(set_id: UUID, workspace: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    return _set_view(session, workspace.workspace_id, _set(session, workspace.workspace_id, set_id), True)


@router.put("/creative-sets/{set_id}")
def update_set(set_id: UUID, payload: CreativeSetWrite, workspace: InsightsManageDep, session: SessionDep) -> dict[str, Any]:
    item = _set(session, workspace.workspace_id, set_id)
    item.name = payload.name.strip()
    item.platform = payload.platform
    item.profile_ids_json = _check_profiles(session, workspace.workspace_id, payload.profile_ids)
    _audit(session, workspace, "ad_set.updated", "creative_set", item.id, ads=len(item.profile_ids_json or []))
    session.commit()
    return _set_view(session, workspace.workspace_id, item, True)


@router.delete("/creative-sets/{set_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_set(set_id: UUID, workspace: InsightsManageDep, session: SessionDep) -> Response:
    item = _set(session, workspace.workspace_id, set_id)
    _audit(session, workspace, "ad_set.deleted", "creative_set", item.id)
    session.delete(item)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Script check
# ---------------------------------------------------------------------------


def _kit(session: SessionDep, workspace_id: str, kit_id: UUID | str) -> BrandKit:
    kit = session.scalar(select(BrandKit).where(BrandKit.id == str(kit_id), BrandKit.workspace_id == workspace_id))
    if kit is None:
        raise HTTPException(status_code=404, detail={"code": "BRAND_KIT_NOT_FOUND"})
    return kit


@router.post("/script-check")
def script_check(payload: ScriptCheckRequest, workspace: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    kit = _kit(session, workspace.workspace_id, payload.brand_kit_id) if payload.brand_kit_id else None
    brand_names = list(dict.fromkeys([*payload.brand_names, *((kit.brand_names_json or []) if kit else [])]))
    result = check_script(
        payload.text,
        video_type=payload.video_type.value,
        language=payload.language,
        brand_names=brand_names,
        product_terms=payload.product_terms,
        target_seconds=payload.target_seconds,
        required_disclaimers=(kit.required_disclaimers_json or []) if kit else [],
        banned_terms=(kit.banned_terms_json or []) if kit else [],
        allowed_claims=(kit.allowed_claims_json or []) if kit else [],
    )
    result["ai_notes"] = None
    if payload.use_ai:
        from app.core.permissions import Permission, has_permission

        if not has_permission(workspace.role, Permission.INSIGHTS_MANAGE):
            raise HTTPException(status_code=403, detail={"code": "ROLE_PERMISSION_REQUIRED"})
        prompt = build_script_ai_prompt(
            payload.text, video_type=payload.video_type.value, platform=payload.platform,
            objective=payload.objective, audience=payload.audience,
        )
        try:
            ai_payload, model, cost = run_paid_ai_call(
                session, job=None, check_id="script_check", prompt_version=1, prompt=prompt, schema=SCRIPT_AI_SCHEMA,
            )
        except InsightError as error:
            result["ai_notes"] = {"status": "not_run", "code": error.code, "message": error.message, "notes": []}
        else:
            notes = [
                {
                    "severity": note.get("severity") if note.get("severity") in {"must_fix", "should_fix", "consider"} else "consider",
                    "title": str(note.get("title") or "")[:160],
                    "detail": str(note.get("detail") or "")[:600],
                    "line": note.get("line") if isinstance(note.get("line"), int) else None,
                }
                for note in ai_payload.get("notes", []) if isinstance(note, dict) and note.get("title")
            ][:8]
            result["ai_notes"] = {"status": "complete", "model": model, "cost_micros": cost, "notes": notes}
            record_audit_event(
                session, workspace_id=workspace.workspace_id, action="script.ai_checked", entity_type="script",
                entity_id=None, actor_user_id=workspace.user_id, details={"model": model, "cost_micros": cost},
            )
            session.commit()
    return result


# ---------------------------------------------------------------------------
# Brand kits
# ---------------------------------------------------------------------------


def _kit_view(kit: BrandKit) -> dict[str, Any]:
    return {
        "id": kit.id,
        "name": kit.name,
        "brand_names": kit.brand_names_json or [],
        "colours": kit.colours_json or [],
        "required_disclaimers": kit.required_disclaimers_json or [],
        "banned_terms": kit.banned_terms_json or [],
        "allowed_claims": kit.allowed_claims_json or [],
        "tone_notes": kit.tone_notes,
        "approved_directions": kit.approved_directions_json or [],
        "rejected_directions": kit.rejected_directions_json or [],
        "preference_notes": kit.preference_notes,
        "updated_at": kit.updated_at.isoformat() if kit.updated_at else None,
    }


def _apply_kit(kit: BrandKit, payload: BrandKitWrite) -> None:
    kit.name = payload.name.strip()
    kit.brand_names_json = payload.brand_names
    kit.colours_json = payload.colours
    kit.required_disclaimers_json = payload.required_disclaimers
    kit.approved_directions_json = payload.approved_directions
    kit.rejected_directions_json = payload.rejected_directions
    kit.preference_notes = (payload.preference_notes or "").strip() or None
    kit.banned_terms_json = payload.banned_terms
    kit.allowed_claims_json = payload.allowed_claims
    kit.tone_notes = (payload.tone_notes or "").strip() or None


@router.get("/brand-kits")
def list_kits(workspace: WorkspaceDep, session: SessionDep) -> list[dict[str, Any]]:
    kits = session.scalars(select(BrandKit).where(BrandKit.workspace_id == workspace.workspace_id).order_by(BrandKit.name)).all()
    return [_kit_view(kit) for kit in kits]


@router.post("/brand-kits", status_code=status.HTTP_201_CREATED)
def create_kit(payload: BrandKitWrite, workspace: InsightsManageDep, session: SessionDep) -> dict[str, Any]:
    kit = BrandKit(workspace_id=workspace.workspace_id)
    _apply_kit(kit, payload)
    session.add(kit)
    session.flush()
    record_audit_event(session, workspace_id=workspace.workspace_id, action="brand_kit.created", entity_type="brand_kit",
                       entity_id=kit.id, actor_user_id=workspace.user_id, details={"name": kit.name})
    session.commit()
    return _kit_view(kit)


@router.put("/brand-kits/{kit_id}")
def update_kit(kit_id: UUID, payload: BrandKitWrite, workspace: InsightsManageDep, session: SessionDep) -> dict[str, Any]:
    kit = _kit(session, workspace.workspace_id, kit_id)
    _apply_kit(kit, payload)
    record_audit_event(session, workspace_id=workspace.workspace_id, action="brand_kit.updated", entity_type="brand_kit",
                       entity_id=kit.id, actor_user_id=workspace.user_id, details={"name": kit.name})
    session.commit()
    return _kit_view(kit)


@router.delete("/brand-kits/{kit_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_kit(kit_id: UUID, workspace: InsightsManageDep, session: SessionDep) -> Response:
    kit = _kit(session, workspace.workspace_id, kit_id)
    for link in session.scalars(select(ProjectBrandKit).where(ProjectBrandKit.brand_kit_id == kit.id)).all():
        session.delete(link)
    session.flush()
    session.delete(kit)
    record_audit_event(session, workspace_id=workspace.workspace_id, action="brand_kit.deleted", entity_type="brand_kit",
                       entity_id=str(kit_id), actor_user_id=workspace.user_id)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/projects/{project_id}/brand-kit")
def read_project_kit(project_id: UUID, workspace: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    project = get_project(session, workspace.workspace_id, project_id)
    link = session.get(ProjectBrandKit, project.id)
    kit = session.get(BrandKit, link.brand_kit_id) if link else None
    return {"project_id": project.id, "brand_kit": _kit_view(kit) if kit else None}


@router.put("/projects/{project_id}/brand-kit")
def set_project_kit(project_id: UUID, payload: ProjectBrandKitWrite, workspace: InsightsManageDep, session: SessionDep) -> dict[str, Any]:
    project = get_project(session, workspace.workspace_id, project_id)
    link = session.get(ProjectBrandKit, project.id)
    if payload.brand_kit_id is None:
        if link is not None:
            session.delete(link)
        _audit(session, workspace, "project.brand_kit_cleared", "project", project.id)
        session.commit()
        return {"project_id": project.id, "brand_kit": None}
    kit = _kit(session, workspace.workspace_id, payload.brand_kit_id)
    if link is None:
        session.add(ProjectBrandKit(project_id=project.id, brand_kit_id=kit.id, workspace_id=workspace.workspace_id))
    else:
        link.brand_kit_id = kit.id
    profile_rows = session.scalars(select(CreativeProfile).where(CreativeProfile.project_id == project.id)).all()
    for profile in profile_rows:
        if kit.brand_names_json:
            profile.brand = kit.brand_names_json[0]
    _audit(session, workspace, "project.brand_kit_set", "project", project.id, brand_kit_id=kit.id)
    session.commit()
    return {"project_id": project.id, "brand_kit": _kit_view(kit)}


# ---------------------------------------------------------------------------
# Results connectors
# ---------------------------------------------------------------------------


def _link_view(link: AdPlatformLink) -> dict[str, Any]:
    return {
        "id": link.id,
        "project_id": link.project_id,
        "asset_id": link.asset_id,
        "platform": link.platform,
        "external_id": link.external_id,
        "account_id": link.account_id,
        "client_id": link.client_id,
        "consent": link.consent,
        "last_synced_at": link.last_synced_at.isoformat() if link.last_synced_at else None,
        "last_sync_status": link.last_sync_status,
        "last_sync_message": link.last_sync_message,
    }


@router.get("/connections/status")
def connection_status(workspace: OutcomeReadDep) -> dict[str, Any]:
    del workspace
    return connectors.connector_status()


@router.get("/connections/links")
def list_all_links(workspace: OutcomeReadDep, session: SessionDep) -> list[dict[str, Any]]:
    links = session.scalars(
        select(AdPlatformLink).where(AdPlatformLink.workspace_id == workspace.workspace_id).order_by(AdPlatformLink.created_at.desc())
    ).all()
    projects = {project.id: project.name for project in session.scalars(select(Project).where(Project.id.in_([link.project_id for link in links]))).all()} if links else {}
    return [{**_link_view(link), "project_name": projects.get(link.project_id)} for link in links]


@router.post("/projects/{project_id}/ad-links", status_code=status.HTTP_201_CREATED)
def create_link(project_id: UUID, payload: AdLinkCreate, workspace: OutcomeWriteDep, session: SessionDep) -> dict[str, Any]:
    project = get_project(session, workspace.workspace_id, project_id)
    if not payload.consent:
        raise HTTPException(status_code=422, detail={"code": "OUTCOME_CONSENT_REQUIRED",
                                                     "message": "Confirm the client agreed to share these results."})
    asset = _asset(session, workspace.workspace_id, payload.asset_id, project.id)
    if asset.category != AssetCategory.MAIN_VIDEO.value:
        raise HTTPException(status_code=422, detail={"code": "NOT_A_VIDEO_ASSET"})
    existing = session.scalar(select(AdPlatformLink).where(
        AdPlatformLink.workspace_id == workspace.workspace_id,
        AdPlatformLink.platform == payload.platform,
        AdPlatformLink.external_id == payload.external_id,
    ))
    if existing is not None:
        raise HTTPException(status_code=409, detail={"code": "AD_ALREADY_LINKED",
                                                     "message": "That ad or video ID is already linked."})
    link = AdPlatformLink(
        workspace_id=workspace.workspace_id, project_id=project.id, asset_id=asset.id, platform=payload.platform,
        external_id=payload.external_id, account_id=payload.account_id, client_id=payload.client_id, consent=True,
    )
    session.add(link)
    session.flush()
    record_audit_event(session, workspace_id=workspace.workspace_id, action="ad_link.created", entity_type="ad_link",
                       entity_id=link.id, actor_user_id=workspace.user_id,
                       details={"platform": link.platform, "external_id": link.external_id})
    session.commit()
    return _link_view(link)


def _link(session: SessionDep, workspace_id: str, link_id: UUID) -> AdPlatformLink:
    link = session.scalar(select(AdPlatformLink).where(AdPlatformLink.id == str(link_id), AdPlatformLink.workspace_id == workspace_id))
    if link is None:
        raise HTTPException(status_code=404, detail={"code": "AD_LINK_NOT_FOUND"})
    return link


@router.delete("/ad-links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_link(link_id: UUID, workspace: OutcomeWriteDep, session: SessionDep) -> Response:
    link = _link(session, workspace.workspace_id, link_id)
    _audit(session, workspace, "ad_link.deleted", "ad_platform_link", link.id, platform=link.platform)
    session.delete(link)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/ad-links/{link_id}/sync")
def sync_link(link_id: UUID, workspace: OutcomeWriteDep, session: SessionDep) -> dict[str, Any]:
    link = _link(session, workspace.workspace_id, link_id)
    try:
        saved = sync_ad_link(session, link, workspace.user_id)
    except connectors.ConnectorError as error:
        raise _error(error) from error
    except SyncMediaUnavailable as error:
        raise HTTPException(status_code=422, detail={"code": "OUTCOME_MEDIA_UNAVAILABLE", "message": str(error)}) from error
    return {**_link_view(link), "metrics_saved": saved}


# ---------------------------------------------------------------------------
# Insights for one review
# ---------------------------------------------------------------------------


def _findings_for_curve(session: SessionDep, job: ReviewJob) -> list[dict[str, Any]]:
    findings = session.scalars(select(Finding).where(Finding.workspace_id == job.workspace_id, Finding.job_id == job.id)).all()
    if not findings:
        return []
    ids = [finding.id for finding in findings]
    decisions = {item.finding_id: item.decision for item in session.scalars(select(ReviewerDecision).where(ReviewerDecision.finding_id.in_(ids))).all()}
    evidence: dict[str, list[EvidenceRecord]] = {}
    for item in session.scalars(select(EvidenceRecord).where(EvidenceRecord.finding_id.in_(ids))).all():
        evidence.setdefault(item.finding_id, []).append(item)
    rows = []
    for finding in findings:
        items = evidence.get(finding.id, [])
        if not items:
            continue
        rows.append({
            "severity": finding.severity,
            "title": finding.title,
            "decision": decisions.get(finding.id),
            "start_seconds": min(item.start_seconds for item in items),
            "end_seconds": max(item.end_seconds for item in items),
        })
    return rows


@router.get("/jobs/{job_id}/insights")
def job_insights(job_id: UUID, workspace: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    job = _job(session, workspace.workspace_id, job_id)
    project = session.get(Project, job.project_id)
    asset = session.get(Asset, job.main_asset_id)
    if project is None or asset is None:
        raise HTTPException(status_code=404, detail={"code": "JOB_NOT_FOUND"})
    profiles = session.scalars(select(CreativeProfile).where(CreativeProfile.workspace_id == workspace.workspace_id)).all()
    records = outcome_records_by_asset(session, workspace.workspace_id, [profile.asset_id for profile in profiles] + [asset.id])
    target = next((profile for profile in profiles if profile.asset_id == asset.id), None)
    findings = _findings_for_curve(session, job)
    open_must_fix = sum(1 for item in findings if item["severity"] == "must_fix" and item["decision"] not in {"rejected", "intentional", "accepted"})
    verdict = (
        winners_verdict(target, profiles, records, open_must_fix=open_must_fix)
        if target is not None
        else {"verdict": "not_in_library", "reasons": ["This video is not in the library yet. Refresh the library."]}
    )
    duration = (asset.metadata_json or {}).get("duration_seconds")
    duration = float(duration) if isinstance(duration, (int, float)) else None
    checklist = session.scalar(select(ConsentRecord).where(
        ConsentRecord.workspace_id == workspace.workspace_id,
        ConsentRecord.project_id == project.id,
        ConsentRecord.consent_type == "label_rights_checklist",
    ))
    ai_content = ((checklist.details_json or {}).get("ai_generated_content") if checklist else None) or "not_checked"
    link = session.get(ProjectBrandKit, project.id)
    return {
        "job_id": job.id,
        "library_item": profile_view(target, project, records.get(asset.id, [])) if target else None,
        "winners": verdict,
        "risk_curve": risk_curve(duration, job.check_results_json or [], findings, retention_points(records.get(asset.id, []), duration)),
        "ai_label": ai_label_visibility(job.check_results_json or [], territory=project.territory, ai_content_status=ai_content),
        "brand_kit_id": link.brand_kit_id if link else None,
    }


@router.get("/jobs/{job_id}/brand-compliance")
def job_brand_compliance(job_id: UUID, workspace: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    job = _job(session, workspace.workspace_id, job_id)
    link = session.get(ProjectBrandKit, job.project_id)
    if link is None:
        raise HTTPException(status_code=409, detail={"code": "NO_BRAND_KIT",
                                                     "message": "Choose a brand kit for this project first."})
    kit = _kit(session, workspace.workspace_id, link.brand_kit_id)
    asset = session.get(Asset, job.main_asset_id)
    duration = (asset.metadata_json or {}).get("duration_seconds") if asset else None
    return brand_compliance(
        kit, job.check_results_json or [],
        video_path=_video_path(asset) if asset else None,
        duration=float(duration) if isinstance(duration, (int, float)) else None,
    )


@router.get("/jobs/{job_id}/artifact-check")
def job_artifact_check(job_id: UUID, workspace: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    job = _job(session, workspace.workspace_id, job_id)
    asset = session.get(Asset, job.main_asset_id)
    return artifact_check(_video_path(asset) if asset else None, job.check_results_json or [])


@router.get("/jobs/{job_id}/reprompt-pack")
def job_reprompt_pack(
    job_id: UUID,
    workspace: WorkspaceDep,
    session: SessionDep,
    format: str = Query(default="json", pattern="^(json|text)$"),
) -> Any:
    pack = reprompt_pack(session, _job(session, workspace.workspace_id, job_id))
    if format == "text":
        return Response(
            content=pack_as_text(pack),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="reprompt-pack.txt"'},
        )
    return pack


@router.post("/jobs/{job_id}/reprompt-pack/send")
def send_reprompt_pack(job_id: UUID, workspace: RegenerationManageDep, session: SessionDep) -> dict[str, Any]:
    job = _job(session, workspace.workspace_id, job_id)
    pack = reprompt_pack(session, job)
    try:
        result = send_pack(pack)
    except RepromptError as error:
        raise _error(error) from error
    record_audit_event(session, workspace_id=workspace.workspace_id, action="reprompt_pack.sent", entity_type="review_job",
                       entity_id=job.id, actor_user_id=workspace.user_id, details={"shots": result["shots"]})
    session.commit()
    return result


# ---------------------------------------------------------------------------
# Artifact labels and dataset
# ---------------------------------------------------------------------------


@router.put("/findings/{finding_id}/artifact-label")
def label_finding(finding_id: UUID, payload: ArtifactLabelWrite, workspace: FindingResolveDep, session: SessionDep) -> dict[str, Any]:
    if payload.category not in ARTIFACT_CATEGORIES:
        raise HTTPException(status_code=422, detail={"code": "ARTIFACT_CATEGORY_INVALID"})
    finding = session.scalar(select(Finding).where(Finding.id == str(finding_id), Finding.workspace_id == workspace.workspace_id))
    if finding is None:
        raise HTTPException(status_code=404, detail={"code": "FINDING_NOT_FOUND"})
    label = session.scalar(select(FindingArtifactLabel).where(FindingArtifactLabel.finding_id == finding.id))
    if label is None:
        label = FindingArtifactLabel(workspace_id=workspace.workspace_id, finding_id=finding.id, category=payload.category)
        session.add(label)
    label.category = payload.category
    label.note = (payload.note or "").strip() or None
    label.labelled_by_user_id = workspace.user_id
    _audit(session, workspace, "finding.artifact_labelled", "finding", finding.id, category=label.category)
    session.commit()
    return {"finding_id": finding.id, "category": label.category, "label": ARTIFACT_CATEGORIES[label.category], "note": label.note}


@router.get("/jobs/{job_id}/artifact-labels")
def job_artifact_labels(job_id: UUID, workspace: WorkspaceDep, session: SessionDep) -> dict[str, Any]:
    job = _job(session, workspace.workspace_id, job_id)
    labels = session.scalars(
        select(FindingArtifactLabel).join(Finding, Finding.id == FindingArtifactLabel.finding_id)
        .where(Finding.job_id == job.id, FindingArtifactLabel.workspace_id == workspace.workspace_id)
    ).all()
    return {"labels": {label.finding_id: {"category": label.category, "note": label.note} for label in labels},
            "categories": ARTIFACT_CATEGORIES}


@router.get("/artifact-dataset/export.jsonl")
def export_artifact_dataset(workspace: InsightsManageDep, session: SessionDep) -> Response:
    labels = session.scalars(select(FindingArtifactLabel).where(FindingArtifactLabel.workspace_id == workspace.workspace_id)).all()
    lines = []
    for label in labels:
        finding = session.get(Finding, label.finding_id)
        if finding is None:
            continue
        job = session.get(ReviewJob, finding.job_id)
        project = session.get(Project, job.project_id) if job else None
        evidence = session.scalars(select(EvidenceRecord).where(EvidenceRecord.finding_id == finding.id)).all()
        lines.append(json.dumps({
            "finding_id": finding.id,
            "job_id": finding.job_id,
            "asset_id": job.main_asset_id if job else None,
            "video_type": project.video_type if project else None,
            "category": label.category,
            "note": label.note,
            "title": finding.title,
            "description": finding.description,
            "ai_generated_shot": finding.ai_generated_shot,
            "evidence": [{"start_seconds": item.start_seconds, "end_seconds": item.end_seconds} for item in evidence],
        }, ensure_ascii=False))
    record_audit_event(session, workspace_id=workspace.workspace_id, action="artifact_dataset.exported",
                       entity_type="artifact_dataset", entity_id=None, actor_user_id=workspace.user_id,
                       details={"examples": len(lines)})
    session.commit()
    return Response(
        content="\n".join(lines) + ("\n" if lines else ""),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="articog-artifact-dataset.jsonl"'},
    )


# ---------------------------------------------------------------------------
# Version families
# ---------------------------------------------------------------------------


def _family_view(session: SessionDep, workspace_id: str, family: VersionFamily) -> dict[str, Any]:
    project = session.get(Project, family.project_id)
    link = session.get(ProjectBrandKit, family.project_id)
    kit = session.get(BrandKit, link.brand_kit_id) if link else None
    from app.services.intelligence.library import project_brand

    brand = project_brand(session, project) if project else None
    brand_names = (kit.brand_names_json if kit and kit.brand_names_json else ([brand] if brand else []))
    disclaimers = kit.required_disclaimers_json if kit else []
    asset_ids = [member["asset_id"] for member in family.members_json or []]
    assets = {asset.id: asset for asset in session.scalars(select(Asset).where(Asset.id.in_(asset_ids), Asset.workspace_id == workspace_id)).all()}
    profiles = {profile.asset_id: profile for profile in session.scalars(select(CreativeProfile).where(CreativeProfile.asset_id.in_(asset_ids))).all()}
    jobs: dict[str, ReviewJob] = {}
    for job in session.scalars(select(ReviewJob).where(ReviewJob.main_asset_id.in_(asset_ids)).order_by(ReviewJob.created_at)).all():
        jobs[job.main_asset_id] = job
    master = family.master_asset_id
    master_job = jobs.get(master)
    master_loudness = None
    if master_job:
        loudness = next((item for item in master_job.check_results_json or [] if item.get("check_id") == "loudness"), None)
        value = ((loudness or {}).get("measured_values") or {}).get("integrated_loudness_lufs")
        master_loudness = float(value) if isinstance(value, (int, float)) else None
    members = []
    for member in family.members_json or []:
        asset = assets.get(member["asset_id"])
        if asset is None:
            members.append({**member, "role_label": ROLES.get(member["role"], member["role"]), "file_name": None,
                            "checks": [{"check": "File", "status": "fail", "message": "This version is no longer available."}]})
            continue
        job = jobs.get(asset.id)
        members.append({
            **member,
            "role_label": ROLES.get(member["role"], member["role"]),
            "file_name": asset.original_filename,
            "version": asset.version,
            "reviewed": job is not None,
            "checks": member_checks(
                member,
                metadata=asset.metadata_json or {},
                check_results=job.check_results_json if job else None,
                fingerprint=profiles.get(asset.id).fingerprint_json if profiles.get(asset.id) else None,
                master_fingerprint=profiles.get(master).fingerprint_json if profiles.get(master) else None,
                master_loudness=master_loudness,
                brand_names=brand_names,
                disclaimers=disclaimers,
            ),
        })
    return {
        "id": family.id,
        "project_id": family.project_id,
        "name": family.name,
        "master_asset_id": family.master_asset_id,
        "members": members,
        "summary": family_summary(members),
    }


def _family_members(session: SessionDep, workspace_id: str, project: Project, payload: VersionFamilyWrite) -> list[dict[str, Any]]:
    members = []
    seen = set()
    for member in payload.members:
        asset = _asset(session, workspace_id, member.asset_id)
        if asset.category != AssetCategory.MAIN_VIDEO.value:
            raise HTTPException(status_code=422, detail={"code": "NOT_A_VIDEO_ASSET"})
        if asset.id in seen:
            continue
        seen.add(asset.id)
        members.append({
            "asset_id": asset.id,
            "role": member.role,
            "target_seconds": member.target_seconds,
            "aspect": member.aspect,
            "language": (member.language or "").strip() or None,
        })
    if str(payload.master_asset_id) not in seen:
        raise HTTPException(status_code=422, detail={"code": "MASTER_NOT_IN_FAMILY",
                                                     "message": "Include the master in the list of versions."})
    return members


@router.get("/projects/{project_id}/version-families")
def list_families(project_id: UUID, workspace: WorkspaceDep, session: SessionDep) -> list[dict[str, Any]]:
    project = get_project(session, workspace.workspace_id, project_id)
    families = session.scalars(select(VersionFamily).where(VersionFamily.workspace_id == workspace.workspace_id, VersionFamily.project_id == project.id)).all()
    return [_family_view(session, workspace.workspace_id, family) for family in families]


@router.post("/projects/{project_id}/version-families", status_code=status.HTTP_201_CREATED)
def create_family(project_id: UUID, payload: VersionFamilyWrite, workspace: InsightsManageDep, session: SessionDep) -> dict[str, Any]:
    project = get_project(session, workspace.workspace_id, project_id)
    family = VersionFamily(
        workspace_id=workspace.workspace_id, project_id=project.id, name=payload.name.strip(),
        master_asset_id=str(payload.master_asset_id), members_json=_family_members(session, workspace.workspace_id, project, payload),
    )
    session.add(family)
    session.flush()
    _audit(session, workspace, "version_family.created", "version_family", family.id)
    session.commit()
    return _family_view(session, workspace.workspace_id, family)


def _family(session: SessionDep, workspace_id: str, family_id: UUID) -> VersionFamily:
    family = session.scalar(select(VersionFamily).where(VersionFamily.id == str(family_id), VersionFamily.workspace_id == workspace_id))
    if family is None:
        raise HTTPException(status_code=404, detail={"code": "VERSION_FAMILY_NOT_FOUND"})
    return family


@router.put("/version-families/{family_id}")
def update_family(family_id: UUID, payload: VersionFamilyWrite, workspace: InsightsManageDep, session: SessionDep) -> dict[str, Any]:
    family = _family(session, workspace.workspace_id, family_id)
    project = get_project(session, workspace.workspace_id, UUID(family.project_id))
    family.name = payload.name.strip()
    family.master_asset_id = str(payload.master_asset_id)
    family.members_json = _family_members(session, workspace.workspace_id, project, payload)
    _audit(session, workspace, "version_family.updated", "version_family", family.id)
    session.commit()
    return _family_view(session, workspace.workspace_id, family)


@router.delete("/version-families/{family_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_family(family_id: UUID, workspace: InsightsManageDep, session: SessionDep) -> Response:
    family = _family(session, workspace.workspace_id, family_id)
    _audit(session, workspace, "version_family.deleted", "version_family", family.id)
    session.delete(family)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
