"""Articog quality benchmark engine.

The AI (or a creative director) rates each rubric parameter; this module, not the AI, decides the
overall score, the status and whether the asset clears Articog's benchmark. Rules:

* The overall weighted score must reach the benchmark (8.5/10 by default).
* Every applicable mandatory parameter must reach the benchmark on its own, so a high overall score
  never hides a weak mandatory parameter.
* A parameter that could not be verified never counts as passed.
* A parameter that is genuinely not applicable is left out, with its documented reason.

In advisory mode the result is shown but does not block approval; in enforced mode approval is
blocked until the benchmark is met.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Sequence

DEFAULT_BENCHMARK = 8.5
BENCHMARK_MIN = 5.0
BENCHMARK_MAX = 10.0

# The general 0-10 ladder. A criterion's own anchors take precedence where it has them.
GENERAL_ANCHORS_10: dict[str, str] = {
    "0": "Absent, or contradicts the brief or the approved references.",
    "2": "Fundamental failure: the parameter does not do its job at all.",
    "4": "Major weakness that a viewer or client would notice immediately.",
    "6": "Partly meets the requirement; several clear weaknesses.",
    "8": "Meets the requirement with one noticeable weakness.",
    "9": "Fully meets the requirement; only minor polish left.",
    "10": "Exemplary; could be used as an Articog benchmark example.",
}
GENERAL_ANCHORS_4: dict[str, str] = {
    "0": "Unacceptable / absent",
    "1": "Major weakness",
    "2": "Partly meets brief",
    "3": "Meets brief",
    "4": "Excellent",
}

# Score bands on the 0-10 scale. "Passed" starts at the configured benchmark.
STATUS_BANDS: tuple[tuple[float, str, str], ...] = (
    (9.5, "exceptional", "Eligible for the internal benchmark library"),
    (9.0, "excellent", "Eligible for approval"),
)


def rating_scale_labels(scale: int) -> dict[str, str]:
    return dict(GENERAL_ANCHORS_10 if scale == 10 else GENERAL_ANCHORS_4)


def rating_is_valid(rating: object, scale: int) -> bool:
    if isinstance(rating, bool) or not isinstance(rating, (int, float)):
        return False
    value = float(rating)
    if value != value or value < 0 or value > scale:  # NaN or out of range
        return False
    if scale == 4:
        return value.is_integer()
    return (value * 2).is_integer()


def to_ten(rating: float, scale: int) -> float:
    return round(float(rating) * 10 / scale, 2)


def status_for_score(score: float | None, benchmark: float = DEFAULT_BENCHMARK) -> dict[str, str]:
    if score is None:
        return {"status": "not_verified", "label": "Not verified", "action": "Complete the missing checks"}
    if score >= benchmark:
        for threshold, status, action in STATUS_BANDS:
            if score >= threshold and threshold >= benchmark:
                return {"status": status, "label": status.capitalize(), "action": action}
        return {"status": "passed", "label": "Passed", "action": "Eligible for approval"}
    if score >= max(benchmark - 1.0, 6.0):
        return {"status": "below_benchmark", "label": "Below benchmark", "action": "Targeted revisions required"}
    if score >= 6.0:
        return {"status": "major_revision", "label": "Major revision", "action": "Significant corrections required"}
    return {"status": "rejected", "label": "Rejected", "action": "Rework or regeneration required"}


@dataclass(frozen=True)
class BenchmarkSettingsView:
    default_benchmark: float = DEFAULT_BENCHMARK
    mode: str = "advisory"  # advisory | enforced
    require_all_parameters: bool = False
    category_overrides: dict[str, float] | None = None
    brand_overrides: dict[str, float] | None = None

    def benchmark_for(self, rubric_id: str | None, brand_kit_id: str | None = None) -> tuple[float, str]:
        if brand_kit_id and self.brand_overrides and brand_kit_id in self.brand_overrides:
            return float(self.brand_overrides[brand_kit_id]), "client"
        if rubric_id and self.category_overrides and rubric_id in self.category_overrides:
            return float(self.category_overrides[rubric_id]), "category"
        return float(self.default_benchmark), "default"


def evaluate_criteria(
    criteria: Sequence[dict[str, Any]],
    *,
    scale: int,
    benchmark: float = DEFAULT_BENCHMARK,
    require_all_parameters: bool = False,
    mandatory_ids: Iterable[str] | None = None,
    stop_hold_flags: Sequence[dict[str, Any]] = (),
    open_must_fix: int = 0,
    incomplete_checks: Sequence[str] = (),
) -> dict[str, Any]:
    """Apply the benchmark to rubric results.

    ``criteria`` items use the creative-effectiveness shape: criterion_id, label, weight, applicable,
    not_applicable_reason, rating, assessment_status and, for 0-10 rubrics, mandatory.
    """
    mandatory_set = set(mandatory_ids or ())
    parameters: list[dict[str, Any]] = []
    weighted = 0.0
    scored_weight = 0
    applicable_weight = 0
    for item in criteria:
        if not isinstance(item, dict):
            continue
        criterion_id = str(item.get("criterion_id") or "")
        weight = int(item.get("weight") or 0)
        mandatory = bool(item.get("mandatory")) or criterion_id in mandatory_set
        base = {
            "criterion_id": criterion_id,
            "label": item.get("label") or criterion_id,
            "weight": weight,
            "mandatory": mandatory,
        }
        if item.get("applicable") is False:
            parameters.append({
                **base,
                "status": "not_applicable",
                "score": None,
                "gap": None,
                "reason": item.get("not_applicable_reason") or "Marked not applicable.",
            })
            continue
        applicable_weight += weight
        rating = item.get("rating")
        if item.get("assessment_status") != "scored" or not rating_is_valid(rating, scale):
            parameters.append({
                **base,
                "status": "not_verified",
                "score": None,
                "gap": None,
                "reason": item.get("assessment_error") or "Not assessed yet; it cannot count as passed.",
            })
            continue
        score = to_ten(float(rating), scale)  # type: ignore[arg-type]
        weighted += weight * score
        scored_weight += weight
        passed = score >= benchmark
        parameters.append({
            **base,
            "status": "passed" if passed else "below_benchmark",
            "score": score,
            "gap": 0.0 if passed else round(benchmark - score, 2),
            "reason": None,
            "suggested_fix": item.get("suggested_fix"),
            "evidence": item.get("evidence") or [],
        })

    overall = round(weighted / scored_weight, 2) if scored_weight else None
    complete = applicable_weight > 0 and scored_weight == applicable_weight
    blockers: list[str] = []
    if not complete:
        missing = [p["label"] for p in parameters if p["status"] == "not_verified"]
        blockers.append(
            "Not every parameter has been verified: " + ", ".join(missing)
            if missing
            else "No applicable parameters were scored."
        )
    if overall is not None and overall < benchmark:
        blockers.append(f"Overall score {overall:.2f} is below the {benchmark:.1f} benchmark.")
    for parameter in parameters:
        if parameter["status"] != "below_benchmark":
            continue
        if parameter["mandatory"]:
            blockers.append(
                f"Mandatory parameter {parameter['label']} scored {parameter['score']:.1f}; it must reach {benchmark:.1f} on its own."
            )
        elif require_all_parameters:
            blockers.append(f"{parameter['label']} scored {parameter['score']:.1f}, below {benchmark:.1f}.")
    if stop_hold_flags:
        blockers.append(f"{len(stop_hold_flags)} stop or hold condition(s) are open.")
    if open_must_fix:
        blockers.append(f"{open_must_fix} must-fix finding(s) are unresolved.")
    for check in incomplete_checks:
        blockers.append(f"Required check not complete: {check}.")

    status = status_for_score(overall if complete else None, benchmark)
    if complete and blockers and status["status"] in {"passed", "excellent", "exceptional"}:
        # The overall score is high but something else blocks: never call that a pass.
        status = {"status": "below_benchmark", "label": "Below benchmark", "action": "Resolve the blockers listed"}
    return {
        "benchmark": benchmark,
        "scale_used": scale,
        "legacy_scale": scale == 4,
        "overall_score": overall,
        "complete": complete,
        "status": status["status"],
        "status_label": status["label"],
        "action": status["action"],
        "meets_benchmark": complete and not blockers,
        "blockers": blockers,
        "parameters": parameters,
        "passed_count": sum(1 for p in parameters if p["status"] == "passed"),
        "below_count": sum(1 for p in parameters if p["status"] == "below_benchmark"),
        "not_verified_count": sum(1 for p in parameters if p["status"] == "not_verified"),
        "not_applicable_count": sum(1 for p in parameters if p["status"] == "not_applicable"),
    }


def evaluate_creative_check(
    check_results: Sequence[dict[str, Any]] | None,
    settings: BenchmarkSettingsView,
    *,
    brand_kit_id: str | None = None,
    open_must_fix: int = 0,
    incomplete_checks: Sequence[str] = (),
) -> dict[str, Any]:
    """Benchmark a video review from its creative_effectiveness check result."""
    creative = next(
        (
            item
            for item in check_results or []
            if isinstance(item, dict) and item.get("check_id") == "creative_effectiveness"
        ),
        None,
    )
    values = creative.get("measured_values") if isinstance(creative, dict) else None
    rubric_id = values.get("rubric_id") if isinstance(values, dict) else None
    benchmark, source = settings.benchmark_for(rubric_id if isinstance(rubric_id, str) else None, brand_kit_id)
    if not isinstance(values, dict) or not isinstance(values.get("criteria"), list):
        result = evaluate_criteria(
            [], scale=10, benchmark=benchmark, incomplete_checks=incomplete_checks, open_must_fix=open_must_fix
        )
        result["blockers"].insert(0, "The creative score has not been produced yet.")
    else:
        scale = values.get("rating_scale_max") if values.get("rating_scale_max") in (4, 10) else 4
        result = evaluate_criteria(
            values["criteria"],
            scale=int(scale),
            benchmark=benchmark,
            require_all_parameters=settings.require_all_parameters,
            stop_hold_flags=values.get("stop_hold_flags") or [],
            open_must_fix=open_must_fix,
            incomplete_checks=incomplete_checks,
        )
        result["rubric_id"] = rubric_id
        result["rubric_version"] = values.get("rubric_version")
    result.update({"benchmark_source": source, "mode": settings.mode})
    return result
