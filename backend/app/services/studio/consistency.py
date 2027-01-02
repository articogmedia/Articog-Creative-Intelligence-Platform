"""Articog consistency engine: compare generated images and video shots with locked references.

For each locked character, location or product reference the tool stores one feature vector per
reference image. A generated image, or the first, middle and last frame of every video shot, is
compared with each reference. The engine reports two things:

* reference drift: a shot or image that looks much less like the reference than the project's other
  shots do, or falls below the embedder's absolute line;
* change inside a shot: the first and last frames of one shot differ sharply without a cut, which is
  how morphing products, faces and wardrobe usually show up.

These are measurements, not verdicts: whole-frame features cannot prove identity, so every flag says
"check by eye" and links the frames.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from statistics import median
from typing import Any, Sequence

import numpy as np

from app.core.config import get_settings
from app.services.studio.embeddings import LOCAL_EMBEDDER, get_embedder, read_image_rgb, similarity

# Lines below which a match is flagged, per embedder family. Calibrate with real Articog shots.
ABSOLUTE_LINES = {"local": 0.55, "dinov2": 0.45}
RELATIVE_DROP = 0.15
INSIDE_SHOT_LINE = {"local": 0.72, "dinov2": 0.6}


def _family(embedder_name: str) -> str:
    return "dinov2" if embedder_name.startswith("dinov2") else "local"


def embed_image_file(path: Path) -> dict[str, Any]:
    embedder = get_embedder()
    rgb = read_image_rgb(path)
    return {"embedder": embedder.name, "vector": embedder.embed(rgb)}


def grab_frame(video_path: Path, seconds: float, width: int = 320) -> np.ndarray:
    settings = get_settings()
    binary = shutil.which(settings.ffmpeg_bin)
    if binary is None:
        raise RuntimeError("FFmpeg is not available.")
    result = subprocess.run(
        [binary, "-v", "error", "-ss", f"{max(0.0, seconds):.3f}", "-i", str(video_path), "-frames:v", "1",
         "-vf", f"scale={width}:-2", "-f", "image2pipe", "-vcodec", "png", "-"],
        capture_output=True, timeout=60, check=True,
    )
    import cv2

    image = cv2.imdecode(np.frombuffer(result.stdout, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError("FFmpeg returned no frame.")
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def shots_from_cuts(cuts: Sequence[float], duration: float) -> list[tuple[float, float]]:
    points = sorted({0.0, *[round(float(c), 3) for c in cuts if 0 < float(c) < duration]})
    bounds = [*points, duration]
    return [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1) if bounds[i + 1] - bounds[i] >= 0.2]


def reference_vectors(references: Sequence[dict[str, Any]], embedder_name: str) -> list[dict[str, Any]]:
    """Keep only vectors made by the same embedder: scores from different embedders do not mix."""
    out = []
    for reference in references:
        vectors = [item["vector"] for item in (reference.get("embeddings") or {}).values()
                   if isinstance(item, dict) and item.get("embedder") == embedder_name and item.get("vector")]
        if vectors:
            out.append({"id": reference["id"], "kind": reference["kind"], "name": reference["name"], "vectors": vectors})
    return out


def _best(vector: Sequence[float], reference: dict[str, Any]) -> float:
    scores = [similarity(vector, other) or 0.0 for other in reference["vectors"]]
    return max(scores) if scores else 0.0


def compare_vector(vector: Sequence[float], embedder_name: str, references: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    line = ABSOLUTE_LINES[_family(embedder_name)]
    results = []
    for reference in reference_vectors(references, embedder_name):
        score = _best(vector, reference)
        results.append({"reference_id": reference["id"], "kind": reference["kind"], "name": reference["name"],
                        "similarity": round(score, 4), "below_line": score < line})
    return results


def check_images(images: Sequence[dict[str, Any]], references: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """images: [{asset_id, label, embedding: {embedder, vector}}]."""
    rows = []
    findings = []
    for image in images:
        embedding = image.get("embedding") or {}
        if not embedding.get("vector"):
            continue
        matches = compare_vector(embedding["vector"], embedding["embedder"], references)
        rows.append({"asset_id": image["asset_id"], "label": image["label"], "matches": matches})
        for match in matches:
            if match["below_line"]:
                area = {"character": "character_consistency", "product": "product_accuracy", "location": "location_consistency"}.get(match["kind"], "visual_quality")
                findings.append({
                    "code": "REFERENCE_DRIFT", "severity": "should_fix", "area": area, "asset_id": image["asset_id"],
                    "title": f"{image['label']}: looks unlike the locked {match['kind']} reference “{match['name']}”",
                    "detail": f"Similarity {match['similarity']:.2f}. Check by eye: a very different framing lowers this too.",
                    "fix": f"Regenerate using “{match['name']}” as the primary reference.", "method": "regenerate_image",
                    "reference_id": match["reference_id"], "human_check": True,
                })
    return {"images": rows, "findings": findings, "reference_count": len(references)}


def rank_variants(images: Sequence[dict[str, Any]], consistency: dict[str, Any], technical: dict[str, float]) -> list[dict[str, Any]]:
    by_asset = {row["asset_id"]: row for row in consistency.get("images", [])}
    ranked = []
    for image in images:
        matches = by_asset.get(image["asset_id"], {}).get("matches", [])
        reference_score = round(float(np.mean([m["similarity"] for m in matches])) * 10, 2) if matches else None
        tech = technical.get(image["asset_id"], 0.0)
        overall = round(0.6 * reference_score + 0.4 * tech, 2) if reference_score is not None else tech
        ranked.append({"asset_id": image["asset_id"], "label": image["label"], "reference_match": reference_score,
                       "technical": tech, "overall": overall})
    ranked.sort(key=lambda item: -item["overall"])
    for position, item in enumerate(ranked, start=1):
        item["rank"] = position
    return ranked


def check_video(video_path: Path, duration: float, cuts: Sequence[float], references: Sequence[dict[str, Any]]) -> dict[str, Any]:
    embedder = get_embedder()
    family = _family(embedder.name)
    usable = reference_vectors(references, embedder.name)
    shots = shots_from_cuts(cuts, duration)
    rows: list[dict[str, Any]] = []
    for index, (start, end) in enumerate(shots, start=1):
        span = end - start
        times = [start + min(0.1, span / 4), start + span / 2, max(start, end - min(0.1, span / 4))]
        vectors = [embedder.embed(grab_frame(video_path, t)) for t in times]
        inside = similarity(vectors[0], vectors[-1])
        matches = []
        for reference in usable:
            score = max(_best(vector, reference) for vector in vectors)
            matches.append({"reference_id": reference["id"], "kind": reference["kind"], "name": reference["name"], "similarity": round(score, 4)})
        rows.append({"shot": index, "start": round(start, 2), "end": round(end, 2), "frames": [round(t, 2) for t in times],
                     "inside_shot_similarity": inside, "matches": matches})
    findings = []
    line = ABSOLUTE_LINES[family]
    for reference in usable:
        scores = [next(m["similarity"] for m in row["matches"] if m["reference_id"] == reference["id"]) for row in rows]
        if not scores:
            continue
        typical = median(scores)
        for row, score in zip(rows, scores):
            if score < line and score < typical - RELATIVE_DROP:
                area = {"character": "character_consistency", "product": "product_accuracy", "location": "location_consistency"}.get(reference["kind"], "visual_quality")
                findings.append({
                    "code": "SHOT_REFERENCE_DRIFT", "severity": "should_fix", "area": area,
                    "title": f"Shot {row['shot']} ({row['start']:.1f}-{row['end']:.1f}s) drifts from “{reference['name']}”",
                    "detail": f"Similarity {score:.2f} against {typical:.2f} for a typical shot. Check by eye.",
                    "fix": f"Regenerate shot {row['shot']} with “{reference['name']}” as the primary reference.",
                    "method": "regenerate_shot", "start_seconds": row["start"], "end_seconds": row["end"],
                    "shot_label": f"Shot {row['shot']:02d}", "reference_id": reference["id"], "human_check": True,
                })
    inside_line = INSIDE_SHOT_LINE[family]
    for row in rows:
        if row["inside_shot_similarity"] is not None and row["inside_shot_similarity"] < inside_line and row["end"] - row["start"] >= 1.0:
            findings.append({
                "code": "SHOT_CHANGES_WITHOUT_CUT", "severity": "should_fix", "area": "visual_quality",
                "title": f"Shot {row['shot']} changes a lot between its first and last frame",
                "detail": f"Similarity {row['inside_shot_similarity']:.2f} with no cut detected. This is how morphing faces, products and "
                          "wardrobe usually show; a fast camera move can cause it too. Check by eye.",
                "fix": "If something morphs, regenerate the shot shorter, or cut before the change.",
                "method": "regenerate_shot", "start_seconds": row["start"], "end_seconds": row["end"],
                "shot_label": f"Shot {row['shot']:02d}", "human_check": True,
            })
    return {"embedder": embedder.name, "shots": rows, "findings": findings, "references_used": len(usable),
            "references_skipped": len(references) - len(usable), "local_embedder": embedder.name == LOCAL_EMBEDDER}
