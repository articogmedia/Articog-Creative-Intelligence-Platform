"""Detailed YouTube ABCD checklist.

The feature list and criteria are adapted from Google's ABCDs Detector
(https://github.com/google-marketing-solutions/abcds-detector, commit
bb995ae7e2dc7bf358231d10c214bac5a5ed0d53), Copyright 2024 Google LLC, licensed
under the Apache License, Version 2.0. ABCDs Detector is NOT an official
Google product. Changes: the criteria are reworded and shortened, scored as
pass / fail / not verified instead of yes/no, and seven features are measured
locally (FFmpeg, OCR, transcript) instead of by Gemini. No code was copied.
See docs/DEPENDENCIES.md and NOTICE.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Literal, Mapping, Sequence

from app.services.transliteration import romanize, tokens_match

FeatureGroup = Literal["attract", "brand", "connect", "direct", "shorts"]
FeatureMethod = Literal["measured", "ai"]
FeatureStatus = Literal["pass", "fail", "not_verified"]

GROUP_LABELS: dict[str, str] = {
    "attract": "Attract",
    "brand": "Brand",
    "connect": "Connect",
    "direct": "Direct",
    "shorts": "Made for Shorts",
}


@dataclass(frozen=True)
class AbcdFeature:
    feature_id: str
    group: FeatureGroup
    label: str
    question: str
    method: FeatureMethod
    shorts_only: bool = False


UNIVERSAL_FEATURES: tuple[AbcdFeature, ...] = (
    AbcdFeature(
        "a_heartbeat_story_arc", "attract", "Strong opening",
        "Is a message, strong scene, tease or conclusion shown in the first 5 seconds (before 5.0s)?",
        "ai",
    ),
    AbcdFeature(
        "a_has_audio", "attract", "Has sound",
        "Does the video have audible sound: speech, voice-over, music or sound effects?",
        "measured",
    ),
    AbcdFeature(
        "a_supers_w_audio", "attract", "Text matches what is said",
        "Does on-screen text match, or clearly support, what is said at the same moment?",
        "measured",
    ),
    AbcdFeature(
        "a_tightly_framed_overall", "attract", "Tight framing",
        "Is the main subject, product or object tightly framed in at least one shot?",
        "ai",
    ),
    AbcdFeature(
        "a_has_supers", "attract", "On-screen text",
        "Is there any on-screen text overlay (super)?",
        "measured",
    ),
    AbcdFeature(
        "b_brand_visualized_in_first_5_sec", "brand", "Brand seen in first 5s",
        "Is the brand name, logo, or branded product or packaging visible before 5.0s?",
        "measured",
    ),
    AbcdFeature(
        "b_brand_mention", "brand", "Brand heard",
        "Is the brand name said aloud, or an audio logo or jingle heard, at any time?",
        "measured",
    ),
    AbcdFeature(
        "b_brand_palette_multiple_brand_elements", "brand", "Brand shown 2+ ways",
        "Is the brand present in two or more different ways (for example logo, product, name said, colours)?",
        "ai",
    ),
    AbcdFeature(
        "c_people_overall", "connect", "People",
        "Are there people in the ad?",
        "ai",
    ),
    AbcdFeature(
        "c_casual_language", "connect", "Everyday language",
        "Does the ad use everyday, conversational language?",
        "ai",
    ),
    AbcdFeature(
        "d_visual_cta", "direct", "Next step in text",
        "Is the call to action shown as on-screen text?",
        "ai",
    ),
)

SHORTS_FEATURES: tuple[AbcdFeature, ...] = (
    AbcdFeature(
        "a_tight_framing", "attract", "Subject fills the frame",
        "Does the main subject fill about 60% or more of the frame for much of the video, not just one close-up?",
        "ai", True,
    ),
    AbcdFeature(
        "a_human_voice", "attract", "Human voice",
        "Is a human voice (voice-over or talking to camera) heard for a good part of the video and clearly?",
        "ai", True,
    ),
    AbcdFeature(
        "a_direct_camera", "attract", "Looks into camera",
        "Does someone on screen look and speak directly into the camera?",
        "ai", True,
    ),
    AbcdFeature(
        "b_product_closeup", "brand", "Product close-up",
        "Does the product fill at least about 30% of the frame in a recognisable setting?",
        "ai", True,
    ),
    AbcdFeature(
        "b_product_extreme_closeup", "brand", "Product extreme close-up",
        "Is the product the main visual element, filling about 60% or more of the frame, showing detail?",
        "ai", True,
    ),
    AbcdFeature(
        "c_people_using_product", "connect", "Product shown in use",
        "Is someone shown actually using the product in a realistic setting, showing what it does?",
        "ai", True,
    ),
    AbcdFeature(
        "c_humor", "connect", "Humour",
        "Is there a clear attempt at humour (wit, physical comedy, comic timing)?",
        "ai", True,
    ),
    AbcdFeature(
        "c_character_driven", "connect", "Relatable character",
        "Is the ad led by a relatable character whose situation or change the audience can follow?",
        "ai", True,
    ),
    AbcdFeature(
        "d_audio_cta", "direct", "Next step said aloud",
        "Does someone say what the viewer should do next?",
        "ai", True,
    ),
    AbcdFeature(
        "d_special_offer_speech", "direct", "Offer said aloud",
        "Is a special offer, discount or deal clearly announced in speech?",
        "ai", True,
    ),
    AbcdFeature(
        "shorts_production_style", "shorts", "Social look with clear quality",
        "Does it look native to social (handheld, casual framing, natural light) while keeping clear sound and a steady picture?",
        "ai", True,
    ),
    AbcdFeature(
        "shorts_sfv_adaptation_high", "shorts", "Feels like organic short video",
        "Does it feel like organic social content (lo-fi look, handheld camera, non-commercial editing) rather than a TV ad?",
        "ai", True,
    ),
    AbcdFeature(
        "shorts_emoji_usage", "shorts", "Emoji used on purpose",
        "Are emoji used deliberately in text, stickers or effects (not ones caught by accident in the background)?",
        "ai", True,
    ),
    AbcdFeature(
        "shorts_personal_character_talk", "shorts", "Talks to the viewer",
        "Does a person talk to the viewer in a personal, conversational way, breaking the fourth wall?",
        "ai", True,
    ),
    AbcdFeature(
        "shorts_native_brand_context", "shorts", "Brand feels natural",
        "Is the brand part of the scene as a secondary, natural element rather than a forced ad?",
        "ai", True,
    ),
    AbcdFeature(
        "shorts_personal_character_type", "shorts", "Everyday person leads",
        "Is the video led by an everyday person or creator (not a celebrity, professional actor or animated character)?",
        "ai", True,
    ),
    AbcdFeature(
        "shorts_product_context", "shorts", "Product in natural context",
        "Is the product a secondary element shown in a natural, realistic context rather than the sole focus?",
        "ai", True,
    ),
    AbcdFeature(
        "shorts_video_format", "shorts", "Vertical 9:16",
        "Is the video 9:16 portrait without letterbox or pillarbox bars?",
        "measured", True,
    ),
)

ALL_FEATURES: dict[str, AbcdFeature] = {
    feature.feature_id: feature for feature in (*UNIVERSAL_FEATURES, *SHORTS_FEATURES)
}


def features_for_format(format_id: str | None) -> list[AbcdFeature]:
    if format_id == "shorts":
        return [*UNIVERSAL_FEATURES, *SHORTS_FEATURES]
    return list(UNIVERSAL_FEATURES)


# Measured features the AI may still answer when the measurement cannot (a logo
# with no text, a jingle, on-screen text that paraphrases speech). Sound and
# frame shape are measured only: the AI cannot hear, and pixels do not lie.
_MEASURED_ONLY = {"a_has_audio", "shorts_video_format"}


def ai_features_for_format(format_id: str | None) -> list[AbcdFeature]:
    return [
        feature for feature in features_for_format(format_id)
        if feature.feature_id not in _MEASURED_ONLY
    ]


def feature_prompt_lines(format_id: str | None) -> list[dict[str, str]]:
    return [
        {"feature_id": feature.feature_id, "question": feature.question}
        for feature in ai_features_for_format(format_id)
    ]


def feature_result(
    feature: AbcdFeature,
    status: FeatureStatus,
    message: str,
    evidence_seconds: float | None = None,
) -> dict[str, Any]:
    return {
        "feature_id": feature.feature_id,
        "group": feature.group,
        "group_label": GROUP_LABELS[feature.group],
        "label": feature.label,
        "question": feature.question,
        "method": feature.method,
        "status": status,
        "message": message[:600],
        "evidence_seconds": (
            round(float(evidence_seconds), 3)
            if isinstance(evidence_seconds, (int, float))
            and not isinstance(evidence_seconds, bool)
            and math.isfinite(evidence_seconds)
            else None
        ),
    }


def _time(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None


def _visible_text_blocks(blocks: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [
        block for block in blocks
        if isinstance(block.get("text"), str)
        and block["text"].strip()
        and not block.get("ocr_empty_frame")
        and _time(block.get("timestamp_seconds")) is not None
    ]


_SIGNIFICANT_WORD = re.compile(r"[^\W_]{3,}", re.UNICODE)


def _significant_words(text: str) -> set[str]:
    return {word.casefold() for word in _SIGNIFICANT_WORD.findall(romanize(text))}


def measured_feature_results(
    format_id: str | None,
    *,
    media_metadata: Mapping[str, Any] | None,
    integrated_loudness_lufs: float | None,
    ocr_blocks: Sequence[Mapping[str, Any]],
    ocr_complete: bool,
    speech_segments: Sequence[Mapping[str, Any]],
    speech_complete: bool,
    brand_names: Sequence[str],
) -> dict[str, dict[str, Any]]:
    """Answer the features that can be measured without the AI model.

    A feature is only `fail` when the evidence needed to see it was complete.
    Anything the measurement cannot see (a logo with no text, a jingle) is left
    `not_verified` so the AI or a person can answer it.
    """

    wanted = {feature.feature_id for feature in features_for_format(format_id)}
    results: dict[str, dict[str, Any]] = {}
    metadata = media_metadata or {}
    visible = _visible_text_blocks(ocr_blocks)
    spoken = [
        segment for segment in speech_segments
        if isinstance(segment.get("text"), str) and segment["text"].strip()
    ]

    feature = ALL_FEATURES["a_has_audio"]
    has_audio = metadata.get("has_audio")
    if spoken:
        results[feature.feature_id] = feature_result(
            feature, "pass", "Speech was transcribed.", _time(spoken[0].get("start_seconds"))
        )
    elif has_audio is False:
        results[feature.feature_id] = feature_result(feature, "fail", "The file has no audio track.")
    elif integrated_loudness_lufs is not None and math.isfinite(integrated_loudness_lufs):
        audible = integrated_loudness_lufs > -50.0
        results[feature.feature_id] = feature_result(
            feature,
            "pass" if audible else "fail",
            f"Measured integrated loudness: {integrated_loudness_lufs:.1f} LUFS"
            + ("." if audible else " (effectively silent)."),
        )
    else:
        results[feature.feature_id] = feature_result(
            feature, "not_verified", "Not verified: loudness was not measured."
        )

    feature = ALL_FEATURES["a_has_supers"]
    if visible:
        results[feature.feature_id] = feature_result(
            feature, "pass", f"On-screen text found ({len(visible)} text blocks).",
            _time(visible[0].get("timestamp_seconds")),
        )
    elif ocr_complete:
        results[feature.feature_id] = feature_result(
            feature, "fail", "No on-screen text was found in the sampled frames."
        )
    else:
        results[feature.feature_id] = feature_result(
            feature, "not_verified", "Not verified: on-screen text reading did not finish."
        )

    feature = ALL_FEATURES["a_supers_w_audio"]
    match_time: float | None = None
    for block in visible:
        block_time = _time(block.get("timestamp_seconds"))
        block_words = _significant_words(str(block["text"]))
        if block_time is None or not block_words:
            continue
        for segment in spoken:
            start = _time(segment.get("start_seconds"))
            end = _time(segment.get("end_seconds"))
            if start is None:
                continue
            end = end if end is not None and end >= start else start
            if start - 1.5 <= block_time <= end + 1.5 and block_words & _significant_words(str(segment["text"])):
                match_time = block_time
                break
        if match_time is not None:
            break
    if match_time is not None:
        results[feature.feature_id] = feature_result(
            feature, "pass", "On-screen text repeats words being said at that moment.", match_time
        )
    elif ocr_complete and speech_complete and not visible:
        results[feature.feature_id] = feature_result(
            feature, "fail", "There is no on-screen text to match with speech."
        )
    elif ocr_complete and speech_complete and not spoken:
        results[feature.feature_id] = feature_result(
            feature, "fail", "There is on-screen text but no transcribed speech to match it."
        )
    elif not ocr_complete or not speech_complete:
        results[feature.feature_id] = feature_result(
            feature, "not_verified", "Not verified: on-screen text or speech reading did not finish."
        )
    else:
        results[feature.feature_id] = feature_result(
            feature,
            "not_verified",
            "No word-for-word match was found; text that supports speech in other words needs the AI or a person.",
        )

    feature = ALL_FEATURES["b_brand_visualized_in_first_5_sec"]
    if not brand_names:
        results[feature.feature_id] = feature_result(
            feature, "not_verified", "Not verified: add a `Brand:` line to the creative brief."
        )
    else:
        early = [
            block for block in visible
            if (_time(block.get("timestamp_seconds")) or 99.0) < 5.0
            and tokens_match(str(block["text"]), brand_names)
        ]
        if early:
            results[feature.feature_id] = feature_result(
                feature, "pass", "Brand name is on screen before 5 seconds.",
                _time(early[0].get("timestamp_seconds")),
            )
        else:
            results[feature.feature_id] = feature_result(
                feature,
                "not_verified",
                "Brand name text was not found before 5 seconds; a logo or product without text needs the AI or a person.",
            )

    feature = ALL_FEATURES["b_brand_mention"]
    if not brand_names:
        results[feature.feature_id] = feature_result(
            feature, "not_verified", "Not verified: add a `Brand:` line to the creative brief."
        )
    else:
        said = [segment for segment in spoken if tokens_match(str(segment["text"]), brand_names)]
        if said:
            results[feature.feature_id] = feature_result(
                feature, "pass", "Brand name is said aloud.", _time(said[0].get("start_seconds"))
            )
        elif speech_complete:
            results[feature.feature_id] = feature_result(
                feature,
                "fail",
                "Brand name was not found in the transcript. An audio logo or jingle is not detected automatically.",
            )
        else:
            results[feature.feature_id] = feature_result(
                feature, "not_verified", "Not verified: speech transcription did not finish."
            )

    if "shorts_video_format" in wanted:
        feature = ALL_FEATURES["shorts_video_format"]
        width = metadata.get("width")
        height = metadata.get("height")
        aspect = metadata.get("display_aspect_ratio")
        if isinstance(aspect, (int, float)) and not isinstance(aspect, bool) and aspect > 0:
            ratio = float(aspect)
        elif isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0:
            ratio = width / height
        else:
            ratio = None
        if ratio is None:
            results[feature.feature_id] = feature_result(
                feature, "not_verified", "Not verified: frame size was not measured."
            )
        else:
            vertical = abs(ratio - 9 / 16) <= 0.02
            results[feature.feature_id] = feature_result(
                feature,
                "pass" if vertical else "fail",
                f"Frame ratio is {ratio:.3f} (9:16 is 0.5625)."
                + ("" if vertical else " Shorts should be 9:16 portrait.")
                + " Letterbox or pillarbox bars inside the frame are checked by the AI review.",
            )

    return {key: value for key, value in results.items() if key in wanted}


def merge_ai_feature_results(
    format_id: str | None,
    measured: Mapping[str, dict[str, Any]],
    ai_items: Sequence[Mapping[str, Any]] | None,
    *,
    unavailable_reason: str | None,
) -> list[dict[str, Any]]:
    """Combine measured and AI answers in checklist order.

    Measured `pass`/`fail` answers win. The AI may only fill a measured feature
    the measurement could not answer.
    """

    by_id: dict[str, Mapping[str, Any]] = {}
    for item in ai_items or ():
        feature_id = item.get("feature_id")
        if isinstance(feature_id, str) and feature_id in ALL_FEATURES and feature_id not in by_id:
            by_id[feature_id] = item
    results: list[dict[str, Any]] = []
    for feature in features_for_format(format_id):
        measured_result = measured.get(feature.feature_id)
        if measured_result is not None and measured_result["status"] in {"pass", "fail"}:
            results.append(measured_result)
            continue
        ai_item = by_id.get(feature.feature_id)
        if ai_item is not None and ai_item.get("status") in {"pass", "fail", "not_verified"}:
            answer = feature_result(
                feature,
                ai_item["status"],
                str(ai_item.get("observation") or "AI review answer."),
                _time(ai_item.get("evidence_frame_seconds")),
            )
            answer["method"] = "ai"  # who answered, not how the item is usually checked
            results.append(answer)
            continue
        if measured_result is not None:
            results.append(measured_result)
            continue
        results.append(
            feature_result(
                feature,
                "not_verified",
                f"Not verified: {unavailable_reason}" if unavailable_reason else "Not verified: the AI review did not answer this.",
            )
        )
    return results


def checklist_summary(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    met = sum(1 for item in results if item.get("status") == "pass")
    missed = sum(1 for item in results if item.get("status") == "fail")
    unknown = sum(1 for item in results if item.get("status") == "not_verified")
    answered = met + missed
    return {
        "total": len(results),
        "met": met,
        "missed": missed,
        "not_verified": unknown,
        # A share is only shown when at least 80% of the checklist was answered.
        "met_share": round(met / answered, 3) if answered and answered >= 0.8 * len(results) else None,
    }
