import hashlib
import hmac
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import numpy as np

from app.core.config import Settings
from app.services.intelligence import connectors
from app.services.intelligence.artifacts import (
    ai_label_visibility,
    detect_changing_text,
    detect_flicker,
    has_ai_label,
)
from app.services.intelligence.brand import brand_compliance, colour_presence, normalise_hex
from app.services.intelligence.diversity import set_diversity
from app.services.intelligence.fingerprint import frame_signature, sample_times, visual_similarity
from app.services.intelligence.library import parse_question
from app.services.intelligence.reprompts import RepromptError, pack_as_text, send_pack
from app.services.intelligence.results import derived_rates, result_summary, retention_points
from app.services.intelligence.risk_curve import risk_curve
from app.services.intelligence.script_check import check_script, parse_script
from app.services.intelligence.tags import clean_ai_tags, format_label, measured_tags, pace_label
from app.services.intelligence.version_family import member_checks
from app.services.intelligence.winners import MIN_SCORED_ADS, winners_verdict


def _frame(seed: int, *, stripes: bool = False) -> np.ndarray:
    rng = np.random.default_rng(seed)
    if stripes:
        frame = np.zeros((16, 18, 3), dtype=np.uint8)
        frame[:, ::2] = 255
        return frame
    return rng.integers(0, 256, size=(16, 18, 3), dtype=np.uint8)


def _fingerprint(*frames: np.ndarray) -> dict:
    return {"version": 1, "frames": [{"seconds": float(i), **frame_signature(f)} for i, f in enumerate(frames)]}


def _profile(pid: str, fingerprint=None, ai=None, measured=None, brand="Acme", source="internal", asset=None):
    return SimpleNamespace(
        id=pid, asset_id=asset or f"asset-{pid}", fingerprint_json=fingerprint, ai_tags_json=ai or {},
        measured_tags_json=measured or {}, brand=brand, source=source, video_type="meta_ad",
    )


def _record(asset_id: str, name: str, value, *, days_ago: int = 0, account="acct"):
    return SimpleNamespace(
        asset_id=asset_id, metric_name=name, platform_account=account,
        value_json=value if isinstance(value, dict) else {"value": value},
        observed_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
    )


class FingerprintTests(unittest.TestCase):
    def test_sample_times_cover_the_video(self) -> None:
        times = sample_times(20)
        self.assertEqual(len(times), 9)
        self.assertEqual(times[0], 0.5)
        self.assertLess(max(times), 20)
        with self.assertRaises(Exception):
            sample_times(0)

    def test_same_frames_match_and_different_frames_do_not(self) -> None:
        a = _fingerprint(_frame(1), _frame(2), _frame(3))
        b = _fingerprint(_frame(1), _frame(2), _frame(3))
        c = _fingerprint(_frame(7, stripes=True), _frame(8, stripes=True))
        self.assertEqual(visual_similarity(a, b), 1.0)
        self.assertLess(visual_similarity(a, c), 0.6)
        self.assertIsNone(visual_similarity(a, None))

    def test_blank_frames_do_not_make_unrelated_videos_match(self) -> None:
        black = np.zeros((16, 18, 3), dtype=np.uint8)
        a = _fingerprint(black, _frame(1))
        b = _fingerprint(black, _frame(9, stripes=True))
        self.assertLess(visual_similarity(a, b), 0.6)


