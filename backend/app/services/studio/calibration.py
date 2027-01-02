"""AI calibration: compare AI ratings and findings with independent human reviewers.

Two experienced reviewers rate each calibration asset on the rubric; disagreements of more than one
point are adjudicated. Once live AI is switched on, the AI's ratings for the same assets are compared
with the reference (adjudicated) ratings. The targets come from the December 2026 audit and are goals
to measure against, not results.
"""

from __future__ import annotations

import json
from statistics import mean
from typing import Any, Sequence

from app.services.benchmark import evaluate_criteria

TARGETS = {
    "must_fix_recall": 0.90,
    "critical_precision": 0.90,
    "false_alarms_per_30s": 2.0,
    "timestamp_accuracy": 0.95,
    "agreement_within_one_point": 0.85,
    "benchmark_enforcement": 1.0,
}


def reference_ratings(case: dict[str, Any]) -> tuple[dict[str, float], list[dict[str, Any]]]:
    """Adjudicated rating where given; otherwise the reviewers' mean when they agree within 1 point."""
    reviewers = [r for r in (case.get("ratings") or {}).values() if isinstance(r, dict)]
    adjudicated = case.get("adjudicated") or {}
    reference: dict[str, float] = {}
    disputes: list[dict[str, Any]] = []
    criteria = sorted({key for ratings in reviewers for key in ratings} | set(adjudicated))
    for criterion in criteria:
        if isinstance(adjudicated.get(criterion), (int, float)):
            reference[criterion] = float(adjudicated[criterion])
            continue
        values = [float(r[criterion]) for r in reviewers if isinstance(r.get(criterion), (int, float))]
        if not values:
            continue
        if max(values) - min(values) > 1.0:
            disputes.append({"criterion_id": criterion, "ratings": values})
            continue
        reference[criterion] = round(mean(values), 2)
    return reference, disputes


def inter_rater(cases: Sequence[dict[str, Any]]) -> dict[str, Any]:
    pairs = within = 0
    for case in cases:
        reviewers = [r for r in (case.get("ratings") or {}).values() if isinstance(r, dict)]
        if len(reviewers) < 2:
            continue
        for criterion in set(reviewers[0]) & set(reviewers[1]):
            a, b = reviewers[0].get(criterion), reviewers[1].get(criterion)
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                pairs += 1
                within += abs(a - b) <= 1.0
    return {"rated_pairs": pairs, "within_one_point": round(within / pairs, 3) if pairs else None}


def _overlaps(a: dict[str, Any], b: dict[str, Any], slack: float = 1.0) -> bool:
    if a.get("start") is None or b.get("start") is None:
        return False
    a_end = a.get("end") if a.get("end") is not None else a["start"]
    b_end = b.get("end") if b.get("end") is not None else b["start"]
    return a["start"] <= b_end + slack and b["start"] <= a_end + slack


def evaluate_case(case: dict[str, Any], ai: dict[str, Any]) -> dict[str, Any]:
    """ai: {"ratings": {criterion: rating (0-10)}, "findings": [{title, severity, start, end}], "duration": seconds}."""
    reference, disputes = reference_ratings(case)
    ai_ratings = ai.get("ratings") or {}
    compared = [(c, reference[c], float(ai_ratings[c])) for c in reference if isinstance(ai_ratings.get(c), (int, float))]
    within = sum(1 for _c, ref, value in compared if abs(ref - value) <= 1.0)
    expected = [f for f in case.get("expected_findings") or [] if f.get("severity") == "must_fix"]
    ai_must = [f for f in ai.get("findings") or [] if f.get("severity") == "must_fix"]
    matched_expected = [e for e in expected if any(_overlaps(e, f) for f in ai_must)]
    true_ai = [f for f in ai_must if any(_overlaps(e, f) for e in expected)]
    duration = float(ai.get("duration") or 0)
    false_alarms = len(ai_must) - len(true_ai)
    return {
        "case_id": case.get("id"), "name": case.get("name"),
        "parameters_compared": len(compared),
        "within_one_point": round(within / len(compared), 3) if compared else None,
        "mean_absolute_error": round(mean(abs(ref - value) for _c, ref, value in compared), 2) if compared else None,
        "largest_gaps": sorted(({"criterion_id": c, "reference": ref, "ai": value, "gap": round(value - ref, 2)} for c, ref, value in compared),
                               key=lambda row: -abs(row["gap"]))[:5],
        "must_fix_expected": len(expected), "must_fix_found": len(matched_expected),
        "must_fix_recall": round(len(matched_expected) / len(expected), 3) if expected else None,
        "critical_precision": round(len(true_ai) / len(ai_must), 3) if ai_must else None,
        "false_alarms_per_30s": round(false_alarms / (duration / 30), 2) if duration > 0 else None,
        "disputes": disputes,
        "ai_available": bool(ai_ratings or ai.get("findings")),
    }


