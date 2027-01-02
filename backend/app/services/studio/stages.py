"""Review of ideas, scripts, character, location and prop sheets, images and audio.

Each submission is a new version of a titled asset in a project. The checks that need no AI always run;
the AI rubric runs only when asked and configured. A creative director can also score parameters by
hand, so the benchmark works before live AI is switched on. Approval locks the asset as a project
reference that every later stage is checked against.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import ApprovedReference, Asset, BrandKit, Project, ProjectBrandKit, StageReview
from app.schemas.reviews import AssetCategory
from app.services.ai.providers import ProviderImage
from app.services.benchmark import BenchmarkSettingsView, evaluate_criteria, rating_is_valid
from app.services.intelligence.paid import InsightError
from app.services.studio import audio_checks, consistency, image_checks, sheet_checks, text_checks
from app.services.studio.ai_review import empty_rubric, run_stage_ai
from app.services.studio.corrections import (
    AREA_LABELS,
    METHODS,
    analyse_prompt,
    build_correction_prompt,
    inpainting_instructions,
    method_for_parameter,
)
from app.services.studio.embeddings import read_image_rgb

STAGES: dict[str, dict[str, Any]] = {
    "idea": {"label": "Idea", "categories": [AssetCategory.IDEA_DOCUMENT], "text": True, "reference_kind": "idea"},
    "script": {"label": "Script", "categories": [AssetCategory.SCRIPT_DRAFT], "text": True, "reference_kind": "script"},
    "character_sheet": {"label": "Character sheet", "categories": [AssetCategory.CHARACTER_REFERENCE_SHEETS], "text": False, "reference_kind": "character"},
    "location_sheet": {"label": "Location sheet", "categories": [AssetCategory.LOCATION_REFERENCE_SHEETS], "text": False, "reference_kind": "location"},
    "prop_sheet": {"label": "Props and product sheet", "categories": [AssetCategory.PRODUCT_REFERENCE_IMAGES], "text": False, "reference_kind": "product"},
    "image": {"label": "Image", "categories": [AssetCategory.GENERATED_IMAGE], "text": False, "reference_kind": "style"},
    "audio": {"label": "Audio and voiceover", "categories": [AssetCategory.AUDIO_TRACK], "text": False, "reference_kind": "voice"},
}
PIPELINE_ORDER = ["brief", "idea", "script", "character_sheet", "location_sheet", "prop_sheet", "image", "video", "approval", "delivery", "performance"]
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


class StageError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _asset_path(asset: Asset) -> Path:
    from app.core.config import get_settings
    from app.services.storage import get_storage_backend

    return get_storage_backend(get_settings()).local_path(asset.storage_key)


def project_brand_kit(session: Session, workspace_id: str, project_id: str) -> BrandKit | None:
    link = session.get(ProjectBrandKit, project_id)
    if link is None:
        return None
    kit = session.get(BrandKit, link.brand_kit_id)
    return kit if kit is not None and kit.workspace_id == workspace_id else None


def brand_kit_dict(kit: BrandKit | None) -> dict[str, Any] | None:
    if kit is None:
        return None
    return {
        "id": kit.id, "name": kit.name, "brand_names": kit.brand_names_json or [], "colours": kit.colours_json or [],
        "required_disclaimers": kit.required_disclaimers_json or [], "banned_terms": kit.banned_terms_json or [],
        "allowed_claims": kit.allowed_claims_json or [], "tone_notes": kit.tone_notes,
        "approved_directions": kit.approved_directions_json or [], "rejected_directions": kit.rejected_directions_json or [],
        "preference_notes": kit.preference_notes,
    }


def locked_references(session: Session, workspace_id: str, project_id: str, kinds: Sequence[str] | None = None) -> list[dict[str, Any]]:
    query = select(ApprovedReference).where(
        ApprovedReference.workspace_id == workspace_id,
        ApprovedReference.project_id == project_id,
        ApprovedReference.locked.is_(True),
    )
    if kinds:
        query = query.where(ApprovedReference.kind.in_(list(kinds)))
    return [
        {"id": ref.id, "kind": ref.kind, "name": ref.name, "embeddings": ref.embeddings_json or {}, "asset_ids": ref.asset_ids_json or []}
        for ref in session.scalars(query.order_by(ApprovedReference.created_at)).all()
    ]


def _read_text(asset: Asset) -> str:
    from app.services.ai.visual_review import _extract_document_text

    path = _asset_path(asset)
    return _extract_document_text(path.read_bytes(), Path(asset.original_filename).suffix.lower())


def _past_texts(session: Session, workspace_id: str, exclude_title: str, project_id: str) -> list[dict[str, Any]]:
    rows = session.execute(
        select(StageReview, Project.name)
        .join(Project, Project.id == StageReview.project_id)
        .where(StageReview.workspace_id == workspace_id, StageReview.stage.in_(["idea", "script"]))
        .order_by(StageReview.created_at.desc())
        .limit(300)
    ).all()
    seen: set[tuple[str, str]] = set()
    out = []
    for review, project_name in rows:
        key = (review.project_id, review.title)
        if key in seen or (review.project_id == project_id and review.title == exclude_title):
            continue
        seen.add(key)
        out.append({"id": review.id, "title": review.title, "project_name": project_name, "stage": review.stage,
                    "text": (review.details_json or {}).get("extracted_text") or review.text_content or ""})
    return out


def _check(check_id: str, status: str, message: str, measured: dict[str, Any] | None = None,
           findings: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    return {"check_id": check_id, "status": status, "message": message, "measured": measured or {}, "findings": list(findings)}


def _png_image(rgb: Any, index: int) -> ProviderImage:
    import cv2

    height, width = rgb.shape[:2]
    scale = min(1.0, 1280 / max(height, width))
    small = cv2.resize(rgb, (int(width * scale), int(height * scale))) if scale < 1 else rgb
    ok, data = cv2.imencode(".jpg", cv2.cvtColor(small, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise StageError("IMAGE_ENCODE_FAILED", "An image could not be prepared for the AI review.")
    return ProviderImage(timestamp_seconds=float(index), mime_type="image/jpeg", data=data.tobytes())


def run_checks(session: Session, review: StageReview, project: Project, assets: Sequence[Asset]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run the checks that need no AI. Returns (checks, artefacts) where artefacts hold text,
    images and measurements for the AI step."""
    stage = review.stage
    details = dict(review.details_json or {})
    checks: list[dict[str, Any]] = []
    artefacts: dict[str, Any] = {"text": None, "images": [], "image_labels": [], "measurements": {}, "embeddings": {}}
    kit = brand_kit_dict(project_brand_kit(session, review.workspace_id, project.id))

    if STAGES[stage]["text"]:
        parts = [review.text_content or ""]
        for asset in assets:
            try:
                parts.append(_read_text(asset))
            except Exception:  # unreadable document: the check reports it rather than failing the review
                checks.append(_check("document_text", "failed", f"Could not read text from {asset.original_filename}."))
        text = "\n".join(part for part in parts if part).strip()
        details["extracted_text"] = text[:50000]
        artefacts["text"] = text
        if not text:
            checks.append(_check("content", "failed", "There is no text to review. Paste it or upload a TXT, DOCX or PDF."))
        elif stage == "idea":
            result = text_checks.idea_checks(text, brief=project.creative_brief, past_work=_past_texts(session, review.workspace_id, review.title, project.id))
            checks.append(_check("idea_checks", "complete", f"{result['word_count']} words checked against the brief and past work.",
                                 {k: v for k, v in result.items() if k != "findings"}, result["findings"]))
        else:
            target = details.get("target_seconds")
            result = text_checks.script_checks(
                text, video_type=project.video_type, language=project.language, brand_kit=kit,
                target_seconds=float(target) if isinstance(target, (int, float)) and target > 0 else None,
                past_work=_past_texts(session, review.workspace_id, review.title, project.id),
            )
            checks.append(_check("script_checks", "complete",
                                 f"{len(result['scenes'])} scene(s), {result['shot_count']} shot(s)"
                                 + (f", about {round(result['estimated_seconds'])} seconds." if isinstance(result.get("estimated_seconds"), (int, float)) else "."),
                                 {k: v for k, v in result.items() if k != "findings"}, result["findings"]))
        artefacts["measurements"] = {"checks": [c["measured"] for c in checks if c["status"] == "complete"]}

    elif stage in {"character_sheet", "location_sheet", "prop_sheet", "image"}:
        views: dict[str, str] = {k: v for k, v in (details.get("views") or {}).items() if isinstance(v, str)}
        measures: dict[str, dict[str, Any]] = {}
        labels: dict[str, str] = {}
        findings: list[dict[str, Any]] = []
        readiness: dict[str, Any] = {}
        technical: dict[str, float] = {}
        target_aspect = details.get("target_aspect")
        for index, asset in enumerate(assets, start=1):
            label = f"{'Variant' if stage == 'image' else 'Image'} {index}" + (f" ({views[asset.id].replace('_', ' ')})" if asset.id in views else "")
            labels[asset.id] = label
            if Path(asset.original_filename).suffix.lower() not in IMAGE_EXTENSIONS:
                checks.append(_check("image_measure", "not_run", f"{asset.original_filename} is a PDF; upload images to measure each view."))
                continue
            try:
                rgb = read_image_rgb(_asset_path(asset))
                import cv2  # noqa: F401  (image size before downscaling)

                original = cv2.imread(str(_asset_path(asset)), cv2.IMREAD_UNCHANGED)
                size = original.shape[:2] if original is not None else rgb.shape[:2]
            except Exception:
                checks.append(_check("image_measure", "failed", f"{asset.original_filename} could not be read."))
                continue
            measured = image_checks.measure_image(rgb, size)
            measures[asset.id] = measured
            image_findings = image_checks.image_findings(measured, label=label, target_aspect=target_aspect)
            for finding in image_findings:
                finding["asset_id"] = asset.id
            findings.extend(image_findings)
            penalty = sum({"must_fix": 3.0, "should_fix": 1.5, "can_accept": 0.5}.get(f["severity"], 0) for f in image_findings)
            technical[asset.id] = round(max(0.0, 10.0 - penalty), 1)
            if stage == "image":
                readiness[asset.id] = image_checks.image_to_video_readiness(measured, target_aspect)
            try:
                artefacts["embeddings"][asset.id] = consistency.embed_image_file(_asset_path(asset))
            except Exception as error:  # DINOv2 configured but unavailable, for example
                checks.append(_check("embedding", "failed", f"Visual features could not be computed: {error}"))
            artefacts["images"].append(_png_image(rgb, index))
            artefacts["image_labels"].append(label)
        checks.append(_check("image_quality", "complete" if measures else "not_run",
                             f"{len(measures)} image(s) measured.", {"images": measures, "labels": labels, "technical": technical}, findings))
        if stage != "image":
            sheet_findings, summary = sheet_checks.sheet_findings(stage, views, measures, {**details, "title": review.title}, labels)
            checks.append(_check("sheet_completeness", "complete", "Required views and colour consistency checked.", summary, sheet_findings))
        else:
            references = locked_references(session, review.workspace_id, project.id, ["character", "location", "product"])
            images = [{"asset_id": asset_id, "label": labels[asset_id], "embedding": artefacts["embeddings"].get(asset_id)} for asset_id in measures]
            if references:
                result = consistency.check_images(images, references)
                checks.append(_check("reference_consistency", "complete",
                                     f"Compared with {len(references)} locked reference(s).", {"images": result["images"]}, result["findings"]))
            else:
                result = {"images": []}
                checks.append(_check("reference_consistency", "not_run", "No locked references in this project yet."))
            if len(images) > 1:
                checks.append(_check("variant_ranking", "complete", "Variants ranked by reference match and technical quality.",
                                     {"ranking": consistency.rank_variants(images, result, technical)}))
            checks.append(_check("image_to_video", "complete", "Image-to-video readiness checked.", {"readiness": readiness}))
            prompt = details.get("prompt")
            if isinstance(prompt, str) and prompt.strip():
                analysis = analyse_prompt(prompt, model=details.get("generation_tool") or "other", references_attached=bool(references))
                checks.append(_check("prompt_quality", "complete", f"Prompt quality {analysis['score']}/10.", analysis))
        artefacts["measurements"] = {"images": measures, "sheet": next((c["measured"] for c in checks if c["check_id"] == "sheet_completeness"), None)}

    elif stage == "audio":
        findings = []
        measured_all: dict[str, Any] = {}
        for asset in assets:
            try:
                measured = audio_checks.measure_audio(_asset_path(asset))
            except audio_checks.AudioCheckError as error:
                checks.append(_check("audio_measure", "failed", str(error)))
                continue
            target = details.get("loudness_target") or ("broadcast_ebu" if project.video_type == "tv_commercial" else "digital")
            target_seconds = details.get("target_seconds")
            audio_findings = audio_checks.audio_findings(measured, target=target, target_duration=float(target_seconds) if isinstance(target_seconds, (int, float)) else None)
            transcript = audio_checks.run_audio_transcription(_asset_path(asset), None)
            if transcript:
                measured["transcript"] = transcript["text"][:5000]
                measured["speaking_rate"] = audio_checks.speaking_rate(transcript["text"], measured["duration_seconds"], transcript.get("language") or "en")
                script_text = details.get("script_text") or _approved_script_text(session, review.workspace_id, project.id)
                if script_text:
                    comparison = audio_checks.compare_with_script(transcript["text"], script_text)
                    measured["script_comparison"] = comparison
                    if comparison["match_ratio"] < 0.85:
                        audio_findings.append({"code": "AUDIO_SCRIPT_MISMATCH", "severity": "should_fix", "area": "script_adherence",
                                               "title": f"The recording matches the script {round(comparison['match_ratio'] * 100)}%",
                                               "detail": "Missing: " + "; ".join(comparison["missing_from_recording"][:3]),
                                               "fix": "Re-record or regenerate the lines that differ from the approved script.", "method": "regenerate_vo_line"})
            else:
                measured["transcript"] = None
            for finding in audio_findings:
                finding["asset_id"] = asset.id
            findings.extend(audio_findings)
            measured_all[asset.id] = measured
        checks.append(_check("audio_quality", "complete" if measured_all else "failed",
                             f"{len(measured_all)} track(s) measured." + ("" if any(m.get("transcript") for m in measured_all.values())
                                                                          else " Local transcription is not available, so script comparison was not run."),
                             {"tracks": measured_all}, findings))
        artefacts["measurements"] = {"tracks": {k: {kk: vv for kk, vv in v.items() if kk != "silences"} for k, v in measured_all.items()}}
        artefacts["text"] = "\n".join(m.get("transcript") or "" for m in measured_all.values()) or None

    review.details_json = details
    return checks, artefacts