class TagTests(unittest.TestCase):
    def test_measured_tags_from_review_checks(self) -> None:
        checks = [
            {"check_id": "metadata", "status": "complete", "measured_values": {"duration_seconds": 14.0, "width": 1080, "height": 1920, "has_audio": True}},
            {"check_id": "motion_cut_rhythm", "status": "complete", "measured_values": {"cut_rate_per_minute": 24.0}},
            {"check_id": "speech_transcription", "status": "complete", "measured_values": {"segments": [{"text": "Hello"}]}},
            {"check_id": "on_screen_text", "status": "complete", "measured_values": {"text_blocks": []}},
            {"check_id": "loudness", "status": "complete", "measured_values": {"integrated_loudness_lufs": -14.0}},
        ]
        tags, duration, aspect = measured_tags(checks)
        self.assertEqual(tags["format"], ["9:16 vertical"])
        self.assertEqual(tags["length"], ["10–20s"])
        self.assertEqual(tags["pace"], ["fast (20–40 cuts a minute)"])
        self.assertEqual(tags["speech"], ["voice or dialogue"])
        self.assertEqual(tags["on_screen_text"], ["no on-screen text"])
        self.assertEqual(tags["sound"], ["has sound"])
        self.assertEqual(duration, 14.0)
        self.assertAlmostEqual(aspect, 0.5625)

    def test_format_and_pace_labels(self) -> None:
        self.assertEqual(format_label(1920, 1080), "16:9 landscape")
        self.assertEqual(format_label(1080, 1350), "4:5 portrait")
        self.assertEqual(pace_label(3), "slow (under 6 cuts a minute)")
        self.assertIsNone(format_label(None, None))

    def test_ai_tags_are_cleaned_and_limited(self) -> None:
        tags = clean_ai_tags({"tags": [
            {"dimension": "hook_type", "value": "  Question  "},
            {"dimension": "hook_type", "value": "question"},
            {"dimension": "hook_type", "value": "bold claim"},
            {"dimension": "hook_type", "value": "third"},
            {"dimension": "made_up", "value": "x"},
            {"dimension": "persona", "value": 5},
        ]})
        self.assertEqual(tags, {"hook_type": ["question", "bold claim"]})


class DiversityTests(unittest.TestCase):
    def test_look_alikes_are_grouped_and_variety_gaps_named(self) -> None:
        same = _fingerprint(_frame(1), _frame(2))
        other = _fingerprint(_frame(5, stripes=True), _frame(6))
        ai = {"persona": ["student"], "hook_type": ["question"], "setting": ["campus"]}
        profiles = [
            _profile("a", same, ai), _profile("b", same, ai), _profile("c", same, ai),
            _profile("d", other, {"persona": ["student"], "hook_type": ["offer first"], "setting": ["home"]}),
        ]
        result = set_diversity(profiles)
        self.assertEqual(result["ad_count"], 4)
        self.assertEqual(result["distinct_ideas"], 2)
        self.assertEqual(result["look_alike_groups"], [["a", "b", "c"]])
        self.assertEqual(result["rating"], "medium")
        persona = next(row for row in result["variety"] if row["dimension"] == "persona")
        self.assertTrue(persona["same_everywhere"])
        self.assertIn("All 4 ads", persona["suggestion"])

    def test_missing_data_is_reported_not_guessed(self) -> None:
        result = set_diversity([_profile("a"), _profile("b")])
        self.assertEqual(result["distinct_ideas"], 2)
        self.assertEqual(len(result["warnings"]), 2)
        self.assertEqual(result["pairs"][0]["basis"], "not compared")


class ResultsTests(unittest.TestCase):
    def test_rates_and_score_need_enough_volume(self) -> None:
        records = [
            _record("x", "impressions", 10000), _record("x", "video_3s_views", 3000),
            _record("x", "thruplays", 900), _record("x", "link_clicks", 120),
        ]
        summary = result_summary(records)
        self.assertEqual(summary["rates"]["hook_rate"], 0.3)
        self.assertEqual(summary["rates"]["hold_rate"], 0.3)
        self.assertEqual(summary["score"], 0.09)
        self.assertEqual(summary["score_key"], "thruplay_rate")
        small = result_summary([_record("y", "impressions", 200), _record("y", "thruplays", 50)])
        self.assertIsNone(small["score"])
        self.assertIn("Too few impressions", small["reason"])
        self.assertFalse(result_summary([])["has_results"])

    def test_latest_value_wins(self) -> None:
        records = [_record("x", "impressions", 100, days_ago=3), _record("x", "impressions", 5000, days_ago=0)]
        self.assertEqual(result_summary(records)["metrics"]["impressions"], 5000)

    def test_retention_from_youtube_curve_or_meta_counts(self) -> None:
        curve = [_record("x", "retention_curve", {"points": [[0.0, 1.0], [0.5, 0.6], [1.0, 0.3], [2, 9]]})]
        points = retention_points(curve, 20.0)
        self.assertEqual(points, [{"seconds": 0.0, "share": 1.0}, {"seconds": 10.0, "share": 0.6}, {"seconds": 20.0, "share": 0.3}])
        meta = [_record("x", "impressions", 1000), _record("x", "video_3s_views", 400), _record("x", "video_50_percent_views", 100)]
        self.assertEqual(retention_points(meta, 30.0), [{"seconds": 3.0, "share": 0.4}, {"seconds": 15.0, "share": 0.1}])
        self.assertEqual(derived_rates({"average_percentage_viewed": 45.0})["average_percentage_viewed"], 0.45)


