"""Check a reviewed video against a client's brand kit."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from app.core.config import Settings, get_settings
from app.db.models import BrandKit
from app.services.intelligence.fingerprint import sample_times
from app.services.intelligence.script_check import CLAIM_PATTERNS
from app.services.transliteration import romanize, tokens_match

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
COLOUR_DISTANCE = 60.0  # RGB distance that still counts as the brand colour
COLOUR_MIN_PIXELS = 0.015  # share of a frame


def normalise_hex(value: str) -> str | None:
    value = value.strip()
    if re.fullmatch(r"#?[0-9a-fA-F]{3}", value):
        value = value.lstrip("#")
        value = "#" + "".join(character * 2 for character in value)
    if not value.startswith("#"):
        value = "#" + value
    return value.lower() if HEX.match(value) else None


def _rgb(hex_value: str) -> np.ndarray:
    return np.array([int(hex_value[index:index + 2], 16) for index in (1, 3, 5)], dtype=np.float64)


def sample_frames_rgb(video_path: Path, duration: float, settings: Settings | None = None) -> list[np.ndarray]:
    settings = settings or get_settings()
    binary = shutil.which(settings.ffmpeg_bin)
    if binary is None:
        raise RuntimeError("FFmpeg is not available.")
    frames = []
    for seconds in sample_times(duration):
        result = subprocess.run(
            [binary, "-nostdin", "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(video_path),
             "-map", "0:v:0", "-frames:v", "1", "-vf", "scale=64:36", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            check=True, capture_output=True, timeout=30,
        )
        if len(result.stdout) >= 64 * 36 * 3:
            frames.append(np.frombuffer(result.stdout[: 64 * 36 * 3], dtype=np.uint8).reshape(36, 64, 3).astype(np.float64))
    return frames


def colour_presence(frames: Sequence[np.ndarray], colours: Sequence[str]) -> list[dict[str, Any]]:
    rows = []
    for colour in colours:
        target = _rgb(colour)
        shares = [
            float((np.linalg.norm(frame - target, axis=2) <= COLOUR_DISTANCE).mean())
            for frame in frames
        ]
        frames_with = sum(1 for share in shares if share >= COLOUR_MIN_PIXELS)
        rows.append({
            "colour": colour,
            "frames_with_colour": frames_with,
            "frames_checked": len(frames),
            "average_share": round(float(np.mean(shares)) if shares else 0.0, 4),
        })
    return rows


def _check_values(checks: Sequence[Mapping[str, Any]], check_id: str) -> tuple[str | None, Mapping[str, Any]]:
    item = next((check for check in checks if check.get("check_id") == check_id), None)
    if not item:
        return None, {}
    values = item.get("measured_values")
    return item.get("status"), values if isinstance(values, Mapping) else {}


def _texts(values: Mapping[str, Any], key: str) -> list[str]:
    items = values.get(key)
    if not isinstance(items, list):
        return []
    return [str(item.get("text") or "") for item in items if isinstance(item, Mapping) and str(item.get("text") or "").strip()]


def brand_compliance(
    kit: BrandKit,
    check_results: Sequence[Mapping[str, Any]],
    *,
    video_path: Path | None,
    duration: float | None,
) -> dict[str, Any]:
    ocr_status, ocr_values = _check_values(check_results, "on_screen_text")
    speech_status, speech_values = _check_values(check_results, "speech_transcription")
    screen_texts = _texts(ocr_values, "text_blocks")
    spoken_texts = _texts(speech_values, "segments")
    screen_done = ocr_status == "complete" or bool(screen_texts)
    speech_done = speech_status == "complete" or bool(spoken_texts)
    screen = " ".join(screen_texts)
    spoken = " ".join(spoken_texts)
    rules: list[dict[str, Any]] = []

    def rule(rule_id: str, label: str, status: str, message: str, **extra: Any) -> None:
        rules.append({"rule": rule_id, "label": label, "status": status, "message": message, **extra})

    names = [name for name in kit.brand_names_json or [] if name.strip()]
    if names:
        if tokens_match(screen, names):
            rule("name_on_screen", "Brand name on screen", "pass", "The brand name is shown on screen.")
        elif screen_done:
            rule("name_on_screen", "Brand name on screen", "fail", "The brand name was not read on screen.")
        else:
            rule("name_on_screen", "Brand name on screen", "not_verified", "On-screen text reading did not finish.")
        if tokens_match(spoken, names):
            rule("name_spoken", "Brand name said", "pass", "The brand name is said aloud.")
        elif speech_done:
            rule("name_spoken", "Brand name said", "fail", "The brand name was not heard in the transcript.")
        else:
            rule("name_spoken", "Brand name said", "not_verified", "Speech transcription did not finish.")

    colours = [colour for colour in (normalise_hex(value) for value in kit.colours_json or []) if colour]
    if colours:
        if video_path is None or not duration:
            rule("colours", "Brand colours", "not_verified", "The video file is not available.")
        else:
            try:
                presence = colour_presence(sample_frames_rgb(video_path, duration), colours)
            except (RuntimeError, OSError, subprocess.SubprocessError) as error:
                rule("colours", "Brand colours", "not_verified", f"Colours could not be measured: {error}")
            else:
                primary = presence[0]
                seen = primary["frames_with_colour"] / primary["frames_checked"] if primary["frames_checked"] else 0
                rule(
                    "colours",
                    "Brand colours",
                    "pass" if seen >= 0.3 else "fail",
                    (
                        f"The main brand colour {primary['colour']} appears in {primary['frames_with_colour']} of "
                        f"{primary['frames_checked']} sampled frames."
                    ),
                    colours=presence,
                )

    everything = f"{screen} {spoken}"
    for disclaimer in kit.required_disclaimers_json or []:
        if not disclaimer.strip():
            continue
        found = tokens_match(everything, [disclaimer]) or disclaimer.casefold() in everything.casefold()
        if found:
            rule("disclaimer", f"Disclaimer: {disclaimer[:60]}", "pass", "Found on screen or in speech.")
        elif screen_done and speech_done:
            rule("disclaimer", f"Disclaimer: {disclaimer[:60]}", "fail", "Not found on screen or in speech.")
        else:
            rule("disclaimer", f"Disclaimer: {disclaimer[:60]}", "not_verified", "Text or speech reading did not finish.")

    for term in kit.banned_terms_json or []:
        if not term.strip():
            continue
        found = tokens_match(everything, [term]) or term.casefold() in everything.casefold()
        if found:
            rule("banned", f"Banned: {term[:60]}", "fail", "This word or phrase appears in the video.")
        elif screen_done and speech_done:
            rule("banned", f"Banned: {term[:60]}", "pass", "Not found.")

    allowed = [claim.casefold() for claim in kit.allowed_claims_json or [] if claim.strip()]
    flagged = []
    for text in [*screen_texts, *spoken_texts]:
        lowered = romanize(text).casefold()
        if any(claim in lowered for claim in allowed):
            continue
        for pattern, label in CLAIM_PATTERNS:
            if re.search(pattern, lowered):
                flagged.append({"text": text[:160], "kind": label})
                break
    if flagged:
        rule("claims", "Claims not on the approved list", "fail",
             f"{len(flagged)} claim(s) are not on the brand's approved claims list.", claims=flagged[:10])
    elif screen_done or speech_done:
        rule("claims", "Claims not on the approved list", "pass", "No unapproved claims were read.")

    verified = [item for item in rules if item["status"] in {"pass", "fail"}]
    passed = sum(1 for item in verified if item["status"] == "pass")
    return {
        "brand_kit_id": kit.id,
        "brand_kit_name": kit.name,
        "score": round(passed / len(verified), 3) if verified else None,
        "passed": passed,
        "failed": len(verified) - passed,
        "not_verified": len(rules) - len(verified),
        "rules": rules,
        "tone_notes": kit.tone_notes,
        "note": "Tone of voice is listed for the reviewer; it is not judged automatically.",
    }
