"""Correction methods, model-specific regeneration prompts and a prompt-quality check.

The tool always proposes the cheapest correction that solves the problem: an edit, a grade or a
re-mix before an AI regeneration. Prompts are laid out for the generation tool the team used; tool
features change often, so each tool's notes say what to check in its current version.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

METHODS: dict[str, dict[str, Any]] = {
    "regenerate_shot": {"label": "Regenerate the shot", "cost": "high", "generation": True},
    "regenerate_image": {"label": "Regenerate the image", "cost": "medium", "generation": True},
    "localized_fix": {"label": "Fix only the affected area (inpaint or masked regeneration)", "cost": "medium", "generation": True},
    "generate_missing_reference": {"label": "Generate the missing reference view", "cost": "medium", "generation": True},
    "replace_logo": {"label": "Replace with the approved brand asset in editing", "cost": "low", "generation": False},
    "replace_text": {"label": "Replace the text in editing", "cost": "low", "generation": False},
    "color_adjust": {"label": "Adjust colour in editing software", "cost": "low", "generation": False},
    "edit_adjust": {"label": "Adjust in editing (sharpen, crop, stabilise)", "cost": "low", "generation": False},
    "upscale": {"label": "Upscale", "cost": "low", "generation": False},
    "deflicker": {"label": "Apply deflicker, or regenerate if it persists", "cost": "low", "generation": False},
    "trim_restructure": {"label": "Trim or restructure the edit", "cost": "low", "generation": False},
    "remove_shot": {"label": "Remove or replace the shot", "cost": "low", "generation": False},
    "audio_mix": {"label": "Adjust the audio mix", "cost": "low", "generation": False},
    "regenerate_vo_line": {"label": "Regenerate or re-record the affected voice line", "cost": "medium", "generation": True},
    "rewrite": {"label": "Rewrite", "cost": "low", "generation": False},
    "rewrite_hook": {"label": "Rewrite the opening", "cost": "low", "generation": False},
    "plan_shot": {"label": "Plan the shot differently before generating", "cost": "none", "generation": False},
    "clarify_brief": {"label": "Ask the client for the missing brief details", "cost": "none", "generation": False},
    "edit_details": {"label": "Complete the asset details", "cost": "none", "generation": False},
    "other": {"label": "Other correction", "cost": "low", "generation": False},
}

# Ordered: the first pattern that matches the finding's text decides the method.
_FINDING_RULES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"\blogo\b", re.I), "replace_logo", "brand_integration"),
    (re.compile(r"\b(subtitle|caption|spelling|typo|super|on-screen text|text overlay|end card text)\b", re.I), "replace_text", "text_subtitles"),
    (re.compile(r"\bflicker", re.I), "deflicker", "visual_quality"),
    (re.compile(r"\b(colou?r|grade|grading|white balance|exposure|too dark|too bright|skin tone)\b", re.I), "color_adjust", "color_grading"),
    (re.compile(r"\b(pronunciation|mispronounc|voice ?over|vo line|narration)\b", re.I), "regenerate_vo_line", "voiceover_quality"),
    (re.compile(r"\b(music|mix|loudness|lufs|true peak|clipping|audio level|silence|noise)\b", re.I), "audio_mix", "sound_design"),
    (re.compile(r"\b(slow (opening|start)|hook|first 3 seconds|pacing|too long|dead (air|stretch)|static stretch)\b", re.I), "trim_restructure", "opening_hook"),
    (re.compile(r"\b(unnecessary|redundant|repeated) shots?\b", re.I), "remove_shot", "editing_transitions"),
    (re.compile(r"\b(product|packag|label|bottle|device|control panel)\b.{0,60}\b(shape|changes?|morph|wrong|distort|differs?)\b", re.I), "regenerate_shot", "product_accuracy"),
    (re.compile(r"\b(face|character|identity|wardrobe|costume|hair)\b.{0,60}\b(changes?|drift|differs?|inconsistent|swap)\b", re.I), "localized_fix", "character_consistency"),
    (re.compile(r"\b(hand|finger|limb|anatomy|morph|melt|warp|artifact)\b", re.I), "localized_fix", "visual_quality"),
    (re.compile(r"\b(background|location|set|room|lighting direction)\b.{0,60}\b(changes?|differs?|inconsistent)\b", re.I), "regenerate_shot", "location_consistency"),
)

AREA_LABELS = {
    "opening_hook": "Opening hook", "character_consistency": "Character consistency", "product_accuracy": "Product accuracy",
    "color_grading": "Colour grading", "voiceover_quality": "Voiceover", "sound_design": "Sound and mix",
    "text_subtitles": "Text and subtitles", "brand_integration": "Brand and logo", "visual_quality": "Visual quality and artifacts",
    "location_consistency": "Location consistency", "editing_transitions": "Editing", "technical_quality": "Technical quality",
    "production_completeness": "Reference completeness", "pacing": "Pacing", "loudness_technical": "Loudness",
    "noise_artifacts": "Noise and clipping", "creative_originality": "Originality", "brief_alignment": "Brief",
    "production_feasibility": "AI feasibility", "platform_suitability": "Platform fit", "lighting": "Lighting",
    "cta_effectiveness": "Call to action", "message_clarity": "Message clarity", "other": "Other",
}


def method_for_finding(text: str, *, ai_generated_shot: bool = False, duration_seconds: float | None = None) -> tuple[str, str]:
    for pattern, method, area in _FINDING_RULES:
        if pattern.search(text):
            if method == "localized_fix" and duration_seconds is not None and duration_seconds > 2.0:
                method = "regenerate_shot"  # a problem that lasts several seconds is not a local patch
            if method in {"localized_fix", "regenerate_shot"} and not ai_generated_shot:
                method = "edit_adjust" if area == "visual_quality" else "remove_shot" if method == "regenerate_shot" else method
            return method, area
    return ("regenerate_shot" if ai_generated_shot else "edit_adjust"), "other"


def method_for_parameter(parameter_id: str) -> tuple[str, str]:
    table = {
        "opening_hook": "trim_restructure", "attract": "trim_restructure", "pacing_retention": "trim_restructure",
        "color_grading": "color_adjust", "voiceover_quality": "regenerate_vo_line", "pronunciation": "regenerate_vo_line",
        "sound_design": "audio_mix", "mix_balance": "audio_mix", "loudness_technical": "audio_mix",
        "text_subtitles": "replace_text", "typography_logo": "replace_text", "brand_integration": "replace_logo",
        "character_consistency": "regenerate_shot", "product_accuracy": "regenerate_shot", "location_consistency": "regenerate_shot",
        "visual_quality": "localized_fix", "anatomy": "localized_fix", "editing_transitions": "trim_restructure",
        "cta_effectiveness": "replace_text", "direct": "replace_text",
    }
    method = table.get(parameter_id, "rewrite" if parameter_id in {"brief_alignment", "story_structure", "message_clarity"} else "other")
    return method, parameter_id


# --- model-specific prompts -------------------------------------------------------------------

MODELS: dict[str, dict[str, Any]] = {
    "seedance": {"label": "Seedance", "kind": "video", "negative_field": False,
                 "note": "Describe subject, action and camera in plain sentences; attach the approved reference images as image references."},
    "kling": {"label": "Kling", "kind": "video", "negative_field": True,
              "note": "Paste the 'Avoid' list into Kling's negative prompt field; keep the main prompt to what should appear."},
    "veo": {"label": "Veo", "kind": "video", "negative_field": True,
            "note": "Veo responds to cinematic language (shot size, lens, movement, light). Use the negative prompt field for the 'Avoid' list."},
    "sora": {"label": "Sora", "kind": "video", "negative_field": False,
             "note": "Write it as one clear shot description; state what must stay identical to the reference."},
    "runway": {"label": "Runway", "kind": "video", "negative_field": False,
               "note": "With an input image, the image sets the look: keep the prompt about motion and camera, and keep it short."},
    "flux": {"label": "Flux", "kind": "image", "negative_field": False,
             "note": "Flux does not use a negative prompt: describe the wanted result precisely instead of listing what to avoid."},
    "other": {"label": "Other tool", "kind": "any", "negative_field": True, "note": "Check whether your tool has a negative prompt field."},
}

DEFAULT_AVOID = ["morphing", "flicker", "warped hands or fingers", "distorted logo or text", "sudden changes in face, wardrobe or product shape"]


def build_correction_prompt(
    model: str,
    *,
    problem: str,
    correction: str,
    original_prompt: str | None = None,
    keep_unchanged: Sequence[str] = (),
    references: Sequence[str] = (),
    duration_seconds: float | None = None,
    camera: str | None = None,
    aspect: str | None = None,
    style: str | None = None,
    avoid: Sequence[str] = (),
) -> dict[str, Any]:
    spec = MODELS.get(model, MODELS["other"])
    avoid_list = list(dict.fromkeys([*avoid, *DEFAULT_AVOID]))
    keep = list(dict.fromkeys(keep_unchanged))
    base = (original_prompt or "").strip()
    reference_text = ("Use the approved references as the primary visual source: " + ", ".join(references) + ". ") if references else ""
    keep_text = ("Keep exactly as in the original: " + ", ".join(keep) + ". ") if keep else ""
    fix_text = f"Correct this: {problem.rstrip('.')}. {correction.rstrip('.')}. "
    shot_bits = [bit for bit in (
        f"{aspect} frame" if aspect else None,
        f"{duration_seconds:.0f}-second shot" if duration_seconds and spec["kind"] != "image" else None,
        f"camera: {camera}" if camera else None,
        f"style: {style}" if style else None,
    ) if bit]
    shot_text = ("; ".join(shot_bits) + ". ") if shot_bits else ""
    if model == "runway":
        prompt = f"{base + ' ' if base else ''}{shot_text}{keep_text}{fix_text}Smooth, natural motion only.".strip()
    elif model == "veo":
        prompt = f"{reference_text}{base + ' ' if base else ''}{shot_text}{keep_text}{fix_text}Cinematic, physically plausible motion and lighting.".strip()
    elif model == "flux":
        positive_avoid = "clean, correct anatomy, crisp accurate text and logos, consistent identity and product shape"
        prompt = f"{reference_text}{base + ' ' if base else ''}{shot_text}{keep_text}{fix_text}Render with {positive_avoid}.".strip()
    else:
        prompt = f"{reference_text}{base + ' ' if base else ''}{shot_text}{keep_text}{fix_text}".strip()
    negative = ", ".join(avoid_list)
    if not spec["negative_field"] and model != "flux":
        prompt = f"{prompt} Avoid {negative}."
    return {
        "model": model,
        "model_label": spec["label"],
        "prompt": re.sub(r"\s+", " ", prompt),
        "negative_prompt": negative if spec["negative_field"] else None,
        "note": spec["note"],
    }


def inpainting_instructions(area_description: str, keep_unchanged: Sequence[str]) -> str:
    keep = ", ".join(keep_unchanged) or "everything outside the mask"
    return (
        f"Mask only {area_description}, with a small margin. Regenerate inside the mask using the approved reference; "
        f"keep {keep} unchanged. Match the light direction and grain of the surrounding image, then check the edge of the mask at 100% zoom."
    )


# --- prompt-quality analyser -------------------------------------------------------------------

_CHECKS: tuple[tuple[str, str, re.Pattern[str], bool], ...] = (
    ("subject", "Who or what is in the shot", re.compile(r"\b(man|woman|girl|boy|student|person|people|character|product|bottle|phone|car|logo|\w+er)\b", re.I), True),
    ("action", "What happens", re.compile(r"\b\w+(s|ing)\b.{0,40}\b(towards?|into|across|at|with|on|up|down|through)\b|\b(walks?|holds?|smiles?|turns?|looks?|opens?|pours?|runs?|sits?|stands?)\b", re.I), True),
    ("setting", "Where it happens", re.compile(r"\b(in|at|inside|outside|on)\s+(a|an|the)\s+\w+|\b(studio|room|street|office|campus|kitchen|park|background)\b", re.I), True),
    ("camera", "Shot size and camera movement", re.compile(r"\b(close-?up|wide|medium|macro|overhead|top-down|dolly|pan|tilt|tracking|handheld|static|zoom|orbit|crane|lens|\d+\s?mm)\b", re.I), True),
    ("lighting", "Lighting", re.compile(r"\b(light|lighting|lit|sunlight|daylight|golden hour|soft box|backlit|rim light|shadows?|neon)\b", re.I), True),
    ("style", "Visual style", re.compile(r"\b(photorealistic|cinematic|realistic|3d|anime|illustrat|film grain|documentary|commercial|style)\b", re.I), False),
    ("format", "Format or duration", re.compile(r"\b(9:16|16:9|1:1|4:5|vertical|horizontal|\d+\s*(s|sec|seconds))\b", re.I), False),
    ("references", "Reference images named", re.compile(r"\b(reference|ref\b|sheet|attached|same (character|product|location))", re.I), False),
)
_VAGUE = re.compile(r"\b(nice|beautiful|good|amazing|awesome|cool|stunning|epic|perfect)\b", re.I)
_CONFLICTS = (
    (re.compile(r"\bstatic\b", re.I), re.compile(r"\b(pan|dolly|tracking|orbit|zoom)\b", re.I), "‘static’ and a moving camera"),
    (re.compile(r"\b(day|daylight|sunny)\b", re.I), re.compile(r"\b(night|moonlight)\b", re.I), "day and night"),
    (re.compile(r"\bclose-?up\b", re.I), re.compile(r"\bwide shot\b", re.I), "close-up and wide shot"),
)


def analyse_prompt(prompt: str, *, model: str = "other", references_attached: bool = False) -> dict[str, Any]:
    text = (prompt or "").strip()
    spec = MODELS.get(model, MODELS["other"])
    items = []
    for key, label, pattern, important in _CHECKS:
        if key == "format" and spec["kind"] == "image":
            pattern = re.compile(r"\b(9:16|16:9|1:1|4:5|vertical|horizontal|square|portrait|landscape)\b", re.I)
        present = bool(pattern.search(text)) or (key == "references" and references_attached)
        items.append({"element": key, "label": label, "present": present, "important": important})
    suggestions = [f"Add {item['label'].lower()}." for item in items if not item["present"]]
    vague = sorted({match.group(0).lower() for match in _VAGUE.finditer(text)})
    if vague:
        suggestions.append("Replace vague words (" + ", ".join(vague) + ") with concrete visual detail.")
    for first, second, label in _CONFLICTS:
        if first.search(text) and second.search(text):
            suggestions.append(f"The prompt mixes {label}; choose one.")
    words = len(text.split())
    if words < 15:
        suggestions.append("The prompt is very short; describe subject, action, setting, camera and light.")
    if words > 220:
        suggestions.append("The prompt is very long; generators tend to ignore later details. Keep the essentials first.")
    if not spec["negative_field"] and re.search(r"\b(no|don't|do not|without|avoid)\b", text, re.I) and model == "flux":
        suggestions.append("Flux has no negative prompt; ‘no X’ can make X appear. Describe what you want instead.")
    score = round(10 * (sum(2 if item["important"] else 1 for item in items if item["present"])
                       / sum(2 if item["important"] else 1 for item in items)), 1)
    score = max(0.0, score - 0.5 * len(vague) - (1.0 if words < 15 else 0))
    return {"score": round(score, 1), "items": items, "suggestions": suggestions, "word_count": words, "model": model}


def estimate_cost(method: str, model: str | None, duration_seconds: float | None, rates: dict[str, Any]) -> float | None:
    """Cost of one regeneration from the team's own rates; None when no rate is set."""
    if not METHODS.get(method, {}).get("generation") or not model:
        return None
    rate = rates.get(model) if isinstance(rates, dict) else None
    if not isinstance(rate, dict):
        return None
    if isinstance(rate.get("per_second"), (int, float)) and duration_seconds:
        return round(float(rate["per_second"]) * max(1.0, duration_seconds), 2)
    if isinstance(rate.get("per_image"), (int, float)):
        return round(float(rate["per_image"]), 2)
    if isinstance(rate.get("per_generation"), (int, float)):
        return round(float(rate["per_generation"]), 2)
    return None


def training_suggestions(areas: Iterable[str]) -> list[dict[str, str]]:
    library = {
        "opening_hook": "Hook writing: state the product, problem or result in the first 3 seconds; review 5 winning hooks from the library.",
        "character_consistency": "Reference discipline: generate from locked character sheets only, and keep clips short.",
        "product_accuracy": "Product shots: use the product sheet as the primary reference; composite real packshots for close-ups.",
        "color_grading": "Grading: match shots to one reference frame; check skin tones on a scope.",
        "voiceover_quality": "Voiceover: check brand and product pronunciations before generating; use a pronunciation list.",
        "sound_design": "Mixing: keep voice 6 to 10 dB above music; normalise to the delivery loudness.",
        "text_subtitles": "On-screen text: copy text from the approved script; check platform safe zones.",
        "visual_quality": "Artifacts: inspect hands, faces and text at 100% before export; use inpainting for local faults.",
        "brand_integration": "Branding: show the brand early, using the approved logo files from the brand kit.",
        "pacing": "Pacing: remove dead air; cut on action.",
        "production_completeness": "Reference sheets: complete every required view before production starts.",
    }
    return [{"area": area, "suggestion": library[area]} for area in areas if area in library]
