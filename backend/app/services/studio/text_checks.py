"""Checks on ideas, scripts and briefs that need no AI."""

from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

from app.services.intelligence.script_check import check_script, parse_script

# --- creative brief analyser -------------------------------------------------------------------

BRIEF_FIELDS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("brand", "Brand or client", re.compile(r"\b(brand|client|company)\b", re.I)),
    ("objective", "Business objective", re.compile(r"\b(objective|goal|leads?|sales|awareness|installs?|sign-?ups?|enrol)", re.I)),
    ("audience", "Target audience", re.compile(r"\b(audience|target|for (students|parents|women|men|customers|buyers)|aged?\s*\d)", re.I)),
    ("deliverables", "Deliverables and formats", re.compile(r"\b(deliverables?|formats?|9:16|16:9|1:1|reels?|cut-?downs?|versions?)\b", re.I)),
    ("platform", "Platforms", re.compile(r"\b(meta|instagram|facebook|youtube|tv|broadcast|linkedin|tiktok|ott|platforms?)\b", re.I)),
    ("duration", "Duration", re.compile(r"\b\d+\s*(s|sec|secs|seconds|min|minutes)\b|\bduration\b", re.I)),
    ("message", "Key message or offer", re.compile(r"\b(message|offer|proposition|benefit|usp|key point)\b", re.I)),
    ("cta", "Call to action", re.compile(r"\b(cta|call to action|apply|buy|book|download|visit|sign up|enquire)\b", re.I)),
    ("mandatories", "Mandatories (logo, disclaimers, legal)", re.compile(r"\b(mandator|disclaimer|legal|logo|must (show|include))", re.I)),
    ("language", "Language", re.compile(r"\b(english|hindi|telugu|hinglish|tamil|language)\b", re.I)),
    ("references", "References or examples", re.compile(r"\b(reference|example|mood ?board|like the|inspired by)\b", re.I)),
    ("deadline", "Deadline", re.compile(r"\b(deadline|due|launch date|by \d{1,2}|\d{1,2}\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))", re.I)),
)


def analyse_brief(text: str | None) -> dict[str, Any]:
    content = text or ""
    present, missing = [], []
    for key, label, pattern in BRIEF_FIELDS:
        (present if pattern.search(content) else missing).append({"field": key, "label": label})
    return {
        "present": present,
        "missing": missing,
        "complete_share": round(len(present) / len(BRIEF_FIELDS), 2),
        "questions": [f"What is the {item['label'].lower()}?" for item in missing],
    }


# --- AI-generation difficulty -------------------------------------------------------------------

AI_DIFFICULTY_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("crowd", re.compile(r"\b(crowd|audience|students (walk|run)|classroom full|many people|busy (street|market))\b", re.I),
     "Crowds: faces and bodies in the background often warp or repeat."),
    ("hands_objects", re.compile(r"\b(hands?|holds?|holding|picks? up|types?|typing|writes?|writing|pours?|eats?|eating)\b", re.I),
     "Hands touching objects: fingers often merge with the object."),
    ("on_screen_text", re.compile(r"\b(sign|poster|banner|screen shows|text on|reads?|whiteboard|label|logo on)\b", re.I),
     "Readable text inside the shot: generators often garble letters. Add it in editing instead."),
    ("fast_action", re.compile(r"\b(runs?|running|jumps?|dances?|dancing|fights?|chase|spins?)\b", re.I),
     "Fast motion: limbs and faces can morph between frames."),
    ("multiple_characters", re.compile(r"\b(together|group|friends|family|team|both|three of them)\b", re.I),
     "Several characters in one shot: identities can drift or swap."),
    ("liquids_physics", re.compile(r"\b(water|rain|pour|splash|fire|smoke|cloth|hair blowing|glass breaks?)\b", re.I),
     "Liquids, fire or cloth: physics often looks wrong."),
    ("product_close_up", re.compile(r"\b(close-?up of (the )?(product|phone|bottle|pack|box|shoe|ac|remote)|product shot|packshot)\b", re.I),
     "Product close-ups: logos and labels must match the product sheet exactly; plan a real packshot or composite."),
    ("long_take", re.compile(r"\b(one take|continuous shot|long take|follows? (her|him|them) through)\b", re.I),
     "Long continuous takes: consistency drops as clips get longer; break into shorter shots."),
)


def ai_difficulty(text: str) -> list[dict[str, str]]:
    return [{"risk": key, "advice": advice} for key, pattern, advice in AI_DIFFICULTY_RULES if pattern.search(text)]


# --- scene breakdown and shot list --------------------------------------------------------------

_SCENE_HEADING = re.compile(r"^\s*(SCENE\s*\d+|(INT|EXT)\.?[ /]|\[\s*\d+\s*[-–]\s*\d+\s*s\s*\])", re.I)


def scene_breakdown(text: str, language: str = "English") -> list[dict[str, Any]]:
    """Split a script into scenes (by headings, or by timestamps) and turn each line into a shot."""
    parsed = parse_script(text, language)
    raw_lines = text.splitlines()
    scenes: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in parsed.lines:
        source = raw_lines[line.number - 1] if 0 < line.number <= len(raw_lines) else line.text
        if current is None or (_SCENE_HEADING.match(source) and current["lines"]):
            current = {"scene": len(scenes) + 1, "heading": source.strip()[:120] if _SCENE_HEADING.match(source) else f"Scene {len(scenes) + 1}",
                       "start": line.start, "end": line.end, "lines": [], "shots": []}
            scenes.append(current)
        current["lines"].append({"number": line.number, "kind": line.kind, "text": line.text})
        current["end"] = max(current["end"], line.end)
    for scene in scenes:
        visuals = [item for item in scene["lines"] if item["kind"] == "direction"]
        spoken = [item for item in scene["lines"] if item["kind"] == "spoken"]
        supers = [item for item in scene["lines"] if item["kind"] == "on_screen"]
        sources = visuals or spoken
        for index, item in enumerate(sources, start=1):
            scene["shots"].append({
                "shot": f"{scene['scene']}.{index}",
                "visual": item["text"] if item in visuals else "Coverage of the speaker",
                "audio": spoken[index - 1]["text"] if index - 1 < len(spoken) else None,
                "on_screen_text": supers[index - 1]["text"] if index - 1 < len(supers) else None,
                "ai_risks": [risk["risk"] for risk in ai_difficulty(item["text"])],
            })
        scene["duration"] = round(scene["end"] - scene["start"], 1)
        scene["ai_risks"] = sorted({risk for shot in scene["shots"] for risk in shot["ai_risks"]})
    return scenes


