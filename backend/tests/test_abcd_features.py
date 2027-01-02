import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.core.config import Settings
from app.services.ai.abcd_features import (
    ALL_FEATURES,
    SHORTS_FEATURES,
    UNIVERSAL_FEATURES,
    checklist_summary,
    features_for_format,
    measured_feature_results,
    merge_ai_feature_results,
)
from app.services.ai.providers import YouTubeABCDResponse
from app.services.ai.youtube_abcd import (
    _validate_model_evidence,
    build_youtube_abcd_prompt,
    resolve_youtube_format,
    run_youtube_abcd_review,
)
from app.services.media.ffmpeg import TimestampedFrame


def _measure(format_id="in_stream_skippable", **overrides):
    values = {
        "media_metadata": {"width": 1080, "height": 1920, "has_audio": True},
        "integrated_loudness_lufs": -15.0,
        "ocr_blocks": [{"timestamp_seconds": 1.0, "text": "Acme sale today"}],
        "ocr_complete": True,
        "speech_segments": [{"start_seconds": 0.5, "end_seconds": 2.0, "text": "Acme sale today only"}],
        "speech_complete": True,
        "brand_names": ["Acme"],
    }
    values.update(overrides)
    return measured_feature_results(format_id, **values)


class ChecklistDefinitionTests(unittest.TestCase):
    def test_checklist_has_11_universal_and_18_shorts_features(self) -> None:
        self.assertEqual(len(UNIVERSAL_FEATURES), 11)
        self.assertEqual(len(SHORTS_FEATURES), 18)
        self.assertEqual(len(ALL_FEATURES), 29)
        self.assertEqual(len(features_for_format("in_stream_skippable")), 11)
        self.assertEqual(len(features_for_format("shorts")), 29)
        self.assertEqual(len(features_for_format(None)), 11)

    def test_prompt_lists_only_ai_answered_features_for_the_format(self) -> None:
        project = SimpleNamespace(objective="sales", audience="adults", platform_placement="Shorts")
        prompt = build_youtube_abcd_prompt(project, resolve_youtube_format("Shorts"), [0.5], [], [])
        self.assertIn("c_humor", prompt)
        self.assertIn("a_heartbeat_story_arc", prompt)
        self.assertNotIn('"a_has_audio"', prompt)  # measured only, never asked of the AI
        self.assertNotIn('"shorts_video_format"', prompt)
        self.assertIn('"b_brand_visualized_in_first_5_sec"', prompt)  # AI may confirm a logo
        skippable = build_youtube_abcd_prompt(
            project, resolve_youtube_format("In-stream skippable"), [0.5], [], []
        )
        self.assertNotIn("c_humor", skippable)


class MeasuredFeatureTests(unittest.TestCase):
    def test_measured_features_pass_with_complete_evidence(self) -> None:
        results = _measure()
        for feature_id in (
            "a_has_audio",
            "a_has_supers",
            "a_supers_w_audio",
            "b_brand_visualized_in_first_5_sec",
            "b_brand_mention",
        ):
            self.assertEqual(results[feature_id]["status"], "pass", feature_id)
        self.assertNotIn("shorts_video_format", results)

    def test_missing_evidence_is_not_verified_never_fail(self) -> None:
        results = _measure(
            ocr_blocks=[],
            ocr_complete=False,
            speech_segments=[],
            speech_complete=False,
            integrated_loudness_lufs=None,
            media_metadata={},
        )
        for item in results.values():
            self.assertEqual(item["status"], "not_verified", item["feature_id"])

    def test_measured_failures_need_complete_evidence(self) -> None:
        results = _measure(
            ocr_blocks=[{"timestamp_seconds": 1.0, "text": "", "ocr_empty_frame": True}],
            speech_segments=[],
            media_metadata={"has_audio": False},
            integrated_loudness_lufs=None,
        )
        self.assertEqual(results["a_has_audio"]["status"], "fail")
        self.assertEqual(results["a_has_supers"]["status"], "fail")
        self.assertEqual(results["b_brand_mention"]["status"], "fail")
        # A logo without text can't be seen by OCR, so this stays open for the AI.
        self.assertEqual(results["b_brand_visualized_in_first_5_sec"]["status"], "not_verified")

    def test_silent_track_fails_has_sound(self) -> None:
        results = _measure(speech_segments=[], integrated_loudness_lufs=-70.0)
        self.assertEqual(results["a_has_audio"]["status"], "fail")

    def test_brand_said_in_hindi_script_counts_as_heard(self) -> None:
        results = _measure(
            brand_names=["Parul University"],
            speech_segments=[{"start_seconds": 1.0, "end_seconds": 3.0, "text": "पारुल यूनिवर्सिटी में एडमिशन लो"}],
        )
        self.assertEqual(results["b_brand_mention"]["status"], "pass")

    def test_shorts_vertical_format_is_measured(self) -> None:
        self.assertEqual(_measure("shorts")["shorts_video_format"]["status"], "pass")
        wide = _measure("shorts", media_metadata={"width": 1920, "height": 1080, "has_audio": True})
        self.assertEqual(wide["shorts_video_format"]["status"], "fail")