def _approved_script_text(session: Session, workspace_id: str, project_id: str) -> str | None:
    review = session.scalar(
        select(StageReview).where(StageReview.workspace_id == workspace_id, StageReview.project_id == project_id,
                                  StageReview.stage == "script", StageReview.status == "approved")
        .order_by(StageReview.approved_at.desc())
    )
    return (review.details_json or {}).get("extracted_text") if review else None


def all_findings(checks: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [finding for check in checks for finding in check.get("findings", [])]


def evaluate(review: StageReview, settings: BenchmarkSettingsView, brand_kit_id: str | None) -> dict[str, Any]:
    rubric = review.rubric_json or {}
    benchmark, source = settings.benchmark_for(rubric.get("rubric_id") or review.stage, brand_kit_id)
    findings = all_findings(review.checks_json or [])
    open_must_fix = sum(1 for f in findings if f.get("severity") == "must_fix")
    failed = [c["message"] for c in review.checks_json or [] if c.get("status") == "failed"]
    result = evaluate_criteria(rubric.get("criteria") or [], scale=10, benchmark=benchmark,
                               require_all_parameters=settings.require_all_parameters, open_must_fix=open_must_fix,
                               incomplete_checks=failed)
    result.update({"benchmark_source": source, "mode": settings.mode})
    return result


def correction_cards(review: StageReview, project: Project, references: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    details = review.details_json or {}
    tool = details.get("generation_tool") or "other"
    reference_names = [f"{ref['kind']}: {ref['name']}" for ref in references]
    cards: list[dict[str, Any]] = []
    for index, finding in enumerate(all_findings(review.checks_json or []), start=1):
        method = finding.get("method") or "other"
        card = {
            "id": f"check-{index}", "source": "check", "severity": finding.get("severity"), "title": finding.get("title"),
            "problem": finding.get("detail"), "why_it_matters": _why(finding.get("area")), "required_correction": finding.get("fix"),
            "method": method, "method_label": METHODS.get(method, METHODS["other"])["label"], "area": finding.get("area") or "other",
            "area_label": AREA_LABELS.get(finding.get("area") or "other", (finding.get("area") or "other").replace("_", " ").capitalize()),
            "asset_id": finding.get("asset_id"), "start_seconds": finding.get("start_seconds"), "human_check": bool(finding.get("human_check")),
            "current_score": None, "required_score": None, "gap": None, "prompt": finding.get("prompt"),
        }
        if METHODS.get(method, {}).get("generation") and not card["prompt"]:
            card["generation"] = build_correction_prompt(tool, problem=str(finding.get("title")), correction=str(finding.get("fix")),
                                                         original_prompt=details.get("prompt"), references=reference_names,
                                                         aspect=details.get("target_aspect"))
        cards.append(card)
    benchmark = review.benchmark_json or {}
    for parameter in benchmark.get("parameters", []):
        if parameter.get("status") != "below_benchmark":
            continue
        method, area = method_for_parameter(parameter["criterion_id"])
        card = {
            "id": f"parameter-{parameter['criterion_id']}", "source": "parameter", "severity": "must_fix" if parameter.get("mandatory") else "should_fix",
            "title": f"{parameter['label']} below benchmark", "problem": "; ".join(str(e) for e in parameter.get("evidence") or []) or None,
            "why_it_matters": _why(area), "required_correction": parameter.get("suggested_fix") or "Raise this parameter to the benchmark.",
            "method": method, "method_label": METHODS.get(method, METHODS["other"])["label"], "area": area,
            "area_label": parameter["label"], "asset_id": None, "start_seconds": None, "human_check": False,
            "current_score": parameter.get("score"), "required_score": benchmark.get("benchmark"), "gap": parameter.get("gap"), "prompt": None,
        }
        if METHODS.get(method, {}).get("generation"):
            card["generation"] = build_correction_prompt(tool, problem=card["title"], correction=card["required_correction"],
                                                         original_prompt=details.get("prompt"), references=reference_names,
                                                         aspect=details.get("target_aspect"))
            if method == "localized_fix":
                card["inpainting"] = inpainting_instructions(parameter["label"].lower() + " problem area", ["composition", "lighting", "everything else"])
        cards.append(card)
    order = {"must_fix": 0, "should_fix": 1, "can_accept": 2}
    return sorted(cards, key=lambda card: (order.get(card["severity"], 3), card["id"]))


_WHY = {
    "product_accuracy": "It misrepresents the client's real product and reduces trust in the ad.",
    "character_consistency": "Viewers notice a character changing and stop believing the story.",
    "opening_hook": "Most viewers decide in the first seconds whether to keep watching.",
    "production_completeness": "Missing views make every generated shot from that angle drift.",
    "technical_quality": "Low technical quality shows on every screen and cannot be fixed later.",
    "brief_alignment": "Work that misses the brief is rejected however good it looks.",
    "loudness_technical": "Wrong loudness is turned down or rejected by platforms and broadcasters.",
}


def _why(area: str | None) -> str:
    return _WHY.get(area or "", "It keeps the asset below Articog's quality benchmark.")


def submit_review(
    session: Session,
    *,
    workspace_id: str,
    user_id: str | None,
    project: Project,
    stage: str,
    title: str,
    asset_ids: Sequence[str],
    text: str | None,
    details: dict[str, Any],
    run_ai: bool,
    settings: BenchmarkSettingsView,
    batch_id: str | None = None,
) -> StageReview:
    if stage not in STAGES:
        raise StageError("STAGE_UNKNOWN", "Unknown review stage.", 422)
    spec = STAGES[stage]
    assets = []
    for asset_id in dict.fromkeys(asset_ids):
        asset = session.get(Asset, asset_id)
        if asset is None or asset.workspace_id != workspace_id or asset.project_id != project.id or asset.deleted_at is not None:
            raise StageError("ASSET_NOT_FOUND", "An attached file does not belong to this project.", 404)
        if asset.category not in {category.value for category in spec["categories"]}:
            raise StageError("ASSET_WRONG_TYPE", f"{asset.original_filename} was not uploaded as a {spec['label'].lower()} file.", 422)
        assets.append(asset)
    if not assets and not (spec["text"] and (text or "").strip()):
        raise StageError("CONTENT_REQUIRED", "Attach a file" + (" or paste the text" if spec["text"] else "") + " to review.", 422)
    latest = session.scalar(
        select(StageReview).where(StageReview.workspace_id == workspace_id, StageReview.project_id == project.id,
                                  StageReview.stage == stage, StageReview.title == title)
        .order_by(StageReview.version.desc()).limit(1)
    )
    review = StageReview(
        workspace_id=workspace_id, project_id=project.id, stage=stage, title=title,
        version=(latest.version + 1) if latest else 1, parent_review_id=latest.id if latest else None,
        batch_id=batch_id, asset_ids_json=[a.id for a in assets], text_content=(text or None),
        details_json=details, created_by_user_id=user_id,
    )
    session.add(review)
    session.flush()
    checks, artefacts = run_checks(session, review, project, assets)
    review.checks_json = checks
    review.details_json = {**(review.details_json or {}), "embeddings": artefacts["embeddings"]}
    review.rubric_json = empty_rubric(stage, "AI review not run yet; a creative director can score it by hand.")
    review.ai_status = "not_run"
    if run_ai:
        run_ai_review(session, review, project, artefacts)
    refresh_status(session, review, settings)
    if latest is not None and latest.status not in {"approved", "rejected"}:
        latest.status = "superseded"
    return review


def run_ai_review(session: Session, review: StageReview, project: Project, artefacts: dict[str, Any] | None = None) -> None:
    if artefacts is None:
        assets = [session.get(Asset, asset_id) for asset_id in review.asset_ids_json or []]
        _checks, artefacts = run_checks(session, review, project, [a for a in assets if a is not None])
    kit = brand_kit_dict(project_brand_kit(session, review.workspace_id, project.id))
    references = locked_references(session, review.workspace_id, project.id)
    context = {
        "stage": review.stage, "title": review.title, "version": review.version, "video_type": project.video_type,
        "objective": project.objective, "audience": project.audience, "platform": project.platform_placement,
        "territory": project.territory, "language": project.language, "creative_brief": project.creative_brief,
        "brand_kit": kit, "locked_references": [{"kind": r["kind"], "name": r["name"]} for r in references],
        "details": {k: v for k, v in (review.details_json or {}).items() if k not in {"embeddings", "extracted_text"}},
    }
    try:
        result, model, cost = run_stage_ai(session, review.stage, context=context, content_text=artefacts.get("text"),
                                           measurements=artefacts.get("measurements") or {}, images=artefacts.get("images") or [],
                                           image_labels=artefacts.get("image_labels") or [])
    except InsightError as error:
        review.ai_status = error.code.lower()
        review.ai_message = error.message
        return
    review.rubric_json = result
    review.ai_status = "complete" if not result.get("issues") else "incomplete"
    review.ai_message = "; ".join(result.get("issues") or [])[:2000] or f"Scored by {model}."
    review.cost_micros = (review.cost_micros or 0) + cost


def apply_manual_ratings(review: StageReview, ratings: Sequence[dict[str, Any]], user_id: str) -> None:
    rubric = dict(review.rubric_json or {})
    criteria = [dict(item) for item in rubric.get("criteria") or []]
    by_id = {item["criterion_id"]: item for item in criteria}
    for mark in ratings:
        item = by_id.get(mark.get("criterion_id"))
        if item is None:
            raise StageError("CRITERION_UNKNOWN", "A rating names a parameter that is not in this rubric.", 422)
        if mark.get("not_applicable"):
            reason = str(mark.get("reason") or "").strip()
            if not reason:
                raise StageError("REASON_REQUIRED", f"Give a reason why {item['label']} does not apply.", 422)
            item.update({"applicable": False, "not_applicable_reason": reason, "rating": None, "assessment_status": "not_applicable",
                         "assessed_by": "creative_director", "assessment_error": None})
            continue
        rating = mark.get("rating")
        if rating is None:
            item.update({"rating": None, "assessment_status": "unassessed", "assessed_by": None,
                         "assessment_error": "Cleared by the creative director."})
            continue
        if not rating_is_valid(rating, 10):
            raise StageError("RATING_INVALID", "Ratings run from 0 to 10 in steps of 0.5.", 422)
        evidence = str(mark.get("evidence") or "").strip()
        if not evidence:
            raise StageError("EVIDENCE_REQUIRED", f"Add the evidence for the {item['label']} rating.", 422)
        item.update({"applicable": True, "not_applicable_reason": None, "rating": float(rating), "assessment_status": "scored",
                     "assessed_by": "creative_director", "assessed_by_user_id": user_id, "evidence": [evidence[:1000]],
                     "suggested_fix": str(mark.get("suggested_fix") or "").strip()[:1500] or None, "assessment_error": None})
    rubric["criteria"] = criteria
    review.rubric_json = rubric


def refresh_status(session: Session, review: StageReview, settings: BenchmarkSettingsView) -> None:
    kit = project_brand_kit(session, review.workspace_id, review.project_id)
    review.benchmark_json = evaluate(review, settings, kit.id if kit else None)
    if review.status in {"approved", "rejected", "superseded"}:
        return
    benchmark = review.benchmark_json
    if benchmark["meets_benchmark"]:
        review.status = "ready_for_approval"
    elif benchmark["complete"] or benchmark["below_count"]:
        review.status = "needs_revision"
    else:
        review.status = "checked"


def can_approve(review: StageReview, settings: BenchmarkSettingsView) -> tuple[bool, list[str]]:
    benchmark = review.benchmark_json or {}
    if review.status in {"approved", "superseded", "rejected"}:
        return False, [f"This version is {review.status}."]
    blockers = list(benchmark.get("blockers") or [])
    if settings.mode == "enforced" and not benchmark.get("meets_benchmark"):
        return False, blockers or ["The benchmark has not been met."]
    hard = [f["title"] for f in all_findings(review.checks_json or []) if f.get("severity") == "must_fix"]
    if hard:
        return False, [f"Must-fix check open: {title}" for title in hard]
    return True, blockers


def lock_reference(session: Session, review: StageReview, user_id: str, name: str | None = None, description: str | None = None) -> ApprovedReference:
    kind = STAGES[review.stage]["reference_kind"]
    reference_name = (name or review.title).strip()[:160]
    existing = session.scalar(select(ApprovedReference).where(
        ApprovedReference.workspace_id == review.workspace_id, ApprovedReference.project_id == review.project_id,
        ApprovedReference.kind == kind, ApprovedReference.name == reference_name))
    embeddings = {asset_id: value for asset_id, value in ((review.details_json or {}).get("embeddings") or {}).items()}
    if existing is None:
        existing = ApprovedReference(workspace_id=review.workspace_id, project_id=review.project_id, kind=kind, name=reference_name)
        session.add(existing)
    elif existing.locked and existing.stage_review_id and existing.stage_review_id != review.id:
        raise StageError("REFERENCE_LOCKED", f"“{reference_name}” is locked. Unlock it with a reason before replacing it.")
    existing.description = description or existing.description
    existing.stage_review_id = review.id
    existing.asset_ids_json = list(review.asset_ids_json or [])
    existing.embeddings_json = embeddings
    existing.locked = True
    existing.locked_by_user_id = user_id
    existing.locked_at = utc_now()
    existing.unlock_reason = None
    session.flush()
    return existing


def pipeline(session: Session, workspace_id: str, project: Project) -> list[dict[str, Any]]:
    from app.db.models import ReviewApproval, ReviewJob

    reviews = session.scalars(select(StageReview).where(StageReview.workspace_id == workspace_id, StageReview.project_id == project.id)
                              .order_by(StageReview.created_at)).all()
    by_stage: dict[str, list[StageReview]] = {}
    for review in reviews:
        by_stage.setdefault(review.stage, []).append(review)
    rows = []
    brief = text_checks.analyse_brief(project.creative_brief)
    rows.append({"stage": "brief", "label": "Client brief", "status": "complete" if not brief["missing"] else "incomplete",
                 "detail": f"{len(brief['present'])} of {len(brief['present']) + len(brief['missing'])} brief items present"})
    for stage in ("idea", "script", "character_sheet", "location_sheet", "prop_sheet", "image"):
        items = by_stage.get(stage, [])
        latest_by_title: dict[str, StageReview] = {}
        for item in items:
            latest_by_title[item.title] = item
        statuses = [item.status for item in latest_by_title.values()]
        status = ("approved" if statuses and all(s == "approved" for s in statuses) else "needs_revision" if "needs_revision" in statuses
                  else "in_review" if statuses else "not_started")
        rows.append({"stage": stage, "label": STAGES[stage]["label"], "status": status,
                     "detail": f"{len(latest_by_title)} item(s), {statuses.count('approved')} approved" if statuses else "Nothing submitted"})
    job_count = session.scalar(select(func.count(ReviewJob.id)).where(ReviewJob.workspace_id == workspace_id, ReviewJob.project_id == project.id)) or 0
    approval = session.scalar(select(ReviewApproval).where(ReviewApproval.workspace_id == workspace_id, ReviewApproval.project_id == project.id))
    rows.append({"stage": "video", "label": "Video review", "status": "in_review" if job_count else "not_started", "detail": f"{job_count} review(s)"})
    rows.append({"stage": "approval", "label": "Creative director approval", "status": "approved" if approval else "not_started",
                 "detail": "Approved" if approval else "Not approved yet"})
    audio = by_stage.get("audio", [])
    rows.insert(-2, {"stage": "audio", "label": STAGES["audio"]["label"], "status": "approved" if audio and audio[-1].status == "approved" else
                     ("in_review" if audio else "not_started"), "detail": f"{len({a.title for a in audio})} track(s)" if audio else "Nothing submitted"})
    return rows


def new_batch_id() -> str:
    return str(uuid.uuid4())
