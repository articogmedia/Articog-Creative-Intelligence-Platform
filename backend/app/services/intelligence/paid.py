"""One cost-capped AI call for the creative intelligence features.

Every call checks that an AI provider is configured and that prices are set,
records the usage, and stops at `AI_DRAFT_COST_LIMIT_USD`. A call that belongs
to a review job adds its cost to that job; a stand-alone call (a script check
or a library question) is capped on its own and its cost is returned so the
caller can write it to the audit log.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Asset, ReviewJob
from app.services.ai.costs import (
    CostLimitExceeded,
    CostMeteringUnavailable,
    ReviewJobCostTracker,
    current_ai_model,
    measured_cost_micros,
    reset_cost_tracker,
    set_cost_tracker,
    track_ai_call,
)
from app.services.ai.drafts import DraftError, _frames, _main_video
from app.services.ai.providers import (
    AIProviderError,
    AIProviderInvalidResponse,
    ProviderImage,
    ai_provider_unavailable_reason,
    get_ai_provider,
)


class InsightError(DraftError):
    """Same shape as DraftError: a code, a plain message and an HTTP status."""


class StandaloneCostTracker:
    """Cost tracker for AI calls that are not part of a review job."""

    def __init__(self, limit_micros: int) -> None:
        self.limit_micros = limit_micros
        self.cost_micros = 0
        self.blocked = limit_micros <= 0
        self.failure_code: str | None = "COST_LIMIT_EXCEEDED" if self.blocked else None

    def before_paid_call(self) -> None:
        if self.blocked or self.cost_micros >= self.limit_micros:
            self.blocked = True
            self.failure_code = self.failure_code or "COST_LIMIT_EXCEEDED"
            raise CostLimitExceeded("The cost limit for this AI call has been reached.")

    def record_usage(self, usage: object) -> None:
        try:
            amount = measured_cost_micros(usage)
        except Exception as error:  # pricing errors are reported as metering problems
            self.blocked = True
            self.failure_code = "COST_METERING_UNAVAILABLE"
            raise CostMeteringUnavailable("AI usage could not be priced.") from error
        self.cost_micros += amount
        if self.cost_micros >= self.limit_micros:
            self.blocked = True
            self.failure_code = "COST_LIMIT_EXCEEDED"
            raise CostLimitExceeded("The cost limit for this AI call has been reached.")


def call_limit_micros() -> int:
    return int(round(get_settings().ai_draft_cost_limit_usd * 1_000_000))


async def _call(prompt: str, schema: dict[str, Any], images: Sequence[ProviderImage]) -> dict[str, Any]:
    return await get_ai_provider().generate_structured(prompt, schema, images)


def run_paid_ai_call(
    session: Session,
    *,
    job: ReviewJob | None,
    check_id: str,
    prompt_version: int,
    prompt: str,
    schema: dict[str, Any],
    images: Sequence[ProviderImage] = (),
) -> tuple[dict[str, Any], str, int]:
    """Return (payload, model, cost in micro-dollars) or raise InsightError."""

    settings = get_settings()
    unavailable = ai_provider_unavailable_reason(settings)
    if unavailable is not None:
        raise InsightError(unavailable[0], unavailable[1])
    model = current_ai_model(settings) if settings.ai_provider == "gemini" else str(settings.local_ai_model)
    if job is not None:
        cost_before = job.cost_micros or 0
        tracker: Any = ReviewJobCostTracker(session, job, cost_before + call_limit_micros())
    else:
        cost_before = 0
        tracker = StandaloneCostTracker(call_limit_micros())
    token = set_cost_tracker(tracker)
    try:
        with track_ai_call(check_id, model, prompt_version):
            payload = asyncio.run(_call(prompt, schema, images))
    except CostMeteringUnavailable as error:
        raise InsightError(
            "PRICING_NOT_CONFIGURED",
            "Model pricing is not configured, so no paid AI call was made. Set GEMINI_MODEL_PRICES_JSON.",
        ) from error
    except CostLimitExceeded as error:
        raise InsightError(
            "COST_LIMIT_EXCEEDED",
            "The AI call reached its cost limit (AI_DRAFT_COST_LIMIT_USD).",
        ) from error
    except AIProviderInvalidResponse as error:
        raise InsightError("AI_INVALID_RESPONSE", "The AI returned an answer in the wrong format. Try again.", 502) from error
    except AIProviderError as error:
        raise InsightError("AI_PROVIDER_ERROR", f"The AI service could not answer: {error}", 502) from error
    finally:
        reset_cost_tracker(token)
    if not isinstance(payload, dict):
        raise InsightError("AI_INVALID_RESPONSE", "The AI returned an answer in the wrong format. Try again.", 502)
    cost = (job.cost_micros or 0) - cost_before if job is not None else tracker.cost_micros
    return payload, model, max(0, int(cost))


def frames_for(video_path: Path, duration: float, times: Sequence[float]) -> list[ProviderImage]:
    try:
        return _frames(video_path, duration, times)
    except (RuntimeError, ValueError, OSError) as error:
        raise InsightError("FRAMES_UNAVAILABLE", "Frames could not be taken from the video.") from error


def video_for_job(session: Session, job: ReviewJob) -> tuple[Path, float]:
    return _main_video(session, job)


def video_for_asset(asset: Asset) -> tuple[Path, float]:
    from app.services.storage import get_storage_backend

    duration = (asset.metadata_json or {}).get("duration_seconds")
    if not isinstance(duration, (int, float)) or isinstance(duration, bool) or duration <= 0:
        raise InsightError("VIDEO_NOT_VALIDATED", "This video has not been validated yet.")
    try:
        path = get_storage_backend(get_settings()).local_path(asset.storage_key)
    except Exception as error:
        raise InsightError("VIDEO_UNAVAILABLE", "The video could not be read from storage.") from error
    if not path.is_file():
        raise InsightError("VIDEO_UNAVAILABLE", "The video could not be read from storage.")
    return path, float(duration)