class MergeTests(unittest.TestCase):
    def test_ai_can_answer_a_measured_item_the_measurement_left_open(self) -> None:
        measured = _measure(ocr_blocks=[], ocr_complete=True)
        self.assertEqual(measured["b_brand_visualized_in_first_5_sec"]["status"], "not_verified")
        merged = merge_ai_feature_results(
            "in_stream_skippable",
            measured,
            [{"feature_id": "b_brand_visualized_in_first_5_sec", "status": "pass", "observation": "Logo at 0.5s.", "evidence_frame_seconds": 0.5}],
            unavailable_reason=None,
        )
        by_id = {item["feature_id"]: item for item in merged}
        self.assertEqual(by_id["b_brand_visualized_in_first_5_sec"]["status"], "pass")
        self.assertEqual(by_id["b_brand_visualized_in_first_5_sec"]["evidence_seconds"], 0.5)
        self.assertEqual(by_id["b_brand_visualized_in_first_5_sec"]["method"], "ai")
        self.assertEqual(by_id["a_has_audio"]["method"], "measured")

    def test_measured_answers_win_and_ai_fills_the_rest(self) -> None:
        measured = _measure()
        ai_items = [
            {"feature_id": "a_has_audio", "status": "fail", "observation": "AI says silent."},
            {"feature_id": "c_people_overall", "status": "pass", "observation": "A person speaks.", "evidence_frame_seconds": 2.5},
            {"feature_id": "unknown_feature", "status": "pass", "observation": "ignored"},
        ]
        merged = merge_ai_feature_results("in_stream_skippable", measured, ai_items, unavailable_reason=None)
        by_id = {item["feature_id"]: item for item in merged}
        self.assertEqual([item["feature_id"] for item in merged], [f.feature_id for f in UNIVERSAL_FEATURES])
        self.assertEqual(by_id["a_has_audio"]["status"], "pass")
        self.assertEqual(by_id["c_people_overall"]["status"], "pass")
        self.assertEqual(by_id["c_people_overall"]["evidence_seconds"], 2.5)
        self.assertEqual(by_id["c_casual_language"]["status"], "not_verified")

    def test_summary_hides_share_until_most_of_checklist_is_answered(self) -> None:
        merged = merge_ai_feature_results("in_stream_skippable", _measure(), [], unavailable_reason="no key")
        summary = checklist_summary(merged)
        self.assertEqual(summary["total"], 11)
        self.assertEqual(summary["met"], 5)
        self.assertIsNone(summary["met_share"])
        answered = [dict(item, status="pass") for item in merged[:9]] + [dict(item, status="fail") for item in merged[9:]]
        self.assertEqual(checklist_summary(answered)["met_share"], round(9 / 11, 3))


