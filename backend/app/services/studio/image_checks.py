"""Checks on still images (sheets and generated images) that need no AI.

Every check returns a measured value and, where the value crosses a threshold, a finding with a
severity and a suggested correction. Thresholds are deliberately conservative and marked as
"check by eye" where a measurement can only suggest a problem.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from app.services.studio.embeddings import _cv2

ASPECTS = {"9:16": 9 / 16, "4:5": 4 / 5, "1:1": 1.0, "16:9": 16 / 9, "4:3": 4 / 3, "2.39:1": 2.39}


def nearest_aspect(width: int, height: int) -> tuple[str, float]:
    ratio = width / height
    name = min(ASPECTS, key=lambda key: abs(ASPECTS[key] - ratio))
    return name, abs(ASPECTS[name] - ratio) / ASPECTS[name]


def _hex(rgb: np.ndarray) -> str:
    return "#" + "".join(f"{int(value):02x}" for value in rgb)


def dominant_colours(rgb: np.ndarray, count: int = 5) -> list[dict[str, Any]]:
    cv2 = _cv2()
    small = cv2.resize(rgb, (64, 64), interpolation=cv2.INTER_AREA).reshape(-1, 3).astype(np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    cv2.setRNGSeed(7)
    _compactness, labels, centres = cv2.kmeans(small, count, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    shares = np.bincount(labels.flatten(), minlength=count) / len(labels)
    order = np.argsort(-shares)
    return [{"hex": _hex(centres[index]), "share": round(float(shares[index]), 3)} for index in order]


def measure_image(rgb: np.ndarray, original_size: tuple[int, int] | None = None) -> dict[str, Any]:
    cv2 = _cv2()
    height, width = original_size or rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    scale = 1024 / max(gray.shape)
    working = cv2.resize(gray, (max(1, int(gray.shape[1] * scale)), max(1, int(gray.shape[0] * scale))), interpolation=cv2.INTER_AREA)
    sharpness = float(cv2.Laplacian(working, cv2.CV_64F).var())
    blurred = cv2.GaussianBlur(working, (3, 3), 0).astype(np.float64)
    residual = working.astype(np.float64) - blurred
    noise = float(np.median(np.abs(residual - np.median(residual))) * 1.4826)
    total = gray.size
    clipped_dark = float((gray <= 4).sum() / total)
    clipped_bright = float((gray >= 251).sum() / total)
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float64)
    cast_a = float(lab[..., 1].mean() - 128)
    cast_b = float(lab[..., 2].mean() - 128)
    aspect_name, aspect_error = nearest_aspect(width, height)
    return {
        "width": int(width),
        "height": int(height),
        "megapixels": round(width * height / 1_000_000, 2),
        "aspect": aspect_name if aspect_error < 0.03 else f"{width}:{height}",
        "sharpness": round(sharpness, 1),
        "noise": round(noise, 2),
        "clipped_dark_share": round(clipped_dark, 4),
        "clipped_bright_share": round(clipped_bright, 4),
        "brightness": round(float(gray.mean() / 255), 3),
        "colour_cast": {"a": round(cast_a, 1), "b": round(cast_b, 1)},
        "dominant_colours": dominant_colours(rgb),
    }


def image_findings(measures: dict[str, Any], *, label: str, target_aspect: str | None = None) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    short_side = min(measures["width"], measures["height"])
    if short_side < 720:
        findings.append({
            "code": "IMAGE_RESOLUTION_LOW", "severity": "must_fix", "area": "technical_quality",
            "title": f"{label}: resolution too low ({measures['width']}x{measures['height']})",
            "detail": "The short side is under 720 pixels, too small for production or image-to-video.",
            "fix": "Regenerate or upscale to at least 1080 pixels on the short side.", "method": "regenerate_image",
        })
    elif short_side < 1080:
        findings.append({
            "code": "IMAGE_RESOLUTION_BELOW_HD", "severity": "should_fix", "area": "technical_quality",
            "title": f"{label}: below full HD ({measures['width']}x{measures['height']})",
            "detail": "The short side is under 1080 pixels; video generated from it may look soft.",
            "fix": "Upscale to at least 1080 pixels on the short side before image-to-video.", "method": "upscale",
        })
    if measures["sharpness"] < 60:
        findings.append({
            "code": "IMAGE_SOFT", "severity": "should_fix", "area": "technical_quality",
            "title": f"{label}: image looks soft (sharpness {measures['sharpness']})",
            "detail": "Edge detail is low. Check by eye: a deliberately soft style is fine.",
            "fix": "Regenerate with a sharper focus instruction, or apply a light sharpen in editing.", "method": "edit_adjust",
            "human_check": True,
        })
    if measures["noise"] > 6:
        findings.append({
            "code": "IMAGE_NOISY", "severity": "can_accept", "area": "technical_quality",
            "title": f"{label}: visible noise (estimate {measures['noise']})",
            "detail": "Fine-grain noise is high. Check by eye: film grain may be intended.",
            "fix": "Apply noise reduction, or regenerate at a higher quality setting.", "method": "edit_adjust",
            "human_check": True,
        })
    for key, word in (("clipped_bright_share", "highlights"), ("clipped_dark_share", "shadows")):
        if measures[key] > 0.05:
            findings.append({
                "code": f"IMAGE_CLIPPED_{word.upper()}", "severity": "should_fix", "area": "lighting",
                "title": f"{label}: {round(measures[key] * 100)}% of pixels have clipped {word}",
                "detail": f"Detail is lost in the {word}.",
                "fix": f"Lower the contrast or regenerate with softer lighting to keep detail in the {word}.",
                "method": "color_adjust",
            })
    cast = measures["colour_cast"]
    if max(abs(cast["a"]), abs(cast["b"])) > 14:
        direction = ("magenta" if cast["a"] > 0 else "green") if abs(cast["a"]) >= abs(cast["b"]) else ("yellow" if cast["b"] > 0 else "blue")
        findings.append({
            "code": "IMAGE_COLOUR_CAST", "severity": "can_accept", "area": "color_grading",
            "title": f"{label}: strong {direction} colour cast",
            "detail": "The overall colour leans strongly one way. Check by eye: it may be the intended grade.",
            "fix": f"Neutralise the {direction} cast in grading if it is not intended.", "method": "color_adjust",
            "human_check": True,
        })
    if target_aspect and target_aspect in ASPECTS and measures["aspect"] != target_aspect:
        findings.append({
            "code": "IMAGE_WRONG_ASPECT", "severity": "should_fix", "area": "platform_suitability",
            "title": f"{label}: aspect {measures['aspect']}, target {target_aspect}",
            "detail": "The image does not match the target format; cropping later may cut the subject.",
            "fix": f"Regenerate or outpaint to {target_aspect}.", "method": "regenerate_image",
        })
    return findings


def image_to_video_readiness(measures: dict[str, Any], target_aspect: str | None) -> dict[str, Any]:
    items = [
        {"item": "At least 1080 pixels on the short side", "passed": min(measures["width"], measures["height"]) >= 1080},
        {"item": "Sharp enough to animate", "passed": measures["sharpness"] >= 60},
        {"item": "No large clipped highlights or shadows", "passed": max(measures["clipped_bright_share"], measures["clipped_dark_share"]) <= 0.05},
        {"item": f"Matches the target format{f' ({target_aspect})' if target_aspect else ''}",
         "passed": (measures["aspect"] == target_aspect) if target_aspect else None},
    ]
    known = [item for item in items if item["passed"] is not None]
    return {"ready": all(item["passed"] for item in known), "items": items}
