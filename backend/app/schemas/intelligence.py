"""Request bodies for the creative intelligence routes."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator

from app.schemas.reviews import ApiSchema, VideoType


def _clean_list(values: list[str], limit: int, length: int) -> list[str]:
    cleaned: list[str] = []
    for value in values:
        text = " ".join(str(value).split())[:length]
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned[:limit]


class CreativeSetWrite(ApiSchema):
    name: str = Field(min_length=1, max_length=160)
    platform: Literal["meta", "youtube", "tiktok", "other"] = "meta"
    profile_ids: list[UUID] = Field(min_length=1, max_length=60)


class CompetitorAdCreate(ApiSchema):
    asset_id: UUID
    brand: str = Field(min_length=1, max_length=160)
    source_url: str | None = Field(default=None, max_length=1024)
    video_type: VideoType = VideoType.META_AD
    platform: str = Field(default="Meta", min_length=1, max_length=240)

    @field_validator("source_url")
    @classmethod
    def _https_only(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not value.startswith("https://"):
            raise ValueError("The source link must start with https://")
        return value


class LibraryQuestion(ApiSchema):
    question: str = Field(min_length=3, max_length=500)
    use_ai: bool = False


class ScriptCheckRequest(ApiSchema):
    text: str = Field(min_length=1, max_length=20000)
    video_type: VideoType = VideoType.META_AD
    language: str = Field(default="English", max_length=60)
    platform: str = Field(default="Meta", max_length=120)
    objective: str = Field(default="", max_length=300)
    audience: str = Field(default="", max_length=300)
    brand_names: list[str] = Field(default_factory=list, max_length=10)
    product_terms: list[str] = Field(default_factory=list, max_length=10)
    target_seconds: float | None = Field(default=None, gt=0, le=600)
    brand_kit_id: UUID | None = None
    use_ai: bool = False

    @field_validator("brand_names", "product_terms")
    @classmethod
    def _clean(cls, values: list[str]) -> list[str]:
        return _clean_list(values, 10, 80)


class BrandKitWrite(ApiSchema):
    name: str = Field(min_length=1, max_length=160)
    brand_names: list[str] = Field(default_factory=list, max_length=10)
    colours: list[str] = Field(default_factory=list, max_length=8)
    required_disclaimers: list[str] = Field(default_factory=list, max_length=20)
    banned_terms: list[str] = Field(default_factory=list, max_length=50)
    allowed_claims: list[str] = Field(default_factory=list, max_length=50)
    tone_notes: str | None = Field(default=None, max_length=2000)
    # Client preference memory.
    approved_directions: list[str] = Field(default_factory=list, max_length=30)
    rejected_directions: list[str] = Field(default_factory=list, max_length=30)
    preference_notes: str | None = Field(default=None, max_length=4000)

    @field_validator("brand_names", "required_disclaimers", "banned_terms", "allowed_claims", "approved_directions", "rejected_directions")
    @classmethod
    def _clean(cls, values: list[str]) -> list[str]:
        return _clean_list(values, 50, 300)

    @field_validator("colours")
    @classmethod
    def _hex(cls, values: list[str]) -> list[str]:
        from app.services.intelligence.brand import normalise_hex

        cleaned = []
        for value in values:
            colour = normalise_hex(str(value))
            if colour is None:
                raise ValueError(f"“{value}” is not a hex colour such as #E30613.")
            if colour not in cleaned:
                cleaned.append(colour)
        return cleaned


class ProjectBrandKitWrite(ApiSchema):
    brand_kit_id: UUID | None = None


class AdLinkCreate(ApiSchema):
    asset_id: UUID
    platform: Literal["meta", "youtube"]
    external_id: str = Field(min_length=3, max_length=128)
    account_id: str = Field(min_length=1, max_length=128)
    client_id: str = Field(min_length=1, max_length=128)
    consent: bool

    @field_validator("external_id", "account_id", "client_id")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field is required.")
        return value


class VersionFamilyMember(ApiSchema):
    asset_id: UUID
    role: Literal["master", "cutdown", "format", "language"]
    target_seconds: float | None = Field(default=None, gt=0, le=600)
    aspect: Literal["9:16", "4:5", "1:1", "16:9"] | None = None
    language: str | None = Field(default=None, max_length=40)


class VersionFamilyWrite(ApiSchema):
    name: str = Field(min_length=1, max_length=160)
    master_asset_id: UUID
    members: list[VersionFamilyMember] = Field(min_length=1, max_length=20)


class ArtifactLabelWrite(ApiSchema):
    category: str = Field(min_length=1, max_length=48)
    note: str | None = Field(default=None, max_length=1000)
