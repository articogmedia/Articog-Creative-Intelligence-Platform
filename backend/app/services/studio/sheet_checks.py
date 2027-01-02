"""Checks on character, location and prop/product sheets that need no AI.

Each image in a sheet is tagged with the view it shows. The tool checks that every view production
needs is there, writes a generation prompt for each missing view, measures each image, and compares
the colour palettes of the views, because a wardrobe or product colour that changes between views
usually changes again in every generated shot.
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

REQUIRED_VIEWS: dict[str, list[tuple[str, str]]] = {
    "character_sheet": [
        ("front", "Front view, full body"), ("side", "Side profile"), ("back", "Rear view"),
        ("three_quarter", "Three-quarter view"), ("face_close_up", "Face close-up"), ("expressions", "Expression set"),
    ],
    "location_sheet": [
        ("wide", "Wide establishing view"), ("reverse", "Reverse angle"), ("medium", "Medium view of the main action area"),
        ("detail", "Detail of key props or surfaces"),
    ],
    "prop_sheet": [
        ("front", "Front"), ("back", "Back"), ("side", "Side"), ("logo_close_up", "Logo or label close-up"),
        ("in_hand", "Held by a person, to show scale"),
    ],
}
OPTIONAL_VIEWS: dict[str, list[tuple[str, str]]] = {
    "character_sheet": [("hands", "Hands reference"), ("outfit_detail", "Outfit and accessory detail")],
    "location_sheet": [("night", "Night or alternative lighting"), ("overhead", "Overhead layout")],
    "prop_sheet": [("top", "Top"), ("packaging", "Packaging"), ("in_use", "Product in use")],
}


def view_options(stage: str) -> list[dict[str, Any]]:
    return [{"view": key, "label": label, "required": True} for key, label in REQUIRED_VIEWS.get(stage, [])] + [
        {"view": key, "label": label, "required": False} for key, label in OPTIONAL_VIEWS.get(stage, [])
    ]


def missing_view_prompt(stage: str, view_label: str, details: dict[str, Any]) -> str:
    name = details.get("name") or details.get("title") or "the subject"
    description = (details.get("description") or "").strip()
    style = (details.get("style") or "photorealistic").strip()
    base = {
        "character_sheet": (
            f"{view_label} of {name}, the same character as in the attached approved reference images. "
            f"{description + ' ' if description else ''}Keep the exact face, age, skin tone, hairstyle, wardrobe, "
            "accessories and body proportions. Neutral pose, even studio lighting, plain light grey background, "
            f"{style}, sharp focus, no text."
        ),
        "location_sheet": (
            f"{view_label} of {name}, the same location as in the attached approved reference images. "
            f"{description + ' ' if description else ''}Keep the architecture, layout, materials, colour palette, "
            f"props and light direction identical. Eye-level camera, no people, {style}, sharp focus, no text."
        ),
        "prop_sheet": (
            f"{view_label} of {name}, the exact product in the attached approved reference images. "
            f"{description + ' ' if description else ''}Keep the exact shape, proportions, colours, materials, logo, "
            f"label text and button placement. Plain white background, soft even light, {style}, sharp focus."
        ),
    }
    return base.get(stage, f"{view_label} of {name}, matching the attached references exactly.")


def _palette_vector(colours: Sequence[dict[str, Any]]) -> np.ndarray:
    histogram = np.zeros(64)
    for colour in colours:
        value = colour["hex"].lstrip("#")
        r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
        histogram[(r // 64) * 16 + (g // 64) * 4 + (b // 64)] += colour["share"]
    return histogram / (histogram.sum() or 1)


def sheet_findings(stage: str, views: dict[str, str], measures: dict[str, dict[str, Any]], details: dict[str, Any],
                   labels: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    tagged = set(views.values())
    required = REQUIRED_VIEWS.get(stage, [])
    missing = [(key, label) for key, label in required if key not in tagged]
    for key, label in missing:
        findings.append({
            "code": "SHEET_VIEW_MISSING", "severity": "must_fix" if key in {"front", "wide", "logo_close_up"} else "should_fix",
            "area": "production_completeness", "title": f"Missing view: {label}",
            "detail": "Without this view, generated shots from this angle will drift from the reference.",
            "fix": "Generate the missing view with the prompt below, using the existing views as references.",
            "method": "generate_missing_reference", "prompt": missing_view_prompt(stage, label, details), "view": key,
        })
    untagged = [asset_id for asset_id in measures if asset_id not in views]
    if untagged:
        findings.append({
            "code": "SHEET_VIEW_UNTAGGED", "severity": "can_accept", "area": "reference_clarity",
            "title": f"{len(untagged)} image(s) have no view tag",
            "detail": "Tag each image (front, side and so on) so completeness can be checked.",
            "fix": "Choose the view for each image.", "method": "edit_details",
        })
    pairs: list[dict[str, Any]] = []
    asset_ids = [asset_id for asset_id in measures if "dominant_colours" in measures[asset_id]]
    for index, first in enumerate(asset_ids):
        for second in asset_ids[index + 1:]:
            a = _palette_vector(measures[first]["dominant_colours"])
            b = _palette_vector(measures[second]["dominant_colours"])
            overlap = float(np.minimum(a, b).sum())
            pairs.append({"first": first, "second": second, "palette_overlap": round(overlap, 3)})
    if stage in {"character_sheet", "prop_sheet"}:
        for pair in pairs:
            if pair["palette_overlap"] < 0.35:
                findings.append({
                    "code": "SHEET_PALETTE_MISMATCH", "severity": "should_fix",
                    "area": "clothing" if stage == "character_sheet" else "color_accuracy",
                    "title": f"Colours differ between {labels.get(pair['first'], 'one view')} and {labels.get(pair['second'], 'another view')}",
                    "detail": f"Only {round(pair['palette_overlap'] * 100)}% of the colour palette is shared. Check by eye: "
                              "a different background can cause this too.",
                    "fix": "Make the wardrobe or product colours identical in every view; regenerate the view that is off.",
                    "method": "regenerate_image", "human_check": True,
                })
    summary = {
        "required_views": [{"view": key, "label": label, "present": key in tagged} for key, label in required],
        "missing_views": [key for key, _ in missing],
        "palette_pairs": pairs,
        "complete": not missing,
    }
    return findings, summary