class WinnersTests(unittest.TestCase):
    def _library(self, count: int):
        winner_look = _fingerprint(_frame(1), _frame(2))
        loser_look = _fingerprint(_frame(5, stripes=True), _frame(6, stripes=True))
        profiles, records = [], {}
        for index in range(count):
            good = index < count // 2
            profile = _profile(
                f"p{index}", winner_look if good else loser_look,
                {"hook_type": ["question" if good else "logo first"]},
            )
            profiles.append(profile)
            thruplays = 900 - index * 40
            records[profile.asset_id] = [_record(profile.asset_id, "impressions", 10000), _record(profile.asset_id, "thruplays", thruplays)]
        return profiles, records, winner_look, loser_look

    def test_not_enough_data_below_minimum(self) -> None:
        profiles, records, look, _ = self._library(MIN_SCORED_ADS - 2)
        result = winners_verdict(_profile("new", look), profiles, records)
        self.assertEqual(result["verdict"], "not_enough_data")
        self.assertIn("at least 8", result["reasons"][0])

    def test_resembling_winners_runs_and_resembling_losers_holds(self) -> None:
        profiles, records, winner_look, loser_look = self._library(12)
        run = winners_verdict(_profile("new", winner_look, {"hook_type": ["question"]}), profiles, records)
        self.assertEqual(run["verdict"], "run")
        self.assertEqual(run["confidence"], "low")
        self.assertTrue(run["nearest_winners"])
        self.assertTrue(any("question" in reason for reason in run["reasons"]))
        hold = winners_verdict(_profile("new2", loser_look, {"hook_type": ["logo first"]}), profiles, records)
        self.assertEqual(hold["verdict"], "hold")
        blocked = winners_verdict(_profile("new3", winner_look), profiles, records, open_must_fix=2)
        self.assertEqual(blocked["verdict"], "hold")

    def test_competitors_and_other_brands_are_not_compared(self) -> None:
        profiles, records, look, _ = self._library(12)
        for profile in profiles:
            profile.brand = "Other"
        result = winners_verdict(_profile("new", look), profiles, records)
        self.assertEqual(result["verdict"], "not_enough_data")


