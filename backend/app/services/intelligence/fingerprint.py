"""A small visual fingerprint of a video, computed locally with FFmpeg.

The fingerprint is used to spot look-alike ads (same setting, framing, colours
or layout), the way ad platforms group near-identical creatives. It needs no AI
model and no network: for a handful of frames it keeps a 64-bit difference hash
(overall layout and framing) and a coarse colour histogram (palette).
"""

from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from app.core.config import Settings, get_settings

FINGERPRINT_VERSION = 1
_WIDTH, _HEIGHT = 18, 16  # downsampled to 9x8 for the difference hash
_FRAME_COUNT = 9
_BINS = 4  # per colour channel, 64 bins in total


class FingerprintError(RuntimeError):
    pass


def sample_times(duration_seconds: float, count: int = _FRAME_COUNT) -> list[float]:
    if not math.isfinite(duration_seconds) or duration_seconds <= 0:
        raise FingerprintError("The video duration is unknown, so frames cannot be sampled.")
    end = max(0.0, duration_seconds - 0.05)
    first = min(0.5, end)
    if count <= 1:
        return [first]
    rest = [duration_seconds * (0.05 + 0.9 * index / (count - 2)) for index in range(count - 1)]
    times = [first, *rest]
    return [round(min(end, max(0.0, value)), 3) for value in times]


def _grab_rgb(binary: str, video_path: Path, seconds: float, timeout: int) -> np.ndarray:
    try:
        result = subprocess.run(
            [
                binary, "-nostdin", "-v", "error",
                "-ss", f"{seconds:.3f}",
                "-i", str(video_path),
                "-map", "0:v:0",
                "-frames:v", "1",
                "-vf", f"scale={_WIDTH}:{_HEIGHT}:flags=area",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
            ],
            check=True,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        raise FingerprintError("Frame sampling took too long.") from error
    except subprocess.CalledProcessError as error:
        raise FingerprintError("FFmpeg could not read a frame for the fingerprint.") from error
    expected = _WIDTH * _HEIGHT * 3
    if len(result.stdout) < expected:
        raise FingerprintError("FFmpeg returned an incomplete frame.")
    return np.frombuffer(result.stdout[:expected], dtype=np.uint8).reshape(_HEIGHT, _WIDTH, 3)


def frame_signature(rgb: np.ndarray) -> dict[str, Any]:
    """Difference hash, colour histogram and simple light/colour levels for one frame."""

    pixels = rgb.astype(np.float64)
    gray = pixels @ np.array([0.299, 0.587, 0.114])
    small = gray.reshape(8, 2, 9, 2).mean(axis=(1, 3))  # 16x18 -> 8x9
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    quantised = np.minimum((pixels // (256 // _BINS)).astype(int), _BINS - 1)
    index = quantised[..., 0] * _BINS * _BINS + quantised[..., 1] * _BINS + quantised[..., 2]
    histogram = np.bincount(index.flatten(), minlength=_BINS ** 3).astype(np.float64)
    histogram /= histogram.sum() or 1.0
    maximum = pixels.max(axis=2)
    minimum = pixels.min(axis=2)
    saturation = np.where(maximum > 0, (maximum - minimum) / np.maximum(maximum, 1), 0)
    return {
        "dhash": f"{value:016x}",
        "histogram": [round(float(item), 4) for item in histogram],
        "brightness": round(float(gray.mean() / 255.0), 4),
        "saturation": round(float(saturation.mean()), 4),
    }


def compute_fingerprint(
    video_path: Path,
    duration_seconds: float,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    binary = shutil.which(settings.ffmpeg_bin)
    if binary is None:
        raise FingerprintError("FFmpeg is not available.")
    frames = []
    for seconds in sample_times(duration_seconds):
        signature = frame_signature(_grab_rgb(binary, video_path, seconds, timeout=30))
        frames.append({"seconds": seconds, **signature})
    return {"version": FINGERPRINT_VERSION, "frames": frames}


def _hamming(first: str, second: str) -> int:
    return bin(int(first, 16) ^ int(second, 16)).count("1")


def _informative(frame: Mapping[str, Any]) -> bool:
    """Blank black or white frames match each other in every video, so skip them."""

    if not frame.get("dhash"):
        return False
    brightness = frame.get("brightness")
    blank = int(frame["dhash"], 16) == 0 and isinstance(brightness, (int, float)) and (
        brightness < 0.06 or brightness > 0.96
    )
    return not blank


def _mean_histogram(frames: Sequence[Mapping[str, Any]]) -> np.ndarray:
    rows = [np.asarray(frame["histogram"], dtype=np.float64) for frame in frames]
    return np.mean(rows, axis=0) if rows else np.zeros(_BINS ** 3)


def visual_similarity(first: Mapping[str, Any] | None, second: Mapping[str, Any] | None) -> float | None:
    """0 (nothing alike) to 1 (same look). None when either fingerprint is missing."""

    if not first or not second:
        return None
    frames_a = [frame for frame in first.get("frames", []) if _informative(frame)]
    frames_b = [frame for frame in second.get("frames", []) if _informative(frame)]
    if not frames_a or not frames_b:
        return None

    def best_matches(source: Sequence[Mapping[str, Any]], target: Sequence[Mapping[str, Any]]) -> float:
        return float(np.mean([
            max(1.0 - _hamming(frame["dhash"], other["dhash"]) / 64.0 for other in target)
            for frame in source
        ]))

    layout = (best_matches(frames_a, frames_b) + best_matches(frames_b, frames_a)) / 2
    # Two unrelated frames still share about half their hash bits by chance, so
    # rescale: 0.5 or less counts as unrelated, 1.0 as identical.
    layout = max(0.0, (layout - 0.5) / 0.5)
    histogram_a = _mean_histogram(frames_a)
    histogram_b = _mean_histogram(frames_b)
    palette = float(np.minimum(histogram_a, histogram_b).sum())
    return round(min(1.0, max(0.0, 0.6 * layout + 0.4 * palette)), 4)


def dominant_colours(fingerprint: Mapping[str, Any] | None, limit: int = 3) -> list[str]:
    """The most common colour bins as approximate hex colours."""

    if not fingerprint or not fingerprint.get("frames"):
        return []
    histogram = _mean_histogram(fingerprint["frames"])
    step = 256 // _BINS
    colours = []
    for index in np.argsort(histogram)[::-1][:limit]:
        if histogram[index] <= 0:
            continue
        red, rest = divmod(int(index), _BINS * _BINS)
        green, blue = divmod(rest, _BINS)
        colours.append("#{:02x}{:02x}{:02x}".format(*(value * step + step // 2 for value in (red, green, blue))))
    return colours
