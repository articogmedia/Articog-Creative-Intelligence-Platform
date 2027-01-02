"""Second-by-second drop-off risk, with real retention overlaid when available."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

MAX_RISK = 3.0


def _values(checks: Sequence[Mapping[str, Any]], check_id: str) -> Mapping[str, Any]:
    item = next((check for check in checks if check.get("check_id") == check_id), None)
    values = (item or {}).get("measured_values")
    return values if isinstance(values, Mapping) else {}


def _intervals(values: Mapping[str, Any]) -> list[tuple[float, float]]:
    result = []
    for item in values.get("intervals") or []:
        if isinstance(item, Mapping):
            start = item.get("start_seconds", item.get("start"))
            end = item.get("end_seconds", item.get("end"))
            if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start:
                result.append((float(start), float(end)))
    return result


def risk_curve(
    duration: float | None,
    check_results: Sequence[Mapping[str, Any]],
    findings: Sequence[Mapping[str, Any]],
    retention: Sequence[Mapping[str, float]] = (),
) -> dict[str, Any]:
    if not duration or not math.isfinite(duration) or duration <= 0:
        return {"seconds": [], "retention": list(retention), "status": "not_verified",
                "message": "The video length is unknown."}
    count = int(math.ceil(duration))
    risk = [0.0] * count
    reasons: list[list[str]] = [[] for _ in range(count)]

    def add(start: float, end: float, amount: float, reason: str) -> None:
        first = max(0, int(math.floor(start)))
        last = min(count - 1, int(math.ceil(max(end, start + 0.01))) - 1)
        for second in range(first, last + 1):
            risk[second] += amount
            if reason not in reasons[second]:
                reasons[second].append(reason)

    for check_id, label in (("black_frames", "black frames"), ("frozen_frames", "frozen picture"), ("silence", "silence")):
        for start, end in _intervals(_values(check_results, check_id)):
            add(start, end, 1.5, label)

    notes = _values(check_results, "attention_risk").get("notes") or []
    for note in notes:
        if not isinstance(note, Mapping) or note.get("assessment") != "attention_risk":
            continue
        start, end = note.get("start_seconds"), note.get("end_seconds")
        if isinstance(start, (int, float)) and isinstance(end, (int, float)):
            add(float(start), float(end), 1.0, str(note.get("dimension", "attention")).replace("_", " "))

    for finding in findings:
        severity = finding.get("severity")
        if severity not in {"must_fix", "should_fix"} or finding.get("decision") in {"rejected", "intentional"}:
            continue
        start, end = finding.get("start_seconds"), finding.get("end_seconds")
        if isinstance(start, (int, float)) and isinstance(end, (int, float)):
            if end - start > duration * 0.8:
                continue  # whole-video findings (for example loudness) do not point at a moment
            add(float(start), float(end), 1.0 if severity == "must_fix" else 0.5, str(finding.get("title") or severity)[:60])

    rhythm = _values(check_results, "motion_cut_rhythm")
    motion = rhythm.get("motion_per_second")
    cuts = [float(value) for value in rhythm.get("cut_timestamps") or [] if isinstance(value, (int, float))]
    if isinstance(motion, list) and len(motion) >= 3:
        numbers = [float(value) for value in motion if isinstance(value, (int, float))]
        if numbers:
            low = sorted(numbers)[max(0, len(numbers) // 5 - 1)]
            run_start = None
            for second, value in enumerate(numbers[:count]):
                quiet = value <= low and not any(second <= cut < second + 1 for cut in cuts)
                if quiet and run_start is None:
                    run_start = second
                if (not quiet or second == len(numbers[:count]) - 1) and run_start is not None:
                    run_end = second if not quiet else second + 1
                    if run_end - run_start >= 3:
                        add(run_start, run_end, 0.5, "static stretch, no cut")
                    run_start = None
        hook_score = rhythm.get("hook_motion_score")
        if isinstance(hook_score, (int, float)) and hook_score < 20:  # 0–100 scale
            add(0, min(3, duration), 0.5, "little movement in the opening")

    points = [
        {"second": second, "risk": round(min(MAX_RISK, value), 2), "reasons": reasons[second]}
        for second, value in enumerate(risk)
    ]
    return {
        "status": "ok",
        "duration_seconds": round(duration, 2),
        "max_risk": MAX_RISK,
        "seconds": points,
        "retention": list(retention),
        "message": (
            "Risk is built from this review's findings and measurements, not a viewer prediction."
            + (" Real retention from posted results is shown for comparison." if retention else "")
        ),
    }
