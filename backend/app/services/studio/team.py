"""Creative team quality: per-person first-pass quality, revision cycles, recurring problems.

Meant for coaching and the Friday reviews, not for pay or ranking decisions on its own: project
difficulty, unclear briefs and model limits all affect these numbers.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from statistics import mean
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ReviewJob, RevisionTask, StageReview, User
from app.services.benchmark import BenchmarkSettingsView, evaluate_creative_check
from app.services.studio.corrections import AREA_LABELS, training_suggestions

CAVEAT = ("Use these figures for coaching and weekly reviews. Do not use them alone for pay or ranking: project difficulty, "
          "brief quality and generation-model limits all move them.")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _week(value: datetime) -> str:
    year, week, _ = value.isocalendar()
    return f"{year}-W{week:02d}"


def team_report(session: Session, workspace_id: str, settings: BenchmarkSettingsView, *, days: int = 90,
                user_id: str | None = None) -> dict[str, Any]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    users = {u.id: u for u in session.scalars(select(User).where(User.workspace_id == workspace_id)).all()}
    submissions: list[dict[str, Any]] = []
    for review in session.scalars(select(StageReview).where(StageReview.workspace_id == workspace_id)).all():
        created = _aware(review.created_at)
        if created is None or created < since or not review.created_by_user_id:
            continue
        benchmark = review.benchmark_json or {}
        submissions.append({"user_id": review.created_by_user_id, "key": (review.project_id, review.stage, review.title),
                            "version": review.version, "score": benchmark.get("overall_score"), "met": bool(benchmark.get("meets_benchmark")),
                            "approved": review.status == "approved", "created": created, "kind": review.stage})
    jobs = session.scalars(select(ReviewJob).where(ReviewJob.workspace_id == workspace_id, ReviewJob.review_mode == "standard")).all()
    version_index: dict[str, int] = {}
    for job in sorted(jobs, key=lambda j: _aware(j.created_at) or since):
        version_index[job.project_id] = version_index.get(job.project_id, 0) + 1
        created = _aware(job.created_at)
        if created is None or created < since or not job.submitted_by_user_id or job.status not in {"completed", "incomplete"}:
            continue
        benchmark = evaluate_creative_check(job.check_results_json, settings)
        submissions.append({"user_id": job.submitted_by_user_id, "key": (job.project_id, "video", "main"),
                            "version": version_index[job.project_id], "score": benchmark.get("overall_score"),
                            "met": bool(benchmark.get("meets_benchmark")), "approved": False, "created": created, "kind": "video"})
    tasks = [t for t in session.scalars(select(RevisionTask).where(RevisionTask.workspace_id == workspace_id)).all()
             if (_aware(t.created_at) or since) >= since]

    people: dict[str, dict[str, Any]] = defaultdict(lambda: {"submissions": [], "tasks": []})
    for item in submissions:
        people[item["user_id"]]["submissions"].append(item)
    for task in tasks:
        if task.assignee_user_id:
            people[task.assignee_user_id]["tasks"].append(task)
    rows = []
    for person_id, data in people.items():
        if user_id and person_id != user_id:
            continue
        subs = data["submissions"]
        by_asset: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
        for item in subs:
            by_asset[item["key"]].append(item)
        firsts = [min(items, key=lambda i: i["version"]) for items in by_asset.values()]
        finals = [max(items, key=lambda i: i["version"]) for items in by_asset.values()]
        first_scores = [i["score"] for i in firsts if i["score"] is not None]
        final_scores = [i["score"] for i in finals if i["score"] is not None]
        resolved = [t for t in data["tasks"] if t.resolved_at]
        hours = [(_aware(t.resolved_at) - _aware(t.created_at)).total_seconds() / 3600 for t in resolved if t.created_at]
        areas = Counter(t.area for t in data["tasks"])
        weekly: dict[str, list[float]] = defaultdict(list)
        for item in subs:
            if item["score"] is not None:
                weekly[_week(item["created"])].append(item["score"])
        user = users.get(person_id)
        rows.append({
            "user_id": person_id, "name": user.display_name if user else "Former member", "role": user.role if user else None,
            "assets": len(by_asset), "submissions": len(subs),
            "first_pass_rate": round(sum(1 for i in firsts if i["met"]) / len(firsts), 3) if firsts else None,
            "average_first_score": round(mean(first_scores), 2) if first_scores else None,
            "average_final_score": round(mean(final_scores), 2) if final_scores else None,
            "average_revisions": round(mean(len(items) - 1 for items in by_asset.values()), 2) if by_asset else None,
            "open_tasks": sum(1 for t in data["tasks"] if t.status in {"open", "in_progress"}),
            "average_hours_to_resolve": round(mean(hours), 1) if hours else None,
            "recurring_problems": [{"area": area, "label": AREA_LABELS.get(area, area.replace("_", " ").capitalize()), "count": count}
                                   for area, count in areas.most_common(5)],
            "trend": [{"week": week, "average": round(mean(values), 2)} for week, values in sorted(weekly.items())],
            "training": training_suggestions([area for area, _ in areas.most_common(3)]),
        })
    rows.sort(key=lambda row: row["name"].casefold())
    all_firsts = [r for r in rows if r["first_pass_rate"] is not None]
    area_totals = Counter(t.area for t in tasks)
    return {
        "days": days,
        "caveat": CAVEAT,
        "summary": {
            "assets_reviewed": sum(r["assets"] for r in rows),
            "first_pass_rate": round(mean(r["first_pass_rate"] for r in all_firsts), 3) if all_firsts else None,
            "average_score": round(mean(i["score"] for i in submissions if i["score"] is not None), 2)
                             if any(i["score"] is not None for i in submissions) else None,
            "average_revisions": round(mean(r["average_revisions"] for r in rows if r["average_revisions"] is not None), 2)
                                 if any(r["average_revisions"] is not None for r in rows) else None,
            "open_tasks": sum(1 for t in tasks if t.status in {"open", "in_progress"}),
            "top_correction_areas": [{"area": a, "label": AREA_LABELS.get(a, a.replace("_", " ").capitalize()), "count": c}
                                     for a, c in area_totals.most_common(6)],
        },
        "people": rows,
    }
