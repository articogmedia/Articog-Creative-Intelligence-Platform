import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import test_api as base  # noqa: E402  (same module pytest loads; sets the test environment first)

from app.db.models import (  # noqa: E402
    Asset,
    CreativeProfile,
    EvidenceRecord,
    Finding,
    OutcomeRecord,
    ReviewJob,
)
from app.db.session import SessionLocal  # noqa: E402
from app.services.intelligence.connectors import SyncedMetric  # noqa: E402


CHECKS = [
    {"check_id": "metadata", "status": "complete",
     "measured_values": {"duration_seconds": 6.0, "width": 320, "height": 240, "has_audio": False}},
    {"check_id": "motion_cut_rhythm", "status": "complete",
     "measured_values": {"cut_rate_per_minute": 10.0, "cut_timestamps": [], "motion_per_second": [50, 50, 50, 50, 50, 50]}},
    {"check_id": "black_frames", "status": "complete",
     "measured_values": {"intervals": [{"start_seconds": 2.0, "end_seconds": 3.0}]}},
    {"check_id": "scene_detection", "status": "complete", "measured_values": {"sampled_timestamps_seconds": [0.5, 3.0, 5.5]}},
    {"check_id": "on_screen_text", "status": "complete", "measured_values": {"text_blocks": [
        {"timestamp_seconds": 0.5, "text": "ACME sale - AI generated"},
        {"timestamp_seconds": 5.5, "text": "Shop now"},
    ]}},
    {"check_id": "speech_transcription", "status": "complete", "measured_values": {"segments": [{"start_seconds": 0.2, "end_seconds": 2.0, "text": "Acme is here"}]}},
]