class ScriptCheckTests(unittest.TestCase):
    def test_direct_hinglish_script_passes_core_checks(self) -> None:
        script = (
            "[0-3s] VO: MBA admissions open at Parul University!\n"
            "[3-8s] VO: Scholarships available hain.\n"
            "SUPER: Apply now\n"
            "[8-12s] VO: Abhi apply karo."
        )
        result = check_script(script, video_type="meta_ad", language="Hinglish",
                              brand_names=["Parul University"], product_terms=["MBA"], target_seconds=12)
        severities = {item["check"]: item["severity"] for item in result["findings"]}
        self.assertEqual(severities["hook"], "pass")
        self.assertEqual(severities["brand"], "pass")
        self.assertEqual(severities["length"], "pass")
        self.assertTrue(result["timed_by_script"])
        self.assertEqual(result["counts"]["must_fix"], 0)

    def test_story_script_without_brand_or_hook_is_flagged(self) -> None:
        script = "Once upon a time, Ravi had a dream.\nYears later he found it.\nVisit our website."
        result = check_script(script, video_type="meta_ad", brand_names=["Parul"], product_terms=["MBA"])
        titles = [item["title"] for item in result["findings"]]
        self.assertIn("The first 4 seconds do not say what the ad is about", titles)
        self.assertIn("Reads like a story", titles)
        self.assertIn("The brand is never named", titles)

    def test_claims_disclaimers_and_banned_terms(self) -> None:
        script = "VO: Acme is the No. 1 coaching brand with 100% results.\nVO: Call now."
        result = check_script(script, video_type="meta_ad", brand_names=["Acme"],
                              required_disclaimers=["T&C apply"], banned_terms=["coaching"])
        checks = [item["check"] for item in result["findings"] if item["severity"] != "pass"]
        self.assertIn("claims", checks)
        self.assertIn("disclaimer", checks)
        self.assertIn("banned", checks)
        allowed = check_script(script, video_type="meta_ad", brand_names=["Acme"], allowed_claims=["no. 1 coaching brand"])
        self.assertNotIn("claims", [item["check"] for item in allowed["findings"]])

    def test_timing_is_estimated_without_timestamps(self) -> None:
        parsed = parse_script("VO: " + " ".join(["word"] * 25) + "\nSUPER: Logo", "English")
        self.assertFalse(parsed.timed_by_script)
        self.assertAlmostEqual(parsed.lines[0].end, 10.0)
        self.assertEqual(parsed.lines[1].kind, "on_screen")


class BrandTests(unittest.TestCase):
    def test_hex_colours_and_presence(self) -> None:
        self.assertEqual(normalise_hex("e30613"), "#e30613")
        self.assertEqual(normalise_hex("#FFF"), "#ffffff")
        self.assertIsNone(normalise_hex("red"))
        red = np.zeros((36, 64, 3)); red[..., 0] = 227; red[..., 1] = 6; red[..., 2] = 19
        rows = colour_presence([red, np.zeros((36, 64, 3))], ["#e30613"])
        self.assertEqual(rows[0]["frames_with_colour"], 1)

    def test_rules_from_text_and_speech(self) -> None:
        kit = SimpleNamespace(
            id="kit", name="Acme", brand_names_json=["Acme"], colours_json=[], required_disclaimers_json=["T&C apply"],
            banned_terms_json=["cheap"], allowed_claims_json=[], tone_notes="Warm",
        )
        checks = [
            {"check_id": "on_screen_text", "status": "complete", "measured_values": {"text_blocks": [{"text": "ACME sale"}, {"text": "Best price guaranteed"}]}},
            {"check_id": "speech_transcription", "status": "complete", "measured_values": {"segments": [{"text": "Not cheap, just good"}]}},
        ]
        result = brand_compliance(kit, checks, video_path=None, duration=None)
        by_rule = {item["label"]: item["status"] for item in result["rules"]}
        self.assertEqual(by_rule["Brand name on screen"], "pass")
        self.assertEqual(by_rule["Brand name said"], "fail")
        self.assertEqual(by_rule["Disclaimer: T&C apply"], "fail")
        self.assertEqual(by_rule["Banned: cheap"], "fail")
        self.assertEqual(by_rule["Claims not on the approved list"], "fail")
        self.assertEqual(result["passed"], 1)


