"""Request schemas for the main_16 creative review pipeline."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.reviews import ApiSchema

StageId = Literal["idea", "script", "character_sheet", "location_sheet", "prop_sheet", "image", "audio"]
ModelId = Literal["seedance", "kling", "veo", "sora", "runway", "flux", "other"]
TaskStatus = Literal["open", "in_progress", "fixed", "verified", "wont_fix"]


def _check_benchmark(value: float) -> float:
    if not 5.0 <= float(value) <= 10.0:
        raise ValueError("A benchmark must be between 5 and 10.")
    return round(float(value), 2)


class BenchmarkSettingsWrite(ApiSchema):
    default_benchmark: float = 8.5
    mode: Literal["advisory", "enforced"] = "advisory"
    require_all_parameters: bool = False
    category_overrides: dict[str, float] = Field(default_factory=dict)
    brand_overrides: dict[str, float] = Field(default_factory=dict)
    generation_rates: dict[str, dict[str, float]] = Field(default_factory=dict)

    @field_validator("default_benchmark")
    @classmethod
    def _default(cls, value: float) -> float:
        return _check_benchmark(value)

    @field_validator("category_overrides", "brand_overrides")
    @classmethod
    def _overrides(cls, values: dict[str, float]) -> dict[str, float]:
        if len(values) > 60:
            raise ValueError("Too many overrides.")
        return {str(key)[:64]: _check_benchmark(value) for key, value in values.items()}

    @field_validator("generation_rates")
    @classmethod
    def _rates(cls, values: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
        cleaned: dict[str, dict[str, float]] = {}
        for model, rate in values.items():
            if model not in {"seedance", "kling", "veo", "sora", "runway", "flux", "other"}:
                raise ValueError(f"Unknown generation tool “{model}”.")
            entry = {}
            for key, value in (rate or {}).items():
                if key not in {"per_second", "per_image", "per_generation"}:
                    raise ValueError("Rates are per_second, per_image or per_generation.")
                if not 0 <= float(value) <= 1000:
                    raise ValueError("A rate must be between 0 and 1000 US dollars.")
                entry[key] = round(float(value), 4)
            cleaned[model] = entry
        return cleaned


class StageReviewCreate(ApiSchema):
    stage: StageId
    title: str = Field(min_length=1, max_length=200)
    asset_ids: list[str] = Field(default_factory=list, max_length=20)
    text: str | None = Field(default=None, max_length=60000)
    run_ai: bool = False
    # Stage details: views {asset_id: view}, name, description, style, generation_tool, prompt,
    # target_aspect, target_seconds, loudness_target, script_text.
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("details")
    @classmethod
    def _details(cls, value: dict[str, Any]) -> dict[str, Any]:
        allowed = {"views", "name", "description", "style", "generation_tool", "prompt", "target_aspect",
                   "target_seconds", "loudness_target", "script_text", "notes"}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError("Unknown detail field(s): " + ", ".join(sorted(unknown)))
        views = value.get("views") or {}
        if not isinstance(views, dict) or len(views) > 20 or any(not isinstance(v, str) or len(v) > 40 for v in views.values()):
            raise ValueError("Views map each image to a view name.")
        for key in ("name", "description", "style", "prompt", "script_text", "notes"):
            if value.get(key) is not None and (not isinstance(value[key], str) or len(value[key]) > 8000):
                raise ValueError(f"{key} must be text of at most 8000 characters.")
        if value.get("generation_tool") not in (None, "seedance", "kling", "veo", "sora", "runway", "flux", "other"):
            raise ValueError("Unknown generation tool.")
        if value.get("loudness_target") not in (None, "digital", "broadcast_ebu", "broadcast_atsc"):
            raise ValueError("Unknown loudness target.")
        if value.get("target_seconds") is not None and not (isinstance(value["target_seconds"], (int, float)) and 0 < value["target_seconds"] <= 7200):
            raise ValueError("Target length must be between 0 and 7200 seconds.")
        return value


class ManualRating(ApiSchema):
    criterion_id: str = Field(min_length=1, max_length=64)
    rating: float | None = Field(default=None, ge=0, le=10)
    evidence: str | None = Field(default=None, max_length=1000)
    suggested_fix: str | None = Field(default=None, max_length=1500)
    not_applicable: bool = False
    reason: str | None = Field(default=None, max_length=500)


class ManualRatingsWrite(ApiSchema):
    ratings: list[ManualRating] = Field(min_length=1, max_length=20)


class StageDecision(ApiSchema):
    note: str | None = Field(default=None, max_length=2000)
    lock_reference: bool = True
    reference_name: str | None = Field(default=None, max_length=160)
    reference_description: str | None = Field(default=None, max_length=2000)


class ReferenceUnlock(ApiSchema):
    reason: str = Field(min_length=5, max_length=1000)


class TaskCreateFromJob(ApiSchema):
    target_model: ModelId | None = None


class TaskManualCreate(ApiSchema):
    project_id: str
    title: str = Field(min_length=1, max_length=240)
    problem: str = Field(min_length=1, max_length=4000)
    required_correction: str = Field(min_length=1, max_length=4000)
    correction_method: str = Field(default="other", max_length=32)
    severity: Literal["must_fix", "should_fix", "can_accept"] = "should_fix"
    job_id: str | None = None
    start_seconds: float | None = Field(default=None, ge=0)
    end_seconds: float | None = Field(default=None, ge=0)
    assignee_user_id: str | None = None
    due_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class TaskUpdate(ApiSchema):
    status: TaskStatus | None = None
    assignee_user_id: str | None = None
    clear_assignee: bool = False
    due_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    target_model: ModelId | None = None
    correction_method: str | None = Field(default=None, max_length=32)
    keep_unchanged: list[str] | None = Field(default=None, max_length=12)
    note: str | None = Field(default=None, max_length=2000)


class TaskVerify(ApiSchema):
    job_id: str


class PromptCheck(ApiSchema):
    prompt: str = Field(min_length=1, max_length=8000)
    model: ModelId = "other"
    references_attached: bool = False


class CorrectionPromptRequest(ApiSchema):
    model: ModelId
    problem: str = Field(min_length=1, max_length=2000)
    correction: str = Field(min_length=1, max_length=2000)
    original_prompt: str | None = Field(default=None, max_length=8000)
    keep_unchanged: list[str] = Field(default_factory=list, max_length=12)
    references: list[str] = Field(default_factory=list, max_length=12)
    duration_seconds: float | None = Field(default=None, gt=0, le=120)
    camera: str | None = Field(default=None, max_length=200)
    aspect: str | None = Field(default=None, max_length=12)
    style: str | None = Field(default=None, max_length=200)


class BriefCheck(ApiSchema):
    text: str = Field(min_length=1, max_length=20000)


class CalibrationCaseCreate(ApiSchema):
    name: str = Field(min_length=1, max_length=200)
    subject_type: Literal["job", "stage_review"]
    subject_id: str = Field(min_length=1, max_length=36)
    tags: list[str] = Field(default_factory=list, max_length=12)
    notes: str | None = Field(default=None, max_length=2000)


class CalibrationRatingsWrite(ApiSchema):
    ratings: dict[str, float] = Field(min_length=1)

    @field_validator("ratings")
    @classmethod
    def _range(cls, values: dict[str, float]) -> dict[str, float]:
        for key, value in values.items():
            if not 0 <= float(value) <= 10 or not (float(value) * 2).is_integer():
                raise ValueError(f"{key}: ratings run from 0 to 10 in steps of 0.5.")
        return {str(k)[:64]: float(v) for k, v in values.items()}


class ExpectedFinding(ApiSchema):
    title: str = Field(min_length=1, max_length=240)
    severity: Literal["must_fix", "should_fix", "can_accept"]
    start: float | None = Field(default=None, ge=0)
    end: float | None = Field(default=None, ge=0)


class ExpectedFindingsWrite(ApiSchema):
    findings: list[ExpectedFinding] = Field(default_factory=list, max_length=100)


class GenerationRecordWrite(ApiSchema):
    tool: ModelId
    model_version: str | None = Field(default=None, max_length=80)
    prompt: str | None = Field(default=None, max_length=8000)
    negative_prompt: str | None = Field(default=None, max_length=4000)
    reference_ids: list[str] = Field(default_factory=list, max_length=20)
    parent_asset_id: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _small_settings(self) -> "GenerationRecordWrite":
        if len(str(self.settings)) > 4000:
            raise ValueError("Generation settings are too large.")
        return self
