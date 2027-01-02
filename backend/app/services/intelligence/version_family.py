"""Check a master video against its cutdowns, formats and language versions."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from app.services.intelligence.fingerprint import visual_similarity
from app.services.intelligence.script_check import CTA_PHRASES
from app.services.intelligence.tags import format_label
from app.services.transliteration import romanize, tokens_match

ROLES = {"master": "Master", "cutdown": "Cutdown", "format": "Format version", "language": "Language version"}
ASPECTS = {"9:16": 9 / 16, "4:5": 4 / 5, "1:1": 1.0, "16:9": 16 / 9}


def _values(checks: Sequence[Mapping[str, Any]], check_id: str) -> tuple[str | None, Mapping[str, Any]]:
    item = next((check for check in checks if check.get("check_id") == check_id), None)
    if not item:
        return None, {}
    values = item.get("measured_values")
    return item.get("status"), values if isinstance(values, Mapping) else {}


def _blocks(values: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    items = values.get(key)
    return [item for item in items if isinstance(item, Mapping)] if isinstance(items, list) else []


def member_checks(
    member: Mapping[str, Any],
    *,
    metadata: Mapping[str, Any],
    check_results: Sequence[Mapping[str, Any]] | None,
    fingerprint: Mapping[str, Any] | None,
    master_fingerprint: Mapping[str, Any] | None,
    master_loudness: float | None,
    brand_names: Sequence[str],
    disclaimers: Sequence[str],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    checks = check_results or []
    reviewed = bool(check_results)

    def row(check: str, status: str, message: str) -> None:
        rows.append({"check": check, "status": status, "message": message})

    duration = metadata.get("duration_seconds")
    width, height = metadata.get("width"), metadata.get("height")
    aspect_value = metadata.get("aspect_ratio")
    declared_aspect = member.get("aspect")
    if declared_aspect in ASPECTS:
        actual = None
        if isinstance(aspect_value, (int, float)) and aspect_value > 0:
            actual = float(aspect_value)
        elif isinstance(width, int) and isinstance(height, int) and height:
            actual = width / height
        if actual is None:
            row("Format", "not_verified", "Frame size was not measured.")
        else:
            target = ASPECTS[declared_aspect]
            ok = abs(actual - target) / target <= 0.03
            row("Format", "pass" if ok else "fail",
                f"Declared {declared_aspect}, file is {format_label(width, height, actual) or f'{actual:.2f}:1'}.")
    target_seconds = member.get("target_seconds")
    if isinstance(target_seconds, (int, float)) and target_seconds > 0:
        if isinstance(duration, (int, float)):
            ok = abs(float(duration) - float(target_seconds)) <= 0.5
            row("Length", "pass" if ok else "fail", f"Target {target_seconds:g}s, file is {float(duration):.1f}s.")
        else:
            row("Length", "not_verified", "Length was not measured.")
    if not reviewed:
        row("Content", "not_verified", "This version has not been reviewed yet, so text, speech and sound were not compared.")
        return rows
    ocr_status, ocr_values = _values(checks, "on_screen_text")
    speech_status, speech_values = _values(checks, "speech_transcription")
    screen_blocks = _blocks(ocr_values, "text_blocks")
    segments = _blocks(speech_values, "segments")
    screen = " ".join(str(item.get("text") or "") for item in screen_blocks)
    spoken = " ".join(str(item.get("text") or "") for item in segments)
    done = (ocr_status == "complete" or screen_blocks) and (speech_status == "complete" or segments)
    if brand_names:
        if tokens_match(f"{screen} {spoken}", brand_names):
            row("Brand", "pass", "The brand is shown or said.")
        else:
            row("Brand", "fail" if done else "not_verified",
                "The brand was not found." if done else "Text or speech reading did not finish.")
    if isinstance(duration, (int, float)) and duration > 0:
        tail = [item for item in screen_blocks
                if isinstance(item.get("timestamp_seconds"), (int, float)) and item["timestamp_seconds"] >= duration * 0.8]
        tail_text = romanize(" ".join(str(item.get("text") or "") for item in tail)).casefold()
        if any(phrase in tail_text for phrase in CTA_PHRASES) or (brand_names and tokens_match(tail_text, brand_names)):
            row("End card", "pass", "The last part shows the brand or a call to action.")
        elif ocr_status == "complete" or screen_blocks:
            row("End card", "fail", "No brand or call to action was read in the last fifth of the video.")
        else:
            row("End card", "not_verified", "On-screen text reading did not finish.")
    for disclaimer in disclaimers:
        if not disclaimer.strip():
            continue
        found = tokens_match(f"{screen} {spoken}", [disclaimer]) or disclaimer.casefold() in f"{screen} {spoken}".casefold()
        row(f"Disclaimer: {disclaimer[:40]}", "pass" if found else ("fail" if done else "not_verified"),
            "Found." if found else ("Missing." if done else "Text or speech reading did not finish."))
    _, loudness_values = _values(checks, "loudness")
    loudness = loudness_values.get("integrated_loudness_lufs")
    if member.get("role") != "master" and isinstance(loudness, (int, float)) and isinstance(master_loudness, (int, float)):
        difference = float(loudness) - float(master_loudness)
        row("Loudness", "pass" if abs(difference) <= 1.0 else "fail",
            f"{float(loudness):.1f} LUFS against {float(master_loudness):.1f} on the master ({difference:+.1f}).")
    language = member.get("language")
    detected = speech_values.get("detected_language") or ocr_values.get("speech_language")
    if language and isinstance(detected, str) and detected:
        ok = detected.casefold()[:2] == str(language).casefold()[:2]
        row("Language", "pass" if ok else "fail", f"Declared {language}, speech detected as {detected}.")
    if member.get("role") != "master":
        similarity = visual_similarity(fingerprint, master_fingerprint)
        if similarity is None:
            row("Look", "not_verified", "No fingerprint to compare with the master.")
        else:
            row("Look", "pass" if similarity >= 0.45 else "fail",
                f"Looks {similarity:.0%} like the master." + ("" if similarity >= 0.45 else " Check this is the right file."))
    return rows


def family_summary(members: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    statuses = [row["status"] for member in members for row in member.get("checks", [])]
    return {
        "versions": len(members),
        "passed": statuses.count("pass"),
        "failed": statuses.count("fail"),
        "not_verified": statuses.count("not_verified"),
    }