class ArtifactTests(unittest.TestCase):
    def test_flicker_inside_a_shot_but_not_across_cuts(self) -> None:
        steady = [(i / 25, 100.0) for i in range(50)]
        flicker = [(2 + i / 25, 100.0 + (10 if i % 2 else -10)) for i in range(25)]
        series = steady + flicker
        found = detect_flicker(series)
        self.assertEqual(len(found), 1)
        self.assertGreaterEqual(found[0]["start_seconds"], 2.0)
        self.assertEqual(detect_flicker(steady), [])
        cuts = [2 + i / 25 for i in range(25)]
        self.assertEqual(detect_flicker(series, cuts), [])

    def test_text_that_changes_in_the_same_place(self) -> None:
        def block(t, text, left=10):
            return {"timestamp_seconds": t, "text": text, "frame_width_px": 100, "frame_height_px": 100,
                    "bounding_box_px": {"left": left, "top": 10, "right": left + 50, "bottom": 20}}
        changing = detect_changing_text([block(1.0, "SUMMER SALE"), block(2.0, "SUMNER SAIE")])
        self.assertEqual(len(changing), 1)
        self.assertEqual(detect_changing_text([block(1.0, "SUMMER SALE"), block(2.0, "SUMMER SALE")]), [])
        self.assertEqual(detect_changing_text([block(1.0, "SUMMER SALE"), block(2.0, "SUMNER SAIE")], cut_times=[1.5]), [])

    def test_ai_label_visibility(self) -> None:
        self.assertTrue(has_ai_label("AI-generated content"))
        self.assertTrue(has_ai_label("Made with AI"))
        self.assertFalse(has_ai_label("Admissions open"))
        checks = [
            {"check_id": "scene_detection", "status": "complete", "measured_values": {"sampled_timestamps_seconds": [0.5, 5.0, 9.5]}},
            {"check_id": "on_screen_text", "status": "complete", "measured_values": {"text_blocks": [
                {"timestamp_seconds": 0.5, "text": "AI generated"}, {"timestamp_seconds": 5.0, "text": "AI generated"},
                {"timestamp_seconds": 9.5, "text": "Apply now"},
            ]}},
        ]
        failed = ai_label_visibility(checks, territory="India", ai_content_status="present")
        self.assertEqual(failed["status"], "fail")
        self.assertIn("9.5s", failed["message"])
        checks[1]["measured_values"]["text_blocks"].append({"timestamp_seconds": 9.5, "text": "AI-generated"})
        self.assertEqual(ai_label_visibility(checks, territory="India", ai_content_status="present")["status"], "pass")
        self.assertEqual(ai_label_visibility(checks, territory="United States", ai_content_status="present")["status"], "not_applicable")
        self.assertEqual(ai_label_visibility(checks, territory="India", ai_content_status="not_checked")["status"], "not_verified")
        self.assertEqual(ai_label_visibility(checks, territory="India", ai_content_status="none")["status"], "not_applicable")


class RiskCurveTests(unittest.TestCase):
    def test_risk_from_faults_notes_and_findings(self) -> None:
        checks = [
            {"check_id": "black_frames", "measured_values": {"intervals": [{"start_seconds": 4.0, "end_seconds": 5.5}]}},
            {"check_id": "attention_risk", "measured_values": {"notes": [
                {"dimension": "hook_timing", "assessment": "attention_risk", "start_seconds": 0, "end_seconds": 3},
                {"dimension": "payoff", "assessment": "potential_strength", "start_seconds": 8, "end_seconds": 9},
            ]}},
        ]
        findings = [
            {"severity": "must_fix", "title": "Wrong logo", "decision": None, "start_seconds": 7.0, "end_seconds": 8.0},
            {"severity": "must_fix", "title": "Rejected", "decision": "rejected", "start_seconds": 9.0, "end_seconds": 9.5},
            {"severity": "should_fix", "title": "Loudness", "decision": None, "start_seconds": 0, "end_seconds": 10},
        ]
        curve = risk_curve(10.0, checks, findings, [{"seconds": 3, "share": 0.4}])
        risk = [point["risk"] for point in curve["seconds"]]
        self.assertEqual(len(risk), 10)
        self.assertEqual(risk[0], 1.0)
        self.assertEqual(risk[4], 1.5)
        self.assertEqual(risk[7], 1.0)
        self.assertEqual(risk[9], 0.0)
        self.assertEqual(curve["retention"], [{"seconds": 3, "share": 0.4}])
        self.assertEqual(risk_curve(None, [], [])["status"], "not_verified")