class ChecklistInReviewTests(unittest.TestCase):
    def _run(self, model_features, placement="Shorts"):
        project = SimpleNamespace(
            platform_placement=placement,
            creative_brief="Brand: Acme",
            objective="sales",
            audience="adults",
            language="English",
        )
        job = SimpleNamespace(workspace_id="workspace-a", rubric_version=1)
        ocr = {"status": "complete", "measured_values": {"text_blocks": [{"timestamp_seconds": 2.0, "text": "Acme"}]}}
        transcript = {"status": "complete", "measured_values": {"segments": [{"start_seconds": 3.0, "end_seconds": 4.0, "text": "Acme"}]}}
        model_checks = {
            letter: {
                "dimension": letter,
                "label": label,
                "status": "pass",
                "message": "ok",
                "timestamp_seconds": 0.5,
                "evidence_frame_seconds": 0.5,
                "evidence_class": "B",
            }
            for letter, label in (("A", "Attract"), ("C", "Connect"), ("D", "Direct"))
        }
        with patch("app.services.ai.youtube_abcd.ai_provider_unavailable_reason", return_value=None), \
             patch("app.services.ai.youtube_abcd.cost_block_reason", return_value=None), \
             patch("app.services.ai.youtube_abcd._run_model_checks", AsyncMock(return_value=(model_checks, model_features))):
            return asyncio.run(
                run_youtube_abcd_review(
                    video_path=Path("unused.mp4"),
                    duration_seconds=10,
                    project=project,
                    job=job,
                    ocr_check=ocr,
                    transcript_check=transcript,
                    session=None,
                    settings=Settings(ai_provider="gemini", gemini_api_key="k"),
                    media_metadata={"width": 1080, "height": 1920, "has_audio": True},
                    integrated_loudness_lufs=-14.0,
                )
            )

    def test_review_returns_full_shorts_checklist(self) -> None:
        result = self._run([
            {"feature_id": "c_humor", "status": "fail", "observation": "No joke.", "evidence_frame_seconds": None},
        ])
        values = result["measured_values"]
        self.assertEqual(len(values["features"]), 29)
        by_id = {item["feature_id"]: item for item in values["features"]}
        self.assertEqual(by_id["c_humor"]["status"], "fail")
        self.assertEqual(by_id["shorts_video_format"]["status"], "pass")
        self.assertEqual(by_id["b_brand_mention"]["status"], "pass")
        self.assertEqual(values["feature_summary"]["total"], 29)
        self.assertIn("Apache-2.0", values["feature_source"])

    def test_without_ai_the_checklist_keeps_measured_answers(self) -> None:
        project = SimpleNamespace(platform_placement="In-stream skippable", creative_brief="Brand: Acme")
        job = SimpleNamespace(workspace_id="workspace-a", rubric_version=1)
        result = asyncio.run(
            run_youtube_abcd_review(
                video_path=Path("unused.mp4"),
                duration_seconds=10,
                project=project,
                job=job,
                ocr_check={"status": "complete", "measured_values": {"text_blocks": [{"timestamp_seconds": 2.0, "text": "Acme"}]}},
                transcript_check={"status": "complete", "measured_values": {"segments": [{"start_seconds": 3.0, "text": "Acme"}]}},
                session=None,
                settings=Settings(ai_provider="gemini", gemini_api_key=""),
            )
        )
        by_id = {item["feature_id"]: item for item in result["measured_values"]["features"]}
        self.assertEqual(by_id["b_brand_mention"]["status"], "pass")
        self.assertEqual(by_id["c_people_overall"]["status"], "not_verified")
        self.assertIn("Gemini", by_id["c_people_overall"]["message"])

    def test_checklist_evidence_must_be_a_supplied_frame(self) -> None:
        base = {
            "checks": [
                {"dimension": d, "status": "pass", "timestamp_seconds": 2.0, "evidence_frame_seconds": 2.0, "observation": "seen"}
                for d in ("attract", "connect", "direct")
            ],
            "features": [{"feature_id": "c_people_overall", "status": "pass", "evidence_frame_seconds": 2.0, "observation": "seen"}],
        }
        frames = [TimestampedFrame(2.0, Path("frame.jpg"))]
        _validate_model_evidence(YouTubeABCDResponse.model_validate(base), frames, 10.0)
        base["features"][0]["evidence_frame_seconds"] = 7.0
        from app.services.ai.providers import AIProviderInvalidResponse

        with self.assertRaises(AIProviderInvalidResponse):
            _validate_model_evidence(YouTubeABCDResponse.model_validate(base), frames, 10.0)


if __name__ == "__main__":
    unittest.main()
