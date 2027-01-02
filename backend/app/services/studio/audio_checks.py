"""Audio and voiceover checks that need no AI: loudness, true peak, clipping, noise floor, silences,
speaking pace and, when local transcription is available, a word-level comparison with the script."""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from app.core.config import get_settings

# Delivery targets: integrated loudness (LUFS) and tolerance, maximum true peak (dBTP).
LOUDNESS_TARGETS = {
    "digital": {"lufs": -14.0, "tolerance": 2.0, "true_peak": -1.0, "label": "online platforms (about -14 LUFS)"},
    "broadcast_ebu": {"lufs": -23.0, "tolerance": 1.0, "true_peak": -1.0, "label": "broadcast, EBU R128 (-23 LUFS)"},
    "broadcast_atsc": {"lufs": -24.0, "tolerance": 2.0, "true_peak": -2.0, "label": "broadcast, ATSC A/85 (-24 LKFS)"},
}
WORDS_PER_SECOND = {"en": 2.5, "hi": 2.3, "te": 2.0}


class AudioCheckError(RuntimeError):
    pass


def _number(pattern: str, text: str) -> float | None:
    matches = re.findall(pattern, text)
    if not matches:
        return None
    try:
        return float(matches[-1])
    except ValueError:
        return None


def measure_audio(path: Path) -> dict[str, Any]:
    settings = get_settings()
    ffmpeg = shutil.which(settings.ffmpeg_bin)
    ffprobe = shutil.which(getattr(settings, "ffprobe_bin", "ffprobe") or "ffprobe")
    if ffmpeg is None or ffprobe is None:
        raise AudioCheckError("FFmpeg is not available on the server.")
    try:
        probe = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=sample_rate,channels:format=duration", "-of", "default=noprint_wrappers=1", str(path)],
            capture_output=True, text=True, timeout=60, check=True,
        ).stdout
        analysis = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
             "ebur128=peak=true,astats=metadata=0,silencedetect=n=-45dB:d=1.5", "-f", "null", "-"],
            capture_output=True, text=True, timeout=600, check=True,
        ).stderr
    except subprocess.TimeoutExpired as error:
        raise AudioCheckError("The audio took too long to analyse.") from error
    except subprocess.CalledProcessError as error:
        raise AudioCheckError("FFmpeg could not read this audio file.") from error
    duration = _number(r"duration=([0-9.]+)", probe)
    if duration is None:
        raise AudioCheckError("The file has no readable audio stream.")
    summary = analysis.split("Summary:")[-1]
    silences = [
        {"start": float(start), "end": float(end)}
        for start, end in zip(
            re.findall(r"silence_start: (-?[0-9.]+)", analysis),
            re.findall(r"silence_end: (-?[0-9.]+)", analysis),
        )
    ]
    peak_db = _number(r"Peak level dB: (-?[0-9.inf]+)", analysis)
    peak_count = _number(r"Peak count: ([0-9.]+)", analysis)
    return {
        "duration_seconds": round(duration, 2),
        "sample_rate": int(_number(r"sample_rate=([0-9]+)", probe) or 0),
        "channels": int(_number(r"channels=([0-9]+)", probe) or 0),
        "integrated_lufs": _number(r"I:\s+(-?[0-9.]+) LUFS", summary),
        "loudness_range_lu": _number(r"LRA:\s+(-?[0-9.]+) LU", summary),
        "true_peak_dbtp": _number(r"Peak:\s+(-?[0-9.]+) dBFS", summary),
        "sample_peak_dbfs": peak_db,
        "peak_sample_count": int(peak_count) if peak_count is not None else None,
        "rms_dbfs": _number(r"RMS level dB: (-?[0-9.]+)", analysis),
        "noise_floor_dbfs": _number(r"Noise floor dB: (-?[0-9.]+)", analysis),
        "silences": silences[:50],
    }