class VersionFamilyTests(unittest.TestCase):
    def test_cutdown_checks(self) -> None:
        checks = [
            {"check_id": "on_screen_text", "status": "complete", "measured_values": {"text_blocks": [{"timestamp_seconds": 14.0, "text": "Acme - Shop now"}]}},
            {"check_id": "speech_transcription", "status": "complete", "measured_values": {"segments": [{"text": "Try Acme"}]}},
            {"check_id": "loudness", "status": "complete", "measured_values": {"integrated_loudness_lufs": -17.5}},
        ]
        rows = member_checks(
            {"role": "cutdown", "target_seconds": 15, "aspect": "9:16"},
            metadata={"duration_seconds": 15.2, "width": 1080, "height": 1920},
            check_results=checks, fingerprint=None, master_fingerprint=None, master_loudness=-14.0,
            brand_names=["Acme"], disclaimers=["T&C apply"],
        )
        by_check = {row["check"]: row["status"] for row in rows}
        self.assertEqual(by_check["Format"], "pass")
        self.assertEqual(by_check["Length"], "pass")
        self.assertEqual(by_check["Brand"], "pass")
        self.assertEqual(by_check["End card"], "pass")
        self.assertEqual(by_check["Disclaimer: T&C apply"], "fail")
        self.assertEqual(by_check["Loudness"], "fail")
        self.assertEqual(by_check["Look"], "not_verified")
        unreviewed = member_checks({"role": "format", "aspect": "1:1"}, metadata={"width": 1920, "height": 1080},
                                   check_results=None, fingerprint=None, master_fingerprint=None, master_loudness=None,
                                   brand_names=[], disclaimers=[])
        self.assertEqual([row["status"] for row in unreviewed], ["fail", "not_verified"])


