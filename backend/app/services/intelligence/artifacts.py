"""Checks aimed at AI-generated video, plus the India AI-label visibility check.

General AI models are not reliable at spotting generation artifacts, so these
checks measure two common failures directly (brightness flicker inside a shot,
on-screen text that changes between frames) and collect reviewer-labelled
examples so a dedicated detector can be trained later on Articog's own shots.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.core.config import Settings, get_settings
from app.services.transliteration import romanize

ARTIFACT_CATEGORIES: dict[str, str] = {
    "hands_fingers": "Hands or fingers",
    "face_identity": "Face changes or identity drift",
    "body_anatomy": "Body or anatomy",
    "object_morphing": "Object changes shape",
    "text_garbled": "Garbled or changing text",
    "flicker": "Flicker",
    "physics": "Impossible physics",
    "pop_in_out": "Things appear or vanish",
    "camera_jitter": "Camera jitter",
    "background_melting": "Background warps or melts",
    "lighting_mismatch": "Lighting or shadow mismatch",
    "lip_sync": "Lip sync",
    "other": "Other",
}

FLICKER_MIN_SWING = 4.0  # brightness units on a 0–255 scale
FLICKER_MIN_REVERSALS = 4  # within one second


class ArtifactCheckError(RuntimeError):
    pass


def brightness_series(video_path: Path, settings: Settings | None = None, timeout: int = 300) -> list[tuple[float, float]]:
    settings = settings or get_settings()
    binary = shutil.which(settings.ffmpeg_bin)
    if binary is None:
        raise ArtifactCheckError("FFmpeg is not available.")
    try:
        result = subprocess.run(
            [
                binary, "-nostdin", "-v", "error", "-i", str(video_path), "-map", "0:v:0",
                "-vf", "scale=160:-2,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-",
                "-f", "null", "-",
            ],
            check=True,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        raise ArtifactCheckError("Brightness measurement took too long.") from error
    except subprocess.CalledProcessError as error:
        raise ArtifactCheckError("FFmpeg could not measure brightness.") from error
    series: list[tuple[float, float]] = []
    time: float | None = None
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        match = re.search(r"pts_time:([0-9.]+)", line)
        if match:
            time = float(match.group(1))
            continue
        match = re.search(r"YAVG=([0-9.]+)", line)
        if match and time is not None:
            series.append((time, float(match.group(1))))
            time = None
    return series


def detect_flicker(
    series: Sequence[tuple[float, float]],
    cut_times: Sequence[float] = (),
    *,
    min_swing: float = FLICKER_MIN_SWING,
    min_reversals: int = FLICKER_MIN_REVERSALS,
) -> list[dict[str, float]]:
    """Intervals where brightness goes up and down repeatedly inside a shot."""

    if len(series) < 4:
        return []
    cuts = sorted(cut_times)
    reversals: list[float] = []
    previous_sign = 0
    for (t0, y0), (t1, y1) in zip(series, series[1:]):
        delta = y1 - y0
        if any(abs(t1 - cut) <= 0.15 for cut in cuts):
            previous_sign = 0
            continue
        if abs(delta) < min_swing:
            continue
        sign = 1 if delta > 0 else -1
        if previous_sign and sign != previous_sign:
            reversals.append(t1)
        previous_sign = sign
    intervals: list[dict[str, float]] = []
    start_index = 0
    for index in range(len(reversals)):
        while reversals[index] - reversals[start_index] > 1.0:
            start_index += 1
        if index - start_index + 1 >= min_reversals:
            start, end = reversals[start_index], reversals[index]
            if intervals and start <= intervals[-1]["end_seconds"] + 0.5:
                intervals[-1]["end_seconds"] = round(end, 3)
            else:
                intervals.append({"start_seconds": round(start, 3), "end_seconds": round(end, 3)})
    return intervals


def _box(block: Mapping[str, Any]) -> tuple[float, float, float, float] | None:
    box = block.get("bounding_box_px")
    width, height = block.get("frame_width_px"), block.get("frame_height_px")
    if not isinstance(box, Mapping) or not width or not height:
        return None
    try:
        return (
            float(box["left"]) / width, float(box["top"]) / height,
            float(box["right"]) / width, float(box["bottom"]) / height,
        )
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None


def _overlap(first: tuple[float, ...], second: tuple[float, ...]) -> float:
    left, top = max(first[0], second[0]), max(first[1], second[1])
    right, bottom = min(first[2], second[2]), min(first[3], second[3])
    if right <= left or bottom <= top:
        return 0.0
    inter = (right - left) * (bottom - top)
    union = (first[2] - first[0]) * (first[3] - first[1]) + (second[2] - second[0]) * (second[3] - second[1]) - inter
    return inter / union if union > 0 else 0.0


def detect_changing_text(blocks: Sequence[Mapping[str, Any]], cut_times: Sequence[float] = ()) -> list[dict[str, Any]]:
    """Text in the same place, within one shot, that reads almost but not quite the same.

    Generated video often redraws a word differently from frame to frame; a real
    title stays identical.
    """

    usable = []
    for block in blocks:
        text = str(block.get("text") or "").strip()
        box = _box(block)
        time = block.get("timestamp_seconds")
        if len(text) >= 3 and box and isinstance(time, (int, float)):
            usable.append((float(time), text, box))
    usable.sort()
    cuts = sorted(cut_times)
    issues = []
    for index, (t0, text0, box0) in enumerate(usable):
        for t1, text1, box1 in usable[index + 1:]:
            if t1 <= t0:
                continue
            if any(t0 < cut <= t1 for cut in cuts):
                break
            if _overlap(box0, box1) < 0.5:
                continue
            a, b = romanize(text0).casefold(), romanize(text1).casefold()
            ratio = SequenceMatcher(None, a, b).ratio()
            if 0.5 <= ratio < 0.92:
                issues.append({
                    "start_seconds": round(t0, 3),
                    "end_seconds": round(t1, 3),
                    "first_text": text0[:120],
                    "second_text": text1[:120],
                    "similarity": round(ratio, 3),
                })
            break
    return issues


def artifact_check(
    video_path: Path | None,
    check_results: Sequence[Mapping[str, Any]],
    settings: Settings | None = None,
) -> dict[str, Any]:
    rhythm = next((item for item in check_results if item.get("check_id") == "motion_cut_rhythm"), {}) or {}
    cuts = (rhythm.get("measured_values") or {}).get("cut_timestamps") or []
    cuts = [float(value) for value in cuts if isinstance(value, (int, float)) and math.isfinite(value)]
    ocr = next((item for item in check_results if item.get("check_id") == "on_screen_text"), {}) or {}
    blocks = (ocr.get("measured_values") or {}).get("text_blocks") or []
    result: dict[str, Any] = {"flicker": {}, "changing_text": {}}
    if video_path is None:
        result["flicker"] = {"status": "not_verified", "message": "The video file is not available.", "intervals": []}
    else:
        try:
            intervals = detect_flicker(brightness_series(video_path, settings), cuts)
            result["flicker"] = {
                "status": "fail" if intervals else "pass",
                "message": (
                    f"Brightness flickers inside {len(intervals)} stretch(es)." if intervals
                    else "No brightness flicker inside shots."
                ),
                "intervals": intervals,
            }
        except ArtifactCheckError as error:
            result["flicker"] = {"status": "not_verified", "message": str(error), "intervals": []}
    if not blocks:
        result["changing_text"] = {
            "status": "not_verified" if ocr.get("status") != "complete" else "pass",
            "message": "On-screen text reading did not finish." if ocr.get("status") != "complete" else "No on-screen text to compare.",
            "items": [],
        }
    else:
        items = detect_changing_text([block for block in blocks if isinstance(block, Mapping)], cuts)
        result["changing_text"] = {
            "status": "fail" if items else "pass",
            "message": (
                f"{len(items)} place(s) where on-screen text changes between frames of the same shot."
                if items else "On-screen text stays the same within shots."
            ),
            "items": items,
        }
    return result


# ---------------------------------------------------------------------------
# India: AI-generated content label visible for the whole video
# ---------------------------------------------------------------------------

LABEL_PATTERNS = [
    r"\bai[- ]?generated\b", r"\bgenerated (with|by|using) ai\b", r"\bmade (with|using) ai\b",
    r"\bcreated (with|using|by) ai\b", r"\bsynthetic(ally)? generated\b", r"\bsynthetic (content|media|video)\b",
    r"\bai[- ]?(content|video|visuals|created|assisted)\b", r"\bai se bana", r"\bkritrim\b", r"\beaai\b",
]


def has_ai_label(text: str) -> bool:
    lowered = romanize(text).casefold()
    if "एआई" in text or "कृत्रिम" in text:
        return True
    return any(re.search(pattern, lowered) for pattern in LABEL_PATTERNS)


def ai_label_visibility(
    check_results: Sequence[Mapping[str, Any]],
    *,
    territory: str,
    ai_content_status: str,
) -> dict[str, Any]:
    base = {
        "rule": "India IT Rules (synthetically generated information): a visible label for the whole video.",
        "note": "A check of what is visible on screen, not legal advice.",
    }
    if "india" not in territory.casefold():
        return {**base, "status": "not_applicable", "message": "The project's territory is not India.", "frames": []}
    if ai_content_status == "not_checked":
        return {**base, "status": "not_verified",
                "message": "Mark whether the video has AI-generated content in Labels & rights first.", "frames": []}
    if ai_content_status != "present":
        return {**base, "status": "not_applicable", "message": "No AI-generated content is recorded for this video.", "frames": []}
    ocr = next((item for item in check_results if item.get("check_id") == "on_screen_text"), None)
    scenes = next((item for item in check_results if item.get("check_id") == "scene_detection"), None)
    blocks = ((ocr or {}).get("measured_values") or {}).get("text_blocks") or []
    times = ((scenes or {}).get("measured_values") or {}).get("sampled_timestamps_seconds") or []
    times = sorted({round(float(value), 3) for value in times if isinstance(value, (int, float))})
    if not ocr or not times or (ocr.get("status") != "complete" and not blocks):
        return {**base, "status": "not_verified",
                "message": "On-screen text reading did not finish, so the label could not be checked.", "frames": []}
    labelled = {
        round(float(block["timestamp_seconds"]), 3)
        for block in blocks
        if isinstance(block, Mapping)
        and isinstance(block.get("timestamp_seconds"), (int, float))
        and has_ai_label(str(block.get("text") or ""))
    }
    frames = [{"seconds": time, "label_visible": any(abs(time - seen) <= 0.05 for seen in labelled)} for time in times]
    missing = [frame["seconds"] for frame in frames if not frame["label_visible"]]
    if not missing:
        return {**base, "status": "pass",
                "message": f"An AI label was read in all {len(frames)} sampled frames, from start to end.", "frames": frames}
    return {
        **base,
        "status": "fail",
        "message": (
            f"No AI label was read in {len(missing)} of {len(frames)} sampled frames "
            f"(for example at {', '.join(f'{value:.1f}s' for value in missing[:4])}). "
            "Keep a clear label on screen for the whole video."
        ),
        "frames": frames,
    }