def audio_findings(measures: dict[str, Any], *, target: str = "digital", target_duration: float | None = None) -> list[dict[str, Any]]:
    spec = LOUDNESS_TARGETS.get(target, LOUDNESS_TARGETS["digital"])
    findings: list[dict[str, Any]] = []
    lufs = measures.get("integrated_lufs")
    if lufs is not None and abs(lufs - spec["lufs"]) > spec["tolerance"]:
        direction = "too quiet" if lufs < spec["lufs"] else "too loud"
        findings.append({
            "code": "AUDIO_LOUDNESS_OFF_TARGET", "severity": "should_fix", "area": "loudness_technical",
            "title": f"Loudness {lufs:.1f} LUFS is {direction} for {spec['label']}",
            "detail": f"Target {spec['lufs']:.0f} LUFS, within {spec['tolerance']:.0f} LU.",
            "fix": f"Normalise the mix to {spec['lufs']:.0f} LUFS in the audio mix.", "method": "audio_mix",
        })
    true_peak = measures.get("true_peak_dbtp")
    if true_peak is not None and true_peak > spec["true_peak"]:
        findings.append({
            "code": "AUDIO_TRUE_PEAK_HIGH", "severity": "must_fix" if true_peak >= 0 else "should_fix", "area": "loudness_technical",
            "title": f"True peak {true_peak:.1f} dBTP is above {spec['true_peak']:.0f} dBTP",
            "detail": "Peaks this high can distort on phones and fail broadcast checks.",
            "fix": f"Apply a true-peak limiter at {spec['true_peak']:.0f} dBTP.", "method": "audio_mix",
        })
    sample_peak = measures.get("sample_peak_dbfs")
    if sample_peak is not None and sample_peak >= -0.1 and (measures.get("peak_sample_count") or 0) >= 3:
        findings.append({
            "code": "AUDIO_CLIPPING", "severity": "must_fix", "area": "noise_artifacts",
            "title": "The audio is clipping",
            "detail": f"{measures['peak_sample_count']} samples sit at full scale.",
            "fix": "Re-export from the original mix with lower gain; clipped audio cannot be repaired cleanly.", "method": "audio_mix",
        })
    noise_floor = measures.get("noise_floor_dbfs")
    if noise_floor is not None and noise_floor > -50 and measures.get("silences") == []:
        findings.append({
            "code": "AUDIO_NOISE_FLOOR_HIGH", "severity": "can_accept", "area": "noise_artifacts",
            "title": f"Background noise floor around {noise_floor:.0f} dBFS",
            "detail": "There is no quiet moment, so noise could not be confirmed. Check by ear.",
            "fix": "Apply noise reduction to the voice track if hiss or room noise is audible.", "method": "audio_mix",
            "human_check": True,
        })
    long_silences = [item for item in measures.get("silences", []) if item["end"] - item["start"] >= 2.0]
    if long_silences:
        first = long_silences[0]
        findings.append({
            "code": "AUDIO_LONG_SILENCE", "severity": "should_fix", "area": "pacing",
            "title": f"{len(long_silences)} silent gap(s) of 2 seconds or more",
            "detail": f"The first runs from {first['start']:.1f}s to {first['end']:.1f}s.",
            "fix": "Tighten the gaps, or add music or sound under them.", "method": "trim_restructure",
            "start_seconds": first["start"], "end_seconds": first["end"],
        })
    duration = measures.get("duration_seconds")
    if target_duration and duration and abs(duration - target_duration) / target_duration > 0.1:
        findings.append({
            "code": "AUDIO_DURATION_OFF_TARGET", "severity": "should_fix", "area": "pacing",
            "title": f"Runs {duration:.1f}s against a {target_duration:.0f}s target",
            "detail": "More than 10% away from the target length.",
            "fix": "Re-time the read or edit lines to fit the target.", "method": "regenerate_vo_line",
        })
    return findings


async def transcribe_if_available(path: Path, language: str | None) -> dict[str, Any] | None:
    """Local Faster Whisper transcription; None when the model is not available on this server."""
    try:
        from app.services.media.transcription import WhisperTranscriber

        transcript = await WhisperTranscriber().transcribe(path, language_hint=language)
    except Exception:  # model files missing, package missing or decode failure: the check stays unverified
        return None
    return {
        "language": transcript.detected_language,
        "segments": [
            {"start": segment.start_seconds, "end": segment.end_seconds, "text": segment.text}
            for segment in transcript.segments
        ],
        "text": " ".join(segment.text for segment in transcript.segments).strip(),
    }


def _words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.casefold())


def compare_with_script(transcript_text: str, script_text: str) -> dict[str, Any]:
    spoken = _words(transcript_text)
    written = _words(script_text)
    matcher = SequenceMatcher(a=written, b=spoken, autojunk=False)
    missing: list[str] = []
    added: list[str] = []
    for tag, a1, a2, b1, b2 in matcher.get_opcodes():
        if tag in {"delete", "replace"}:
            missing.append(" ".join(written[a1:a2]))
        if tag in {"insert", "replace"}:
            added.append(" ".join(spoken[b1:b2]))
    return {
        "match_ratio": round(matcher.ratio(), 3),
        "missing_from_recording": [item for item in missing if item][:20],
        "not_in_script": [item for item in added if item][:20],
    }


def speaking_rate(text: str, duration: float, language: str = "en") -> dict[str, Any]:
    words = len(_words(text))
    rate = words / duration if duration > 0 else 0.0
    expected = WORDS_PER_SECOND.get((language or "en")[:2], 2.5)
    return {"words": words, "words_per_second": round(rate, 2), "comfortable_rate": expected,
            "verdict": "fast" if rate > expected * 1.2 else "slow" if rate < expected * 0.7 else "comfortable"}


def run_audio_transcription(path: Path, language: str | None) -> dict[str, Any] | None:
    return asyncio.run(transcribe_if_available(path, language))