class ConnectorTests(unittest.TestCase):
    META_PAYLOAD = {"data": [{
        "impressions": "12000", "reach": "9000", "spend": "150.25", "account_currency": "INR", "inline_link_clicks": "240",
        "actions": [{"action_type": "video_view", "value": "4000"}, {"action_type": "link_click", "value": "240"}],
        "video_thruplay_watched_actions": [{"action_type": "video_view", "value": "1500"}],
        "video_p50_watched_actions": [{"action_type": "video_view", "value": "1100"}],
    }]}

    def test_meta_insights_are_mapped_to_outcome_metrics(self) -> None:
        metrics = {metric.name: metric for metric in connectors.parse_meta_insights(self.META_PAYLOAD)}
        self.assertEqual(metrics["impressions"].value, 12000)
        self.assertEqual(metrics["video_3s_views"].value, 4000)
        self.assertEqual(metrics["thruplays"].value, 1500)
        self.assertEqual(metrics["spend"].unit, "INR")
        self.assertEqual(metrics["video_50_percent_views"].value, 1100)
        self.assertEqual(connectors.parse_meta_insights({"data": []}), [])

    def test_meta_fetch_uses_the_token_and_reports_errors_plainly(self) -> None:
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json=self.META_PAYLOAD)

        settings = Settings(meta_access_token="secret-token", meta_graph_api_version="v27.0")
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            metrics = connectors.fetch_meta("120200000000", settings=settings, client=client)
        self.assertIn("/v27.0/120200000000/insights", seen["url"])
        self.assertTrue(metrics)
        with self.assertRaises(connectors.ConnectorError) as missing:
            connectors.fetch_meta("1", settings=Settings(meta_access_token=""))
        self.assertEqual(missing.exception.code, "META_NOT_CONFIGURED")
        with self.assertRaises(connectors.ConnectorError):
            connectors.fetch_meta("abc", settings=settings)

        def refused(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": {"message": "Invalid OAuth access token."}})

        with httpx.Client(transport=httpx.MockTransport(refused)) as client, self.assertRaises(connectors.ConnectorError) as error:
            connectors.fetch_meta("123", settings=settings, client=client)
        self.assertIn("Invalid OAuth", error.exception.message)
        self.assertNotIn("secret-token", error.exception.message)

    def test_youtube_totals_and_retention_curve(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if "oauth2" in str(request.url):
                return httpx.Response(200, json={"access_token": "abc"})
            if "elapsedVideoTimeRatio" in str(request.url):
                return httpx.Response(200, json={"rows": [[0.0, 1.0], [0.5, 0.55], [1.0, 0.2]]})
            return httpx.Response(200, json={
                "columnHeaders": [{"name": name} for name in ("views", "estimatedMinutesWatched", "averageViewDuration", "averageViewPercentage", "subscribersGained")],
                "rows": [[5000, 1200, 21, 48.5, 30]],
            })

        settings = Settings(youtube_oauth_client_id="id", youtube_oauth_client_secret="s", youtube_oauth_refresh_token="r")
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            metrics = {metric.name: metric for metric in connectors.fetch_youtube("dQw4w9WgXcQ", settings=settings, client=client)}
        self.assertEqual(metrics["views"].value, 5000)
        self.assertEqual(metrics["watch_time_hours"].value, 20.0)
        self.assertEqual(metrics["average_percentage_viewed"].value, 48.5)
        self.assertEqual(metrics["retention_curve"].value["points"][1], [0.5, 0.55])
        with self.assertRaises(connectors.ConnectorError):
            connectors.fetch_youtube("bad id!", settings=settings)


class RepromptTests(unittest.TestCase):
    PACK = {
        "pack_version": 1, "project": {"name": "Demo", "id": "p", "video_type": "meta_ad"},
        "video": {"version": 2}, "review_job_id": "j",
        "shots": [{"finding_id": "f", "severity": "must_fix", "title": "Hand", "problem": "Six fingers",
                   "start_seconds": 1.0, "end_seconds": 2.0, "regeneration_prompt": "Same shot, five fingers."}],
    }

    def test_text_pack(self) -> None:
        text = pack_as_text(self.PACK)
        self.assertIn("1.00–2.00s", text)
        self.assertIn("Same shot, five fingers.", text)

    def test_webhook_is_signed_and_needs_settings(self) -> None:
        received = {}

        def handler(request: httpx.Request) -> httpx.Response:
            received["body"] = request.content
            received["signature"] = request.headers["X-Articog-Signature"]
            return httpx.Response(202)

        settings = Settings(generation_webhook_url="https://gen.example.test/hook", generation_webhook_secret="shh")
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            result = send_pack(self.PACK, settings=settings, client=client)
        self.assertEqual(result["shots"], 1)
        expected = hmac.new(b"shh", received["body"], hashlib.sha256).hexdigest()
        self.assertEqual(received["signature"], f"sha256={expected}")
        self.assertEqual(json.loads(received["body"])["shots"][0]["finding_id"], "f")
        with self.assertRaises(RepromptError):
            send_pack(self.PACK, settings=Settings(generation_webhook_url=""))
        with self.assertRaises(RepromptError):
            send_pack({**self.PACK, "shots": []}, settings=settings)
        with self.assertRaises(RepromptError) as insecure:
            send_pack(self.PACK, settings=Settings(generation_webhook_url="http://gen.example.test/hook", generation_webhook_secret="shh"))
        self.assertEqual(insecure.exception.code, "GENERATION_WEBHOOK_INSECURE")


class QuestionParsingTests(unittest.TestCase):
    def test_plain_words_become_filters(self) -> None:
        filters = parse_question(
            "Which competitor youtube ads with a question hook worked best?",
            ["hook_type:question", "persona:student", "format:9:16 vertical"],
        )
        self.assertEqual(filters["source"], "competitor")
        self.assertEqual(filters["video_type"], "youtube_ad")
        self.assertEqual(filters["tags"], ["hook_type:question"])
        self.assertEqual(filters["sort"], "best_results")
        self.assertEqual(parse_question("show our weakest reels", [])["sort"], "worst_results")

    def test_question_metric_and_missing_ai_tags_are_reported(self) -> None:
        filters = parse_question("Which offer ads had the best hook rate?", ["format:9:16 vertical"])
        self.assertEqual(filters["metric"], "hook_rate")
        self.assertEqual(filters["sort"], "best_results")
        # "offer" is an AI-tag dimension with no tags yet; "hook rate" is a metric, not the hook dimension.
        self.assertEqual(filters["unmatched_dimensions"], ["offer"])
        self.assertEqual(parse_question("lowest ctr reels", [])["metric"], "ctr")
        self.assertEqual(parse_question("lowest ctr reels", [])["sort"], "worst_results")
        tagged = parse_question("best offer ads", ["offer:scholarship"])
        self.assertEqual(tagged["unmatched_dimensions"], [])
        self.assertIsNone(tagged["metric"])


if __name__ == "__main__":
    unittest.main()