def summarise(results: Sequence[dict[str, Any]], gate: dict[str, Any], raters: dict[str, Any]) -> dict[str, Any]:
    def avg(key: str) -> float | None:
        # AI measures only count cases that have AI results; otherwise an empty case reads as "0 false alarms".
        values = [r[key] for r in results if r.get("ai_available") and r.get(key) is not None]
        return round(mean(values), 3) if values else None

    measured = {
        "must_fix_recall": avg("must_fix_recall"),
        "critical_precision": avg("critical_precision"),
        "false_alarms_per_30s": avg("false_alarms_per_30s"),
        "agreement_within_one_point": avg("within_one_point"),
        "benchmark_enforcement": gate["pass_rate"],
        "timestamp_accuracy": None,
    }
    rows = []
    for key, target in TARGETS.items():
        value = measured.get(key)
        met = None if value is None else (value <= target if key == "false_alarms_per_30s" else value >= target)
        rows.append({"metric": key, "target": target, "measured": value, "met": met})
    return {"cases": len(results), "cases_with_ai": sum(1 for r in results if r["ai_available"]), "metrics": rows,
            "inter_rater": raters, "note": "Metrics stay empty until live AI results exist for the calibration assets."}


GATE_CASES: list[dict[str, Any]] = [
    {"name": "All parameters at 9, nothing open", "ratings": [9, 9, 9], "mandatory": [], "expect": True},
    {"name": "High overall, weak mandatory parameter", "ratings": [10, 10, 5.5], "mandatory": [2], "expect": False},
    {"name": "Overall below 8.5", "ratings": [8, 8, 8], "mandatory": [], "expect": False},
    {"name": "One parameter not verified", "ratings": [9, 9, None], "mandatory": [], "expect": False},
    {"name": "Not-applicable parameter left out", "ratings": [9, 9, "na"], "mandatory": [], "expect": True},
    {"name": "Open must-fix finding", "ratings": [9.5, 9.5, 9.5], "mandatory": [], "expect": False, "open_must_fix": 1},
    {"name": "Exactly at the benchmark", "ratings": [8.5, 8.5, 8.5], "mandatory": [0], "expect": True},
]


def benchmark_gate_self_test(benchmark: float = 8.5) -> dict[str, Any]:
    rows = []
    for case in GATE_CASES:
        criteria = []
        for index, rating in enumerate(case["ratings"]):
            item = {"criterion_id": f"p{index}", "label": f"Parameter {index + 1}", "weight": 10, "mandatory": index in case["mandatory"]}
            if rating == "na":
                item.update({"applicable": False, "not_applicable_reason": "Not used in this format."})
            elif rating is None:
                item.update({"applicable": True, "assessment_status": "unassessed", "rating": None})
            else:
                item.update({"applicable": True, "assessment_status": "scored", "rating": rating})
            criteria.append(item)
        result = evaluate_criteria(criteria, scale=10, benchmark=benchmark, open_must_fix=case.get("open_must_fix", 0))
        rows.append({"name": case["name"], "expected_pass": case["expect"], "actual_pass": result["meets_benchmark"],
                     "correct": result["meets_benchmark"] == case["expect"]})
    return {"cases": rows, "pass_rate": round(sum(r["correct"] for r in rows) / len(rows), 3)}


def promptfoo_config(cases: Sequence[dict[str, Any]], rubric_prompt_note: str, model: str) -> str:
    """A promptfoo test suite (JSON is valid YAML) that checks AI ratings stay within one point of the reference."""
    tests = []
    for case in cases:
        reference, _ = reference_ratings(case)
        if not reference:
            continue
        assertion = (
            "const r = JSON.parse(output).criteria || []; const ref = " + json.dumps(reference) + ";"
            " const ok = Object.entries(ref).filter(([k, v]) => { const m = r.find(c => c.criterion_id === k);"
            " return m && typeof m.rating === 'number' && Math.abs(m.rating - v) <= 1; }).length;"
            " return ok / Object.keys(ref).length >= 0.85;"
        )
        tests.append({"description": case.get("name"), "vars": {"case_id": case.get("id"), "subject_id": case.get("subject_id")},
                      "assert": [{"type": "is-json"}, {"type": "javascript", "value": assertion}]})
    return json.dumps({
        "description": "Articog rubric calibration: AI ratings within one point of adjudicated human ratings",
        "prompts": [rubric_prompt_note],
        "providers": [f"google:{model}"],
        "tests": tests,
    }, indent=2)
