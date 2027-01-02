"""API tests for the main_16 creative review pipeline."""

import os
import shutil
import subprocess
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import test_api as base  # noqa: E402  (same module pytest loads; sets the test environment first)

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.db.models import Asset, EvidenceRecord, Finding, ReviewJob  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.services.rubrics import get_rubric_profile  # noqa: E402

FFMPEG = shutil.which("ffmpeg") is not None


def png(seed: int, size=(1080, 1920), colour=(240, 200, 40)) -> bytes:
    rng = np.random.default_rng(seed)
    image = cv2.resize(rng.integers(0, 255, (12, 7, 3), dtype=np.uint8), size, interpolation=cv2.INTER_NEAREST)
    cv2.circle(image, (size[0] // 2, size[1] // 3), size[0] // 5, colour, -1)
    ok, data = cv2.imencode(".png", image)
    assert ok
    return data.tobytes()


def creative_values(rating_for: dict[str, float]) -> dict:
    rubric = get_rubric_profile("meta_ad")
    criteria = []
    for c in rubric.criteria:
        criteria.append({"criterion_id": c.id, "label": c.label, "weight": c.weight, "mandatory": c.mandatory, "applicable": True,
                         "rating": rating_for.get(c.id, 9.0), "assessment_status": "scored", "assessed_by": "ai",
                         "evidence": [{"start_seconds": 1.0, "end_seconds": 2.0, "observation": "Seen."}], "suggested_fix": "Improve it."})
    return {"rubric_id": "meta_ad", "rubric_version": 3, "rating_scale_max": 10, "criteria": criteria, "stop_hold_flags": [],
            "coverage": {"percent": 100, "scored_weight": 100, "applicable_weight": 100}, "score": 90.0}


class StudioApiTests(unittest.TestCase):
    setUp = base.ReviewApiTests.setUp
    tearDown = base.ReviewApiTests.tearDown
    create_project = base.ReviewApiTests.create_project

    def upload(self, project_id: str, category: str, name: str, data: bytes, mime: str, client=None) -> dict:
        response = (client or self.client).post(
            f"/api/v1/projects/{project_id}/assets",
            headers={"Idempotency-Key": f"studio-{uuid.uuid4().hex}"},
            data={"category": category}, files={"upload": (name, data, mime)},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_benchmark_settings_permissions_and_validation(self) -> None:
        settings = self.client.get("/api/v1/benchmark/settings").json()
        self.assertEqual((settings["default_benchmark"], settings["mode"]), (8.5, "advisory"))
        body = {"default_benchmark": 8.5, "mode": "enforced", "category_overrides": {"brand_film": 8.0},
                "generation_rates": {"kling": {"per_second": 0.1}}}
        self.assertEqual(self.editor_client.put("/api/v1/benchmark/settings", json=body).status_code, 403)
        saved = self.reviewer_client.put("/api/v1/benchmark/settings", json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["mode"], "enforced")
        bad = self.client.put("/api/v1/benchmark/settings", json={**body, "default_benchmark": 4})
        self.assertEqual(bad.status_code, 422)
        other = self.other_client.get("/api/v1/benchmark/settings").json()
        self.assertEqual(other["mode"], "advisory")  # other workspace untouched

    def test_image_variants_ranking_manual_scores_approval_and_locking(self) -> None:
        project = self.create_project()
        first = self.upload(project["id"], "generated_image", "v1.png", png(1), "image/png")
        second = self.upload(project["id"], "generated_image", "v2.png", png(1, size=(400, 700)), "image/png")
        response = self.client.post(f"/api/v1/projects/{project['id']}/stage-reviews", json={
            "stage": "image", "title": "Hero frame", "asset_ids": [first["id"], second["id"]],
            "details": {"target_aspect": "9:16", "generation_tool": "flux", "prompt": "a nice product"}})
        self.assertEqual(response.status_code, 201, response.text)
        review = response.json()
        checks = {c["check_id"]: c for c in review["checks"]}
        self.assertEqual(checks["image_quality"]["status"], "complete")
        self.assertEqual(checks["variant_ranking"]["measured"]["ranking"][0]["asset_id"], first["id"])
        self.assertIn("prompt_quality", checks)
        self.assertEqual(review["status"], "checked")
        self.assertEqual(review["ai_status"], "not_run")
        self.assertTrue(any(card["method"] in {"regenerate_image", "upscale"} for card in review["cards"]))
        rubric = review["rubric"]["criteria"]
        ratings = [{"criterion_id": c["criterion_id"], "rating": 9.0, "evidence": "Checked at 100%."} for c in rubric]
        self.assertEqual(self.editor_client.put(f"/api/v1/stage-reviews/{review['id']}/ratings", json={"ratings": ratings}).status_code, 403)
        scored = self.reviewer_client.put(f"/api/v1/stage-reviews/{review['id']}/ratings", json={"ratings": ratings})
        self.assertEqual(scored.status_code, 200, scored.text)
        self.assertTrue(scored.json()["benchmark_result"]["complete"])
        # The low-resolution variant is a must-fix check, so approval is blocked even with passing scores.
        blocked = self.reviewer_client.post(f"/api/v1/stage-reviews/{review['id']}/approve", json={"lock_reference": True})
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.json()["detail"]["code"], "BENCHMARK_NOT_MET")
        # New version with only the good variant.
        again = self.client.post(f"/api/v1/projects/{project['id']}/stage-reviews", json={
            "stage": "image", "title": "Hero frame", "asset_ids": [first["id"]], "details": {"target_aspect": "9:16"}}).json()
        self.assertEqual(again["version"], 2)
        self.reviewer_client.put(f"/api/v1/stage-reviews/{again['id']}/ratings", json={"ratings": ratings})
        approved = self.reviewer_client.post(f"/api/v1/stage-reviews/{again['id']}/approve", json={"lock_reference": True, "reference_name": "Hero look"})
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["status"], "approved")
        compare = self.client.get(f"/api/v1/stage-reviews/{again['id']}/compare").json()
        self.assertTrue(compare["has_previous"])
        refs = self.client.get(f"/api/v1/projects/{project['id']}/references").json()
        self.assertEqual(refs[0]["name"], "Hero look")
        self.assertTrue(refs[0]["locked"])
        self.assertEqual(self.reviewer_client.post(f"/api/v1/references/{refs[0]['id']}/unlock", json={"reason": "no"}).status_code, 422)
        unlocked = self.reviewer_client.post(f"/api/v1/references/{refs[0]['id']}/unlock", json={"reason": "Client changed the look."})
        self.assertFalse(unlocked.json()["locked"])
        self.assertEqual(self.other_client.get(f"/api/v1/stage-reviews/{again['id']}").status_code, 404)
        pdf = self.client.get(f"/api/v1/stage-reviews/{again['id']}/report.pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        content = self.client.get(f"/api/v1/stage-reviews/{again['id']}/asset/{first['id']}/content")
        self.assertEqual(content.status_code, 200)
        self.assertEqual(content.headers["content-type"], "image/png")

    def test_character_sheet_missing_views_and_locked_references_feed_image_checks(self) -> None:
        project = self.create_project()
        front = self.upload(project["id"], "character_reference_sheets", "front.png", png(5), "image/png")
        review = self.client.post(f"/api/v1/projects/{project['id']}/stage-reviews", json={
            "stage": "character_sheet", "title": "Riya", "asset_ids": [front["id"]],
            "details": {"views": {front["id"]: "front"}, "name": "Riya", "description": "student in a navy blazer"}}).json()
        sheet = next(c for c in review["checks"] if c["check_id"] == "sheet_completeness")
        self.assertIn("back", sheet["measured"]["missing_views"])
        prompts = [card for card in review["cards"] if card["method"] == "generate_missing_reference"]
        self.assertTrue(prompts and "Riya" in prompts[0]["prompt"])
        # Must-fix views are not missing (front is present), so a creative director may approve in advisory mode.
        rubric = review["rubric"]["criteria"]
        ratings = [{"criterion_id": c["criterion_id"], "rating": 9.0, "evidence": "Matches."} for c in rubric]
        self.reviewer_client.put(f"/api/v1/stage-reviews/{review['id']}/ratings", json={"ratings": ratings})
        approved = self.reviewer_client.post(f"/api/v1/stage-reviews/{review['id']}/approve", json={"lock_reference": True})
        self.assertEqual(approved.status_code, 200, approved.text)
        image = self.upload(project["id"], "generated_image", "shot.png", png(77, colour=(20, 20, 200)), "image/png")
        checked = self.client.post(f"/api/v1/projects/{project['id']}/stage-reviews", json={
            "stage": "image", "title": "Shot 1", "asset_ids": [image["id"]]}).json()
        consistency = next(c for c in checked["checks"] if c["check_id"] == "reference_consistency")
        self.assertEqual(consistency["status"], "complete")
        self.assertEqual(consistency["measured"]["images"][0]["matches"][0]["name"], "Riya")
        pipeline = self.client.get(f"/api/v1/projects/{project['id']}/pipeline").json()
        stages = {row["stage"]: row["status"] for row in pipeline["stages"]}
        self.assertEqual(stages["character_sheet"], "approved")

    def test_script_ai_path_and_approved_script_asset(self) -> None:
        project = self.create_project()
        script = ("[0-3s] VO: Admissions are open at Acme University.\n[3-8s] VISUAL: A student holds the brochure.\n"
                  "VO: Apply today at acme.example\n")
        no_key = self.client.post(f"/api/v1/projects/{project['id']}/stage-reviews",
                                  json={"stage": "script", "title": "MBA script", "text": script, "run_ai": True}).json()
        self.assertEqual(no_key["ai_status"], "gemini_not_configured")
        self.assertTrue(no_key["checks"][0]["measured"]["scenes"])
        rubric = get_rubric_profile_stage("script")
        payload = {"criteria": [{"criterion_id": c.id, "applicable": True, "rating": 9.0, "evidence": ["Line 1"], "suggested_fix": "Keep."}
                                for c in rubric.criteria], "alternative_hooks": ["Fees from 999. Apply today."]}
        with patch("app.services.studio.ai_review.run_paid_ai_call", return_value=(payload, "test-model", 1234)):
            rerun = self.client.post(f"/api/v1/stage-reviews/{no_key['id']}/ai")
        self.assertEqual(rerun.status_code, 200, rerun.text)
        body = rerun.json()
        self.assertEqual(body["ai_status"], "complete")
        self.assertEqual(body["rubric"]["extras"]["alternative_hooks"], ["Fees from 999. Apply today."])
        self.assertEqual(body["overall_score"], 9.0)
        self.assertEqual(body["status"], "ready_for_approval")
        approved = self.reviewer_client.post(f"/api/v1/stage-reviews/{body['id']}/approve", json={"lock_reference": True})
        self.assertEqual(approved.status_code, 200, approved.text)
        with SessionLocal() as session:
            asset = session.get(Asset, approved.json()["approved_script_asset_id"])
            self.assertEqual(asset.category, "approved_script")

    def _job_with_findings(self, project_id: str, ratings: dict[str, float], suffix: str) -> str:
        with SessionLocal() as session:
            asset = Asset(workspace_id="workspace-a", project_id=project_id, idempotency_key=f"studio-asset-{suffix}", category="main_video",
                          original_filename=f"{suffix}.mp4", storage_key=f"missing/{suffix}.mp4", media_type="video/mp4", size_bytes=1,
                          version=1, validated=True, metadata_json={"duration_seconds": 20.0, "frame_rate": 25})
            session.add(asset)
            session.flush()
            job = ReviewJob(workspace_id="workspace-a", project_id=project_id, main_asset_id=asset.id, idempotency_key=f"studio-job-{suffix}",
                            status="completed", review_mode="standard", cost_micros=0, submitted_by_user_id=self.editor_user_id,
                            check_results_json=[{"check_id": "creative_effectiveness", "status": "complete", "measured_values": creative_values(ratings)}])
            session.add(job)
            session.flush()
            finding = Finding(workspace_id="workspace-a", job_id=job.id, dedupe_key=uuid.uuid4().hex, code="AI_PRODUCT_SHAPE",
                              category="visual", severity="must_fix", title="The control panel changes shape between frames",
                              description="Buttons move between 8 and 12 seconds.", suggested_fix="Regenerate with the product sheet.",
                              ai_generated_shot=True, confidence=0.8)
            session.add(finding)
            session.flush()
            session.add(EvidenceRecord(workspace_id="workspace-a", finding_id=finding.id, asset_id=asset.id, start_seconds=8.0, end_seconds=12.0,
                                       evidence_type="frame_observation", evidence_class="B", quote_or_observation="Panel changes."))
            session.commit()
            return job.id

    def test_revision_tasks_verification_team_and_exports(self) -> None:
        project = self.create_project()
        job_id = self._job_with_findings(project["id"], {"opening_hook": 6.5}, "one")
        benchmark = self.client.get(f"/api/v1/jobs/{job_id}/benchmark").json()
        self.assertFalse(benchmark["meets_benchmark"])
        self.assertEqual(self.editor_client.post(f"/api/v1/jobs/{job_id}/tasks", json={}).status_code, 403)
        created = self.reviewer_client.post(f"/api/v1/jobs/{job_id}/tasks", json={"target_model": "kling"})
        self.assertEqual(created.status_code, 201, created.text)
        tasks = created.json()["items"]
        by_source = {t["source_type"]: t for t in tasks}
        self.assertEqual(by_source["finding"]["correction_method"], "regenerate_shot")
        self.assertIsNotNone(by_source["finding"]["negative_prompt"])
        self.assertEqual(by_source["parameter"]["parameter_id"], "opening_hook")
        self.assertEqual(by_source["parameter"]["correction_method"], "trim_restructure")
        self.assertEqual(self.reviewer_client.post(f"/api/v1/jobs/{job_id}/tasks", json={}).json()["created"], 0)  # no duplicates
        task_id = by_source["finding"]["id"]
        assign = self.reviewer_client.patch(f"/api/v1/tasks/{task_id}", json={"assignee_user_id": self.editor_user_id, "due_date": "2027-01-05"})
        self.assertEqual(assign.json()["assignee_user_id"], self.editor_user_id)
        self.assertEqual(self.editor_client.patch(f"/api/v1/tasks/{task_id}", json={"status": "fixed"}).json()["status"], "fixed")
        self.assertEqual(self.editor_client.patch(f"/api/v1/tasks/{task_id}", json={"status": "verified"}).status_code, 403)
        self.assertEqual(self.editor_client.patch(f"/api/v1/tasks/{by_source['parameter']['id']}", json={"status": "fixed"}).status_code, 403)
        new_job = self._job_with_findings(project["id"], {"opening_hook": 9.0}, "two")
        with SessionLocal() as session:  # the new version no longer has the panel problem
            for finding in session.query(Finding).filter(Finding.job_id == new_job).all():
                session.delete(finding)
            session.commit()
        verified = self.reviewer_client.post(f"/api/v1/tasks/{task_id}/verify", json={"job_id": new_job})
        self.assertEqual(verified.json()["status"], "verified", verified.text)
        hook = self.reviewer_client.post(f"/api/v1/tasks/{by_source['parameter']['id']}/verify", json={"job_id": new_job}).json()
        self.assertEqual(hook["verification"]["verdict"], "fixed")
        listed = self.client.get("/api/v1/tasks?mine=false&status=active").json()
        self.assertIn("counts", listed)
        self.assertEqual(self.editor_client.get("/api/v1/team/quality").status_code, 403)
        mine = self.editor_client.get("/api/v1/team/me").json()
        self.assertEqual(mine["people"][0]["user_id"], self.editor_user_id)
        self.assertIn("coaching", mine["caveat"])
        quality = self.reviewer_client.get("/api/v1/team/quality").json()
        self.assertGreaterEqual(quality["summary"]["assets_reviewed"], 1)
        edl = self.client.get(f"/api/v1/jobs/{job_id}/markers?format=resolve_edl")
        self.assertIn("|C:ResolveColorRed", edl.text)
        xml = self.client.get(f"/api/v1/jobs/{job_id}/markers?format=premiere_xml")
        self.assertIn("<marker>", xml.text)
        report = self.client.get(f"/api/v1/jobs/{job_id}/report.pdf")
        self.assertTrue(report.content.startswith(b"%PDF"))

    def test_enforced_benchmark_blocks_video_approval(self) -> None:
        from app.api.routes import approvals

        project = self.create_project()
        job_id = self._job_with_findings(project["id"], {"opening_hook": 6.5}, "gate")
        with SessionLocal() as session:  # no open must-fix, so only the benchmark can block
            for finding in session.query(Finding).filter(Finding.job_id == job_id).all():
                session.delete(finding)
            session.get(ReviewJob, job_id).technical_status = "pass"
            session.commit()
        patches = (patch.object(approvals, "all_required_checks_complete", return_value=True),
                   patch.object(approvals, "label_rights_complete", return_value=True),
                   patch.object(approvals, "label_rights_has_failure", return_value=False))
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        with SessionLocal() as session:
            self.assertTrue(approvals._job_is_ready_for_approval(session.get(ReviewJob, job_id), "workspace-a", session))
        self.reviewer_client.put("/api/v1/benchmark/settings", json={"default_benchmark": 8.5, "mode": "enforced"})
        with SessionLocal() as session:
            self.assertFalse(approvals._job_is_ready_for_approval(session.get(ReviewJob, job_id), "workspace-a", session))
        approval = self.reviewer_client.post(f"/api/v1/jobs/{job_id}/approval")
        self.assertEqual(approval.status_code, 409)

    def test_calibration_prompt_tools_and_provenance(self) -> None:
        project = self.create_project()
        review = self.client.post(f"/api/v1/projects/{project['id']}/stage-reviews",
                                  json={"stage": "idea", "title": "Campus idea", "text": "A student films her first day on campus. " * 10}).json()
        self.assertEqual(self.editor_client.post("/api/v1/calibration/cases", json={"name": "x", "subject_type": "stage_review",
                                                                                     "subject_id": review["id"]}).status_code, 403)
        case = self.reviewer_client.post("/api/v1/calibration/cases", json={"name": "Idea 1", "subject_type": "stage_review",
                                                                            "subject_id": review["id"]}).json()
        self.assertEqual(case["rubric_id"], "idea")
        self.reviewer_client.put(f"/api/v1/calibration/cases/{case['id']}/ratings", json={"ratings": {"hook_potential": 7, "brief_alignment": 8}})
        self.client.put(f"/api/v1/calibration/cases/{case['id']}/ratings", json={"ratings": {"hook_potential": 7.5, "brief_alignment": 5}})
        detail = self.client.get("/api/v1/calibration/cases").json()[0]
        self.assertEqual(detail["reference"], {"hook_potential": 7.25})
        self.assertEqual(detail["disputes"][0]["criterion_id"], "brief_alignment")
        report = self.client.get("/api/v1/calibration/report").json()
        self.assertEqual(report["benchmark_gate"]["pass_rate"], 1.0)
        self.assertEqual(report["summary"]["cases_with_ai"], 0)
        export = self.reviewer_client.get("/api/v1/calibration/promptfoo.yaml")
        self.assertIn('"tests"', export.text)
        check = self.client.post("/api/v1/prompt-check", json={"prompt": "nice shot", "model": "flux"}).json()
        self.assertLess(check["score"], 5)
        prompt = self.client.post("/api/v1/correction-prompt", json={"model": "veo", "problem": "Logo warps", "correction": "Use the brand asset"}).json()
        self.assertIsNotNone(prompt["negative_prompt"])
        brief = self.client.post("/api/v1/brief-check", json={"text": "Brand: Acme. Objective: leads."}).json()
        self.assertTrue(brief["missing"])
        image = self.upload(project["id"], "generated_image", "g.png", png(3), "image/png")
        record = self.client.put(f"/api/v1/assets/{image['id']}/generation", json={"tool": "flux", "prompt": "Product on white", "reference_ids": []})
        self.assertEqual(record.status_code, 200, record.text)
        self.assertTrue(self.client.get(f"/api/v1/assets/{image['id']}/generation").json()["recorded"])

    @unittest.skipUnless(FFMPEG, "FFmpeg is required")
    def test_audio_upload_and_checks(self) -> None:
        project = self.create_project()
        path = Path(os.environ["PRIVATE_STORAGE_DIR"]) / "vo-test.wav"
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=300:duration=4", "-af", "volume=-30dB", str(path)], check=True)
        audio = self.upload(project["id"], "audio_track", "vo.wav", path.read_bytes(), "audio/wav")
        review = self.client.post(f"/api/v1/projects/{project['id']}/stage-reviews", json={
            "stage": "audio", "title": "VO take 1", "asset_ids": [audio["id"]], "details": {"loudness_target": "digital"}}).json()
        check = review["checks"][0]
        self.assertEqual(check["status"], "complete")
        self.assertTrue(any(f["code"] == "AUDIO_LOUDNESS_OFF_TARGET" for f in check["findings"]))


def get_rubric_profile_stage(stage: str):
    from app.services.studio.ai_review import load_stage_rubric

    return load_stage_rubric(stage)


if __name__ == "__main__":
    unittest.main()
