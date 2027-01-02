"""Workspace benchmark settings (set by management)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db.models import BenchmarkSetting
from app.services.benchmark import DEFAULT_BENCHMARK, BenchmarkSettingsView


def load(session: Session, workspace_id: str) -> BenchmarkSettingsView:
    row = session.get(BenchmarkSetting, workspace_id)
    if row is None:
        return BenchmarkSettingsView()
    return BenchmarkSettingsView(
        default_benchmark=float(row.default_benchmark or DEFAULT_BENCHMARK),
        mode=row.mode if row.mode in {"advisory", "enforced"} else "advisory",
        require_all_parameters=bool(row.require_all_parameters),
        category_overrides={k: float(v) for k, v in (row.category_overrides_json or {}).items()},
        brand_overrides={k: float(v) for k, v in (row.brand_overrides_json or {}).items()},
    )


def rates(session: Session, workspace_id: str) -> dict[str, Any]:
    row = session.get(BenchmarkSetting, workspace_id)
    return dict(row.generation_rates_json or {}) if row is not None else {}


def view(session: Session, workspace_id: str) -> dict[str, Any]:
    row = session.get(BenchmarkSetting, workspace_id)
    settings = load(session, workspace_id)
    return {
        "default_benchmark": settings.default_benchmark,
        "mode": settings.mode,
        "require_all_parameters": settings.require_all_parameters,
        "category_overrides": settings.category_overrides or {},
        "brand_overrides": settings.brand_overrides or {},
        "generation_rates": rates(session, workspace_id),
        "updated_at": row.updated_at if row is not None else None,
        "updated_by_user_id": row.updated_by_user_id if row is not None else None,
    }


def save(session: Session, workspace_id: str, user_id: str, values: dict[str, Any]) -> BenchmarkSetting:
    row = session.get(BenchmarkSetting, workspace_id)
    if row is None:
        row = BenchmarkSetting(workspace_id=workspace_id)
        session.add(row)
    row.default_benchmark = float(values["default_benchmark"])
    row.mode = values["mode"]
    row.require_all_parameters = bool(values.get("require_all_parameters"))
    row.category_overrides_json = dict(values.get("category_overrides") or {})
    row.brand_overrides_json = dict(values.get("brand_overrides") or {})
    row.generation_rates_json = dict(values.get("generation_rates") or {})
    row.updated_by_user_id = user_id
    return row