# --- similarity with Articog's past work --------------------------------------------------------

_STOP = set("a an the and or but of to in on for with at by from is are was were be been this that it its as we our you your they their".split())


def _tokens(text: str) -> set[str]:
    return {word for word in re.findall(r"[\w']+", text.casefold()) if len(word) > 2 and word not in _STOP}


def similar_work(text: str, others: Iterable[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
    mine = _tokens(text)
    results = []
    for other in others:
        theirs = _tokens(other.get("text") or "")
        if not mine or not theirs:
            continue
        overlap = len(mine & theirs) / len(mine | theirs)
        if overlap >= 0.12:
            results.append({**{key: other.get(key) for key in ("id", "title", "project_name", "stage")}, "similarity": round(overlap, 3),
                            "shared_words": sorted(mine & theirs)[:12]})
    return sorted(results, key=lambda item: -item["similarity"])[:limit]


# --- the stage checks -------------------------------------------------------------------------

def idea_checks(text: str, *, brief: str | None, past_work: Sequence[dict[str, Any]]) -> dict[str, Any]:
    words = len(re.findall(r"[\w']+", text))
    findings: list[dict[str, Any]] = []
    if words < 40:
        findings.append({"code": "IDEA_TOO_THIN", "severity": "should_fix", "area": "production_feasibility",
                         "title": f"The idea is only {words} words", "detail": "Too little to judge the hook, story and visuals.",
                         "fix": "Describe the opening, the story, the key visuals and the ending in a few sentences each.", "method": "rewrite"})
    brief_result = analyse_brief(brief)
    if brief_result["missing"]:
        findings.append({"code": "BRIEF_INCOMPLETE", "severity": "should_fix" if len(brief_result["missing"]) > 3 else "can_accept",
                         "area": "brief_alignment", "title": f"The brief is missing {len(brief_result['missing'])} item(s)",
                         "detail": ", ".join(item["label"] for item in brief_result["missing"]),
                         "fix": "Ask the client: " + " ".join(brief_result["questions"][:4]), "method": "clarify_brief"})
    similar = similar_work(text, past_work)
    if similar and similar[0]["similarity"] >= 0.3:
        findings.append({"code": "IDEA_SIMILAR_TO_PAST_WORK", "severity": "should_fix", "area": "creative_originality",
                         "title": f"Very similar to “{similar[0]['title']}”", "detail": "Shared ideas: " + ", ".join(similar[0]["shared_words"][:8]),
                         "fix": "Change the angle, setting or hook so it does not repeat past work.", "method": "rewrite"})
    risks = ai_difficulty(text)
    return {"word_count": words, "brief": brief_result, "similar_work": similar, "ai_risks": risks, "findings": findings}


def script_checks(
    text: str,
    *,
    video_type: str,
    language: str,
    brand_kit: dict[str, Any] | None,
    target_seconds: float | None,
    past_work: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    kit = brand_kit or {}
    result = check_script(
        text,
        video_type=video_type,
        language=language,
        brand_names=kit.get("brand_names") or [],
        target_seconds=target_seconds,
        required_disclaimers=kit.get("required_disclaimers") or [],
        banned_terms=kit.get("banned_terms") or [],
        allowed_claims=kit.get("allowed_claims") or [],
    )
    method_for = {"hook": "rewrite_hook", "story_format": "rewrite_hook", "length": "trim_restructure", "pace": "trim_restructure"}
    findings = [
        {"code": f"SCRIPT_{item['check'].upper()}", "severity": "should_fix" if item["severity"] == "consider" else item["severity"],
         "area": item["check"], "title": item["title"], "detail": item["detail"], "line": item.get("line"),
         "start_seconds": item.get("estimated_seconds"), "fix": item["detail"], "method": method_for.get(item["check"], "rewrite")}
        for item in result["findings"]
        if item["severity"] in {"must_fix", "should_fix", "consider"}
    ]
    scenes = scene_breakdown(text, language)
    risky = [scene for scene in scenes if scene["ai_risks"]]
    for scene in risky[:5]:
        findings.append({"code": "SCRIPT_AI_RISK", "severity": "can_accept", "area": "production_feasibility",
                         "title": f"{scene['heading']}: hard to keep consistent in AI generation",
                         "detail": "; ".join(advice["advice"] for advice in ai_difficulty(" ".join(line["text"] for line in scene["lines"])))[:600],
                         "fix": "Plan these shots carefully: shorter clips, locked references, or text and packshots added in editing.",
                         "method": "plan_shot", "start_seconds": scene["start"]})
    return {
        "script_check": result,
        "estimated_seconds": result.get("estimated_duration_seconds"),
        "scenes": scenes,
        "shot_count": sum(len(scene["shots"]) for scene in scenes),
        "similar_work": similar_work(text, past_work),
        "findings": findings,
    }
