from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SafeZoneMargins(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    top: int = Field(ge=0, le=100)
    bottom: int = Field(ge=0, le=100)
    side: int = Field(ge=0, lt=50)

    @model_validator(mode="after")
    def validate_vertical_margins(self) -> "SafeZoneMargins":
        if self.top + self.bottom >= 100:
            raise ValueError("Safe-zone top and bottom margins must leave visible video area.")
        return self


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        populate_by_name=True,
        extra="ignore",
    )

    app_name: str = "Articog Creative Intelligence API"
    environment: str = "development"
    database_url: str = "sqlite:///./articog.db"
    redis_url: str = ""
    allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    safe_zone_config_json: str = Field(
        default="",
        validation_alias="ARTICOG_SAFE_ZONE_CONFIG_JSON",
    )
    asset_signing_secret: str = ""
    private_storage_dir: str = "./private_assets"
    storage_backend: Literal["local", "s3"] = Field(default="local")
    s3_bucket: str = ""
    s3_endpoint_url: str = ""
    s3_region: str = "us-east-1"
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_session_token: str = ""
    s3_server_side_encryption: Literal["AES256", "aws:kms"] = "AES256"
    s3_kms_key_id: str = ""
    malware_scan_enabled: bool = False
    malware_scanner: str = Field(default="clamav", min_length=1)
    clamav_host: str = Field(default="127.0.0.1", min_length=1)
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    clamav_timeout_seconds: float = Field(default=30.0, gt=0)
    max_video_bytes: int = 2 * 1024 * 1024 * 1024
    max_reference_bytes: int = 25 * 1024 * 1024
    max_visual_reference_file_bytes: int = 5 * 1024 * 1024
    max_visual_reference_total_bytes: int = 15 * 1024 * 1024
    max_approved_script_bytes: int = 2 * 1024 * 1024
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    media_timeout_seconds: int = 120
    ai_provider: Literal["gemini", "local"] = Field(
        default="gemini",
        validation_alias="AI_PROVIDER",
    )
    local_ai_base_url: str = Field(default="", validation_alias="LOCAL_AI_BASE_URL")
    local_ai_model: str = Field(default="", validation_alias="LOCAL_AI_MODEL")
    local_ai_timeout_seconds: float = Field(
        default=90.0,
        gt=0,
        validation_alias="LOCAL_AI_TIMEOUT_SECONDS",
    )
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_detailed_model: str = Field(
        default="",
        validation_alias="GEMINI_DETAILED_MODEL",
    )
    gemini_model_prices_json: str = Field(
        default="",
        validation_alias="GEMINI_MODEL_PRICES_JSON",
    )
    gemini_job_cost_limit_usd: float = Field(default=2.0, gt=0)
    gemini_film_cost_limit_usd: float | None = Field(
        default=None,
        gt=0,
        validation_alias="GEMINI_FILM_COST_LIMIT_USD",
    )
    review_estimate_fixed_seconds: int = Field(default=75, ge=0)
    review_estimate_seconds_per_video_minute: int = Field(default=35, ge=0)
    gemini_timeout_seconds: float = 30.0
    gemini_file_upload_timeout_seconds: float = 1800.0
    gemini_file_processing_timeout_seconds: float = 180.0
    gemini_creative_timeout_seconds: float = 300.0
    # Retries apply only to HTTP 429 (rate limited) and 503 (unavailable) responses.
    # Cap for each on-demand draft (regeneration prompt or film continuity record).
    # The cost is added to the review job it belongs to.
    ai_draft_cost_limit_usd: float = Field(default=0.10, gt=0, le=5)
    # Results connectors (credentials only from the environment; never stored or logged).
    meta_access_token: str = ""
    meta_graph_api_version: str = Field(default="v27.0", pattern=r"^v\d{2}\.\d$")
    youtube_oauth_client_id: str = ""
    youtube_oauth_client_secret: str = ""
    youtube_oauth_refresh_token: str = ""
    # Re-prompt packs can be sent to a generation platform; requests are HMAC-signed.
    generation_webhook_url: str = ""
    generation_webhook_secret: str = ""
    # main_16: creative review pipeline.
    max_generated_image_bytes: int = 25 * 1024 * 1024
    max_audio_bytes: int = 100 * 1024 * 1024
    # "local" uses Articog's own image features; "dinov2" loads a DINOv2 model from DINOV2_MODEL_PATH
    # (needs torch and transformers installed and the model files downloaded beforehand).
    consistency_embedder: str = Field(default="local", pattern=r"^(local|dinov2)$")
    dinov2_model_path: str = ""
    # Optional Slack incoming-webhook address for revision-task notices (https://hooks.slack.com/...).
    slack_webhook_url: str = ""
    # Daily results sync for linked Meta and YouTube ads (UTC hour, 0-23); -1 turns it off.
    results_sync_hour_utc: int = Field(default=-1, ge=-1, le=23)
    gemini_max_retries: int = Field(default=2, ge=0, le=5)
    gemini_retry_base_seconds: float = Field(default=2.0, gt=0)
    gemini_retry_max_wait_seconds: float = Field(default=20.0, gt=0)
    # Optional video sampling settings. Off by default; confirm on the first live
    # test that the configured model accepts them before enabling in production.
    gemini_video_fps: float | None = Field(default=None, gt=0, le=24)
    gemini_media_resolution: Literal["", "low", "medium", "high"] = ""

    @field_validator("gemini_video_fps", mode="before")
    @classmethod
    def empty_video_fps_means_default(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("gemini_film_cost_limit_usd", mode="before")
    @classmethod
    def empty_film_cost_limit_uses_default(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def ai_model_label(self) -> str:
        return self.model_for_review_mode("standard")

    @property
    def effective_gemini_film_cost_limit_usd(self) -> float:
        return self.gemini_film_cost_limit_usd or self.gemini_job_cost_limit_usd

    def model_for_review_mode(self, review_mode: str) -> str:
        if self.ai_provider == "local":
            return self.local_ai_model
        if review_mode == "quick_scan":
            return self.gemini_model
        return self.gemini_detailed_model.strip() or self.gemini_model

    @property
    def safe_zone_by_placement(self) -> dict[str, SafeZoneMargins]:
        if self.safe_zone_config_json.strip():
            try:
                parsed: Any = json.loads(self.safe_zone_config_json)
            except json.JSONDecodeError as error:
                raise ValueError("ARTICOG_SAFE_ZONE_CONFIG_JSON must be a JSON object") from error
        else:
            config_path = Path(__file__).resolve().parents[1] / "config" / "safe_zones.json"
            try:
                parsed = json.loads(config_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as error:
                raise ValueError("The safe-zone config file is invalid.") from error
        if not isinstance(parsed, dict):
            raise ValueError("ARTICOG_SAFE_ZONE_CONFIG_JSON must map placements to margins")
        profiles = parsed.get("profiles", parsed)
        if not isinstance(profiles, dict):
            raise ValueError("Safe-zone profiles must be a JSON object")
        result: dict[str, SafeZoneMargins] = {}
        configured_placements: set[str] = set()
        for placement, margins in profiles.items():
            if not isinstance(placement, str) or not placement.strip():
                raise ValueError("Safe-zone placement names must be non-empty strings")
            key = re.sub(r"[^a-z0-9]+", "_", placement.strip().lower()).strip("_")
            if not key or key in configured_placements:
                raise ValueError("Safe-zone placement names must be unique after normalization")
            configured_placements.add(key)
            result[key] = SafeZoneMargins.model_validate(margins)
        missing = {"reels", "stories", "feed"} - set(result)
        if missing:
            raise ValueError(
                f"Safe-zone config is missing profiles: {', '.join(sorted(missing))}"
            )
        return result

@lru_cache
def get_settings() -> Settings:
    return Settings()
