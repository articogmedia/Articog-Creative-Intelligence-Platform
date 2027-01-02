import re
from collections.abc import Mapping


SEVERITY_COLUMNS: dict[str, dict[str, str]] = {
    "main_character_face_changes": {
        "reel_or_meta_ad": "must_fix",
        "product_video": "must_fix",
        "brand_film": "must_fix",
        "feature_film": "must_fix",
    },
    "product_logo_or_pack_wrong": {
        "reel_or_meta_ad": "must_fix",
        "product_video": "must_fix",
        "brand_film": "must_fix",
        "feature_film": "must_fix",
    },
    "hand_or_finger_fault_in_focus": {
        "reel_or_meta_ad": "must_fix",
        "product_video": "must_fix",
        "brand_film": "must_fix",
        "feature_film": "must_fix",
    },
    "lip_sync_slightly_off": {
        "reel_or_meta_ad": "should_fix",
        "product_video": "should_fix",
        "brand_film": "must_fix",
        "feature_film": "must_fix",
    },
    "background_object_changes_between_shots": {
        "reel_or_meta_ad": "can_accept",
        "product_video": "should_fix",
        "brand_film": "should_fix",
        "feature_film": "must_fix",
    },
    "light_or_time_of_day_shifts": {
        "reel_or_meta_ad": "can_accept",
        "product_video": "can_accept",
        "brand_film": "should_fix",
        "feature_film": "must_fix",
    },
    "small_texture_flicker": {
        "reel_or_meta_ad": "can_accept",
        "product_video": "can_accept",
        "brand_film": "should_fix",
        "feature_film": "must_fix",
    },
}

# Every video type maps to one of the four columns in the plan's severity table
# (section 3). The first six follow the plan directly. The others use the
# nearest column and can be changed by the creative lead:
#   trailer, corporate, documentary, vertical episodic -> brand_film: watched as
#     story or brand pieces, often on larger screens, so continuity matters more
#     than in a reel.
#   D2C commercial, education, recruitment/real estate -> product_video: judged
#     mainly on whether what is shown is accurate.
#   feature film -> feature_film.
SEVERITY_PROFILE_BY_VIDEO_TYPE = {
    "meta_ad": "reel_or_meta_ad",
    "organic_reel": "reel_or_meta_ad",
    "ugc_ad": "reel_or_meta_ad",
    "youtube_ad": "reel_or_meta_ad",
    "product_demo": "product_video",
    "brand_film": "brand_film",
    "trailer": "brand_film",
    "corporate_b2b_film": "brand_film",
    "documentary_testimonial": "brand_film",
    "vertical_episodic_fiction": "brand_film",
    "d2c_product_commercial": "product_video",
    "education_training": "product_video",
    "recruitment_real_estate": "product_video",
    "tv_commercial": "brand_film",
    "feature_film": "feature_film",
}

_FAULT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "main_character_face_changes",
        re.compile(
            r"\b(?:face|facial|character identity)\b.{0,80}"
            r"\b(?:change|shift|different|inconsistent|mismatch|drift)\w*"
            r"|\b(?:change|shift|different|inconsistent|mismatch|drift)\w*.{0,80}"
            r"\b(?:face|facial|character identity)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "product_logo_or_pack_wrong",
        re.compile(
            r"\b(?:product|logo|pack|packaging)\b.{0,80}"
            r"\b(?:wrong|incorrect|change|different|inconsistent|mismatch|identity)\b"
            r"|\b(?:wrong|incorrect|change|different|inconsistent|mismatch)\b.{0,80}"
            r"\b(?:product|logo|pack|packaging)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "hand_or_finger_fault_in_focus",
        re.compile(
            r"\b(?:hand|hands|finger|fingers)\b.{0,80}"
            r"\b(?:fault|distort|extra|missing|fused|anatom|inconsistent|wrong|anomal)\w*"
            r"|\b(?:fault|distort|extra|missing|fused|anatom|inconsistent|wrong|anomal)\w*"
            r".{0,80}\b(?:hand|hands|finger|fingers)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "lip_sync_slightly_off",
        re.compile(r"\blip[\s-]?sync\b|\bmouth movement\b", re.IGNORECASE),
    ),
    (
        "background_object_changes_between_shots",
        re.compile(
            r"\bbackground\b.{0,80}\b(?:object|prop|item)s?\b.{0,80}"
            r"\b(?:change|shift|different|inconsistent|mismatch|continuity)\w*"
            r"|\b(?:change|shift|different|inconsistent|mismatch|continuity)\w*"
            r".{0,80}\bbackground\b.{0,80}\b(?:object|prop|item)s?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "light_or_time_of_day_shifts",
        re.compile(
            r"\b(?:light|lighting|time of day|shadow)s?\b.{0,80}"
            r"\b(?:shift|change|different|inconsistent|mismatch|continuity)\w*"
            r"|\b(?:shift|change|different|inconsistent|mismatch|continuity)\w*"
            r".{0,80}\b(?:light|lighting|time of day|shadow)s?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "small_texture_flicker",
        re.compile(r"\btexture\b.{0,80}\b(?:flicker|shimmer|crawl)\w*", re.IGNORECASE),
    ),
)


def identify_severity_fault(
    *,
    code: str,
    title: str,
    description: str,
) -> str | None:
    text = " ".join((code, title, description))
    for fault_id, pattern in _FAULT_PATTERNS:
        if pattern.search(text):
            return fault_id
    return None


def severity_for_finding(
    *,
    video_type: str,
    code: str,
    title: str,
    description: str,
    current_severity: str,
) -> str:
    profile = SEVERITY_PROFILE_BY_VIDEO_TYPE.get(video_type)
    if profile is None:
        return current_severity
    fault = identify_severity_fault(code=code, title=title, description=description)
    if fault is None:
        return current_severity
    severity_by_profile: Mapping[str, str] = SEVERITY_COLUMNS[fault]
    return severity_by_profile.get(profile, current_severity)