class IntelligenceApiTests(unittest.TestCase):
    setUp = base.ReviewApiTests.setUp
    tearDown = base.ReviewApiTests.tearDown
    create_project = base.ReviewApiTests.create_project

    @classmethod
    def setUpClass(cls) -> None:
        if shutil.which("ffmpeg") is None:
            raise unittest.SkipTest("FFmpeg is required.")
        root = Path(os.environ["PRIVATE_STORAGE_DIR"])
        root.mkdir(parents=True, exist_ok=True)
        cls.video_path = root / "intelligence-source.mp4"
        if not cls.video_path.exists():
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25:d=6",
                            "-pix_fmt", "yuv420p", str(cls.video_path)], check=True)

    def _reviewed_video(self, project_id: str, suffix: str, *, copy: bool = True) -> tuple[str, str]:
        path = self.video_path
        if copy:
            path = self.video_path.with_name(f"intelligence-{suffix}.mp4")
            shutil.copyfile(self.video_path, path)
        with SessionLocal() as session:
            asset = Asset(
                workspace_id="workspace-a", project_id=project_id, idempotency_key=f"intel-asset-{suffix}",
                category="main_video", original_filename=f"{suffix}.mp4", storage_key=str(path),
                media_type="video/mp4", size_bytes=path.stat().st_size, version=1, validated=True,
                metadata_json={"duration_seconds": 6.0, "width": 320, "height": 240},
            )
            session.add(asset)
            session.flush()
            job = ReviewJob(
                workspace_id="workspace-a", project_id=project_id, main_asset_id=asset.id,
                idempotency_key=f"intel-job-{suffix}", status="completed", cost_micros=0, check_results_json=CHECKS,
            )
            session.add(job)
            session.commit()
            return asset.id, job.id

    def test_library_refresh_search_and_ad_set_diversity(self) -> None:
        project = self.create_project("intel-project-000001")
        first_asset, _ = self._reviewed_video(project["id"], "lib-a")
        second_asset, _ = self._reviewed_video(project["id"], "lib-b")
        refreshed = self.client.post("/api/v1/library/refresh")
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertEqual(refreshed.json()["added"], 2)
        library = self.client.get("/api/v1/library").json()
        self.assertEqual(library["total"], 2)
        item = library["items"][0]
        self.assertTrue(item["has_fingerprint"])
        self.assertEqual(item["measured_tags"]["length"], ["under 10s"])
        self.assertEqual(item["measured_tags"]["speech"], ["voice or dialogue"])
        self.assertTrue(any(facet["dimension"] == "format" for facet in library["facets"]))
        filtered = self.client.get("/api/v1/library", params={"tags": "speech:no speech"}).json()
        self.assertEqual(filtered["total"], 0)
        # The other workspace sees nothing.
        self.assertEqual(self.other_client.get("/api/v1/library").json()["total"], 0)

        ids = [entry["id"] for entry in library["items"]]
        created = self.client.post("/api/v1/creative-sets", json={"name": "Launch set", "platform": "meta", "profile_ids": ids})
        self.assertEqual(created.status_code, 201, created.text)
        diversity = created.json()["diversity"]
        self.assertEqual(diversity["ad_count"], 2)
        self.assertEqual(diversity["distinct_ideas"], 1)  # same video twice: one idea
        self.assertEqual(diversity["look_alike_groups"][0], sorted(ids, key=ids.index))
        self.assertEqual(self.editor_client.post("/api/v1/creative-sets", json={"name": "x", "profile_ids": ids}).status_code, 403)
        bad = self.client.post("/api/v1/creative-sets", json={"name": "x", "profile_ids": ["00000000-0000-0000-0000-000000000000"]})
        self.assertEqual(bad.status_code, 422)
        listed = self.client.get("/api/v1/creative-sets").json()
        self.assertEqual(len(listed), 1)
        self.assertEqual(self.client.delete(f"/api/v1/creative-sets/{listed[0]['id']}").status_code, 204)
        actions = {entry["action"] for entry in self.client.get("/api/v1/audit-logs").json()["events"]}
        self.assertTrue({"library.refreshed", "ad_set.created", "ad_set.deleted"} <= actions, actions)

        answer = self.client.post("/api/v1/library/ask", json={"question": "Which ads have voice or dialogue?"}).json()
        self.assertEqual(answer["answered_by"], "filters")
        self.assertEqual(answer["matches"], 2)
        ai_answer = self.client.post("/api/v1/library/ask", json={"question": "What works?", "use_ai": True})
        self.assertEqual(ai_answer.status_code, 409)  # no Gemini key in tests
        self.assertEqual(ai_answer.json()["detail"]["code"], "GEMINI_NOT_CONFIGURED")
        self.assertEqual(self.editor_client.post("/api/v1/library/ask", json={"question": "What works?", "use_ai": True}).status_code, 403)

    def test_ai_tagging_is_costed_and_audited(self) -> None:
        project = self.create_project("intel-project-000002")
        self._reviewed_video(project["id"], "tag-a")
        self.client.post("/api/v1/library/refresh")
        item = self.client.get("/api/v1/library").json()["items"][0]

        class Provider:
            async def generate_structured(self, prompt, schema, images=()):
                from app.services.ai.costs import before_paid_call, record_paid_usage

                before_paid_call()
                record_paid_usage({"promptTokenCount": 1000, "candidatesTokenCount": 200})
                assert "untrusted" in prompt
                return {"tags": [{"dimension": "persona", "value": "Student"}, {"dimension": "hook_type", "value": "question"}]}

        with patch("app.services.intelligence.paid.ai_provider_unavailable_reason", return_value=None), \
             patch("app.services.intelligence.paid.get_ai_provider", return_value=Provider()):
            tagged = self.client.post(f"/api/v1/library/{item['id']}/ai-tags")
        self.assertEqual(tagged.status_code, 200, tagged.text)
        body = tagged.json()
        self.assertEqual(body["ai_tags"], {"persona": ["student"], "hook_type": ["question"]})
        self.assertEqual(body["ai_tags_status"], "complete")
        self.assertGreater(body["cost_micros"], 0)
        logs = self.client.get("/api/v1/audit-logs").json()["events"]
        self.assertTrue(any(entry["action"] == "library.ai_tagged" for entry in logs))

    def test_script_check_and_brand_kits(self) -> None:
        kit = self.client.post("/api/v1/brand-kits", json={
            "name": "Acme", "brand_names": ["Acme"], "colours": ["#ff0000", "0f0"], "required_disclaimers": ["T&C apply"],
            "banned_terms": ["cheap"], "allowed_claims": [], "tone_notes": "Warm and direct",
        })
        self.assertEqual(kit.status_code, 201, kit.text)
        kit_id = kit.json()["id"]
        self.assertEqual(kit.json()["colours"], ["#ff0000", "#00ff00"])
        self.assertEqual(self.client.post("/api/v1/brand-kits", json={"name": "x", "colours": ["red"]}).status_code, 422)
        self.assertEqual(self.editor_client.post("/api/v1/brand-kits", json={"name": "x"}).status_code, 403)

        result = self.client.post("/api/v1/script-check", json={
            "text": "VO: Acme sale starts today!\nVO: Not cheap, just good.\nSUPER: Shop now", "video_type": "meta_ad",
            "product_terms": ["sale"], "brand_kit_id": kit_id, "target_seconds": 10,
        })
        self.assertEqual(result.status_code, 200, result.text)
        checks = {item["check"] for item in result.json()["findings"] if item["severity"] != "pass"}
        self.assertIn("disclaimer", checks)
        self.assertIn("banned", checks)
        self.assertIsNone(result.json()["ai_notes"])
        ai = self.client.post("/api/v1/script-check", json={"text": "VO: Hi", "use_ai": True}).json()
        self.assertEqual(ai["ai_notes"]["status"], "not_run")

        project = self.create_project("intel-project-000003")
        _, job_id = self._reviewed_video(project["id"], "brand-a", copy=False)
        self.assertEqual(self.client.get(f"/api/v1/jobs/{job_id}/brand-compliance").status_code, 409)
        linked = self.client.put(f"/api/v1/projects/{project['id']}/brand-kit", json={"brand_kit_id": kit_id})
        self.assertEqual(linked.status_code, 200, linked.text)
        compliance = self.client.get(f"/api/v1/jobs/{job_id}/brand-compliance").json()
        rules = {rule["label"]: rule["status"] for rule in compliance["rules"]}
        self.assertEqual(rules["Brand name on screen"], "pass")
        self.assertEqual(rules["Brand name said"], "pass")
        self.assertEqual(rules["Disclaimer: T&C apply"], "fail")
        self.assertIn(rules["Brand colours"], {"pass", "fail"})
        self.assertEqual(self.client.delete(f"/api/v1/brand-kits/{kit_id}").status_code, 204)
        self.assertIsNone(self.client.get(f"/api/v1/projects/{project['id']}/brand-kit").json()["brand_kit"])

    def test_ad_links_sync_results_into_outcomes(self) -> None:
        project = self.create_project("intel-project-000004")
        asset_id, job_id = self._reviewed_video(project["id"], "link-a")
        payload = {"asset_id": asset_id, "platform": "meta", "external_id": "120200000001",
                   "account_id": "act_1", "client_id": "client-1", "consent": False}
        self.assertEqual(self.client.post(f"/api/v1/projects/{project['id']}/ad-links", json=payload).status_code, 422)
        payload["consent"] = True
        link = self.client.post(f"/api/v1/projects/{project['id']}/ad-links", json=payload)
        self.assertEqual(link.status_code, 201, link.text)
        self.assertEqual(self.client.post(f"/api/v1/projects/{project['id']}/ad-links", json=payload).status_code, 409)
        self.assertEqual(self.client.get("/api/v1/connections/status").json()["meta"]["configured"], False)
        failed = self.client.post(f"/api/v1/ad-links/{link.json()['id']}/sync")
        self.assertEqual(failed.status_code, 409)
        self.assertEqual(failed.json()["detail"]["code"], "META_NOT_CONFIGURED")

        metrics = [SyncedMetric("impressions", 20000, "count", "Meta field: impressions"),
                   SyncedMetric("thruplays", 3000, "count", "Meta field: thruplays"),
                   SyncedMetric("spend", 99.5, "INR", "Meta field: spend")]
        with patch("app.api.routes.intelligence.connectors.fetch_meta", return_value=metrics):
            synced = self.client.post(f"/api/v1/ad-links/{link.json()['id']}/sync")
        self.assertEqual(synced.status_code, 200, synced.text)
        self.assertEqual(synced.json()["metrics_saved"], 3)
        self.assertEqual(synced.json()["last_sync_status"], "ok")
        with SessionLocal() as session:
            records = session.query(OutcomeRecord).filter_by(asset_id=asset_id).all()
            self.assertEqual(len(records), 3)
            self.assertTrue(all(record.consent and record.job_id == job_id for record in records))
        self.client.post("/api/v1/library/refresh")
        item = next(entry for entry in self.client.get("/api/v1/library").json()["items"] if entry["asset_id"] == asset_id)
        self.assertEqual(item["results"]["score"], 0.15)
        links = self.client.get("/api/v1/connections/links").json()
        self.assertEqual(links[0]["project_name"], "Test review")

    def test_review_insights_labels_dataset_family_and_reprompts(self) -> None:
        project = self.create_project("intel-project-000005")
        asset_id, job_id = self._reviewed_video(project["id"], "insight-a")
        with SessionLocal() as session:
            finding = Finding(
                workspace_id="workspace-a", job_id=job_id, dedupe_key="intel-finding-1", code="VISUAL_HANDS",
                category="visual", severity="must_fix", title="Six fingers", description="The left hand has six fingers.",
                suggested_fix="Regenerate", confidence=0.9, ai_generated_shot=True,
                regeneration_prompt="Same shot, the hand has five fingers.",
            )
            session.add(finding)
            session.flush()
            session.add(EvidenceRecord(workspace_id="workspace-a", finding_id=finding.id, start_seconds=1.0,
                                       end_seconds=2.0, evidence_type="frame", evidence_class="B",
                                       quote_or_observation="hand"))
            session.commit()
            finding_id = finding.id
        insights = self.client.get(f"/api/v1/jobs/{job_id}/insights")
        self.assertEqual(insights.status_code, 200, insights.text)
        body = insights.json()
        self.assertEqual(body["winners"]["verdict"], "not_in_library")
        risk = [point["risk"] for point in body["risk_curve"]["seconds"]]
        self.assertEqual(len(risk), 6)
        self.assertGreater(risk[1], 0)  # the must-fix finding at 1–2s
        self.assertGreater(risk[2], 0)  # black frames at 2–3s
        self.assertEqual(body["ai_label"]["status"], "not_verified")  # AI content not marked yet

        self.client.post("/api/v1/library/refresh")
        again = self.client.get(f"/api/v1/jobs/{job_id}/insights").json()
        self.assertEqual(again["winners"]["verdict"], "not_enough_data")

        artifacts = self.client.get(f"/api/v1/jobs/{job_id}/artifact-check")
        self.assertEqual(artifacts.status_code, 200, artifacts.text)
        self.assertIn(artifacts.json()["flicker"]["status"], {"pass", "fail"})

        self.assertEqual(self.client.put(f"/api/v1/findings/{finding_id}/artifact-label", json={"category": "nonsense"}).status_code, 422)
        labelled = self.client.put(f"/api/v1/findings/{finding_id}/artifact-label", json={"category": "hands_fingers", "note": "left hand"})
        self.assertEqual(labelled.status_code, 200, labelled.text)
        self.assertEqual(labelled.json()["label"], "Hands or fingers")
        labels = self.client.get(f"/api/v1/jobs/{job_id}/artifact-labels").json()["labels"]
        self.assertEqual(labels[finding_id]["category"], "hands_fingers")
        export = self.client.get("/api/v1/artifact-dataset/export.jsonl")
        self.assertEqual(export.status_code, 200)
        self.assertIn('"hands_fingers"', export.text)
        self.assertEqual(self.editor_client.get("/api/v1/artifact-dataset/export.jsonl").status_code, 403)

        pack = self.client.get(f"/api/v1/jobs/{job_id}/reprompt-pack").json()
        self.assertEqual(len(pack["shots"]), 1)
        self.assertEqual(pack["shots"][0]["start_seconds"], 1.0)
        text = self.client.get(f"/api/v1/jobs/{job_id}/reprompt-pack", params={"format": "text"})
        self.assertIn("five fingers", text.text)
        unsent = self.client.post(f"/api/v1/jobs/{job_id}/reprompt-pack/send")
        self.assertEqual(unsent.json()["detail"]["code"], "GENERATION_WEBHOOK_NOT_CONFIGURED")

        cut_asset, _ = self._reviewed_video(project["id"], "insight-cut")
        family = self.client.post(f"/api/v1/projects/{project['id']}/version-families", json={
            "name": "Summer campaign", "master_asset_id": asset_id,
            "members": [{"asset_id": asset_id, "role": "master"},
                        {"asset_id": cut_asset, "role": "cutdown", "target_seconds": 6, "aspect": "16:9"}],
        })
        self.assertEqual(family.status_code, 201, family.text)
        members = family.json()["members"]
        cut_checks = {row["check"]: row["status"] for row in members[1]["checks"]}
        self.assertEqual(cut_checks["Length"], "pass")
        self.assertEqual(cut_checks["Format"], "fail")  # 320x240 is 4:3, not 16:9
        self.assertEqual(cut_checks["End card"], "pass")
        missing_master = self.client.post(f"/api/v1/projects/{project['id']}/version-families", json={
            "name": "x", "master_asset_id": asset_id, "members": [{"asset_id": cut_asset, "role": "cutdown"}],
        })
        self.assertEqual(missing_master.status_code, 422)
        self.assertEqual(len(self.client.get(f"/api/v1/projects/{project['id']}/version-families").json()), 1)

    def test_competitor_ads_live_in_a_hidden_project(self) -> None:
        project_id = self.client.post("/api/v1/library/competitor-ads/project").json()["project_id"]
        self.assertEqual(self.client.post("/api/v1/library/competitor-ads/project").json()["project_id"], project_id)
        visible = [project["id"] for project in self.client.get("/api/v1/projects").json()]
        self.assertNotIn(project_id, visible)
        with self.video_path.open("rb") as handle:
            uploaded = self.client.post(
                f"/api/v1/projects/{project_id}/assets",
                headers={"Idempotency-Key": "competitor-upload-0001"},
                data={"category": "main_video"},
                files={"upload": ("rival.mp4", handle, "video/mp4")},
            )
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        asset_id = uploaded.json()["id"]
        payload = {"asset_id": asset_id, "brand": "Rival", "source_url": "https://example.test/ad", "video_type": "meta_ad"}
        self.assertEqual(self.client.post("/api/v1/library/competitor-ads", json=payload).status_code, 422)  # not validated
        self.assertEqual(self.client.post(f"/api/v1/assets/{asset_id}/validate-video").status_code, 200)
        self.assertEqual(self.client.post("/api/v1/library/competitor-ads", json={**payload, "source_url": "http://x"}).status_code, 422)
        added = self.client.post("/api/v1/library/competitor-ads", json=payload)
        self.assertEqual(added.status_code, 201, added.text)
        self.assertEqual(added.json()["source"], "competitor")
        self.assertTrue(added.json()["has_fingerprint"])
        competitors = self.client.get("/api/v1/library", params={"source": "competitor"}).json()
        self.assertEqual(competitors["total"], 1)
        self.assertEqual(self.client.delete(f"/api/v1/library/{added.json()['id']}").status_code, 204)
        with SessionLocal() as session:
            self.assertIsNone(session.get(Asset, asset_id))
            self.assertEqual(session.query(CreativeProfile).count(), 0)


if __name__ == "__main__":
    unittest.main()
