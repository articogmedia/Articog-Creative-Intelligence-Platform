"""Branded PDF review reports and edit markers for Premiere Pro and DaVinci Resolve.

The PDF writer is self-contained (no extra packages): A4 pages, Helvetica, a black Articog band.
Text outside Latin-1 (for example Telugu or Hindi script) is romanised first, because the built-in
PDF fonts cannot draw those scripts.
"""

from __future__ import annotations

import html
import unicodedata
from datetime import datetime, timezone
from typing import Any, Sequence

PAGE_W, PAGE_H, MARGIN = 595.0, 842.0, 48.0
_REPLACE = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u2026": "...", "\u00a0": " ",
            "\u2192": "->", "\u2264": "<=", "\u2265": ">=", "\u00d7": "x"}


def _latin(text: Any) -> str:
    value = "" if text is None else str(text)
    for key, replacement in _REPLACE.items():
        value = value.replace(key, replacement)
    if any(ord(ch) > 255 for ch in value):
        try:
            from app.services.transliteration import romanize

            value = romanize(value)
        except Exception:
            pass
        value = unicodedata.normalize("NFKD", value).encode("latin-1", "ignore").decode("latin-1")
    return value


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(text: str, size: float, width: float, bold: bool = False) -> list[str]:
    factor = 0.56 if bold else 0.52
    limit = max(10, int(width / (size * factor)))
    lines: list[str] = []
    for paragraph in _latin(text).splitlines() or [""]:
        words = paragraph.split()
        line = ""
        for word in words:
            candidate = f"{line} {word}".strip()
            if len(candidate) > limit and line:
                lines.append(line)
                line = word
            else:
                line = candidate
        lines.append(line)
    return lines


class _Pdf:
    def __init__(self, footer: str) -> None:
        self.pages: list[list[str]] = []
        self.footer = footer
        self.y = 0.0
        self.new_page()

    def new_page(self) -> None:
        self.pages.append([])
        self.y = PAGE_H - MARGIN
        ops = self.pages[-1]
        ops.append(f"0 0 0 rg 0 {PAGE_H - 34:.1f} {PAGE_W:.1f} 34 re f")
        ops.append(f"BT /F2 11 Tf 1 1 1 rg {MARGIN:.1f} {PAGE_H - 22:.1f} Td ({_escape('ARTICOG  CREATIVE INTELLIGENCE')}) Tj ET")
        self.y = PAGE_H - 34 - 26

    def ensure(self, height: float) -> None:
        if self.y - height < MARGIN + 20:
            self.new_page()

    def text(self, text: str, size: float = 10, bold: bool = False, colour: str = "0 0 0", gap: float = 4, indent: float = 0) -> None:
        for line in _wrap(text, size, PAGE_W - 2 * MARGIN - indent, bold):
            self.ensure(size + 2)
            self.pages[-1].append(f"BT /{'F2' if bold else 'F1'} {size} Tf {colour} rg {MARGIN + indent:.1f} {self.y - size:.1f} Td ({_escape(line)}) Tj ET")
            self.y -= size + 3
        self.y -= gap

    def rule(self) -> None:
        self.ensure(8)
        self.pages[-1].append(f"0.8 0.8 0.8 RG 0.6 w {MARGIN:.1f} {self.y:.1f} m {PAGE_W - MARGIN:.1f} {self.y:.1f} l S")
        self.y -= 10

    def row(self, cells: Sequence[str], widths: Sequence[float], bold: bool = False, size: float = 9) -> None:
        wrapped = [_wrap(cell, size, w - 6, bold) for cell, w in zip(cells, widths)]
        height = max(len(lines) for lines in wrapped) * (size + 3) + 4
        self.ensure(height)
        x = MARGIN
        for lines, width in zip(wrapped, widths):
            y = self.y - size
            for line in lines:
                self.pages[-1].append(f"BT /{'F2' if bold else 'F1'} {size} Tf 0 0 0 rg {x + 2:.1f} {y:.1f} Td ({_escape(line)}) Tj ET")
                y -= size + 3
            x += width
        self.y -= height
        self.pages[-1].append(f"0.88 0.88 0.88 RG 0.4 w {MARGIN:.1f} {self.y + 2:.1f} m {PAGE_W - MARGIN:.1f} {self.y + 2:.1f} l S")

    def render(self) -> bytes:
        objects: list[bytes] = []
        objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        kids = " ".join(f"{5 + i * 2} 0 R" for i in range(len(self.pages)))
        objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(self.pages)} >>".encode())
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        for number, ops in enumerate(self.pages, start=1):
            footer = f"BT /F1 8 Tf 0.4 0.4 0.4 rg {MARGIN:.1f} 28 Td ({_escape(_latin(self.footer))}   |   Page {number} of {len(self.pages)}) Tj ET"
            stream = "\n".join([*ops, footer]).encode("latin-1", "replace")
            page_index = len(objects) + 1
            objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W:.0f} {PAGE_H:.0f}] "
                           f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {page_index + 1} 0 R >>".encode())
            objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for index, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
        for offset in offsets:
            out += f"{offset:010d} 00000 n \n".encode()
        out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        return bytes(out)


def review_pdf(*, title: str, subtitle: str, benchmark: dict[str, Any], cards: Sequence[dict[str, Any]],
               findings: Sequence[dict[str, Any]], notes: Sequence[str] = ()) -> bytes:
    stamp = datetime.now(timezone.utc).strftime("%d %B %Y")
    pdf = _Pdf(f"{title}  |  {stamp}")
    pdf.text(title, size=20, bold=True, gap=2)
    pdf.text(subtitle, size=10, colour="0.35 0.35 0.35", gap=10)
    overall = benchmark.get("overall_score")
    pdf.text(f"Score {overall:.2f} / 10   |   Benchmark {benchmark.get('benchmark', 8.5):.1f}   |   {benchmark.get('status_label', 'Not verified')}"
             if overall is not None else f"Score not verified yet   |   Benchmark {benchmark.get('benchmark', 8.5):.1f}", size=13, bold=True, gap=4)
    pdf.text(f"{benchmark.get('passed_count', 0)} parameters passed, {benchmark.get('below_count', 0)} below benchmark, "
             f"{benchmark.get('not_verified_count', 0)} not verified. Mode: {benchmark.get('mode', 'advisory')}.", size=9, gap=8)
    if benchmark.get("blockers"):
        pdf.text("Before approval", size=12, bold=True, gap=2)
        for blocker in benchmark["blockers"]:
            pdf.text(f"- {blocker}", size=9, gap=1, indent=6)
        pdf.y -= 6
    parameters = benchmark.get("parameters") or []
    if parameters:
        pdf.text("Parameters", size=12, bold=True, gap=4)
        widths = [230, 50, 60, 159]
        pdf.row(["Parameter", "Weight", "Score", "Status"], widths, bold=True)
        for p in parameters:
            score = f"{p['score']:.1f}" if p.get("score") is not None else "-"
            status = {"passed": "Passed", "below_benchmark": "Below benchmark", "not_verified": "Not verified",
                      "not_applicable": "Not applicable"}.get(p["status"], p["status"])
            pdf.row([p["label"] + (" (mandatory)" if p.get("mandatory") else ""), f"{p.get('weight', 0)}%", score, status], widths)
        pdf.y -= 8
    if cards:
        pdf.text("Corrections", size=12, bold=True, gap=4)
        for card in list(cards)[:25]:
            pdf.ensure(60)
            gap = f"   Score {card['current_score']:.1f}, required {card['required_score']:.1f}" if card.get("current_score") is not None and card.get("required_score") is not None else ""
            pdf.text(f"[{(card.get('severity') or '').replace('_', ' ')}] {card.get('title')}{gap}", size=10, bold=True, gap=1)
            if card.get("problem"):
                pdf.text(f"Problem: {card['problem']}", size=9, gap=1, indent=8)
            pdf.text(f"Correction: {card.get('required_correction') or ''}  ({card.get('method_label') or ''})", size=9, gap=1, indent=8)
            prompt = (card.get("generation") or {}).get("prompt") or card.get("prompt")
            if prompt:
                pdf.text(f"Prompt: {prompt}", size=8, colour="0.25 0.25 0.25", gap=1, indent=8)
            pdf.y -= 5
    if findings:
        pdf.rule()
        pdf.text("Findings", size=12, bold=True, gap=4)
        widths = [60, 70, 369]
        pdf.row(["Time", "Severity", "Finding"], widths, bold=True)
        for finding in list(findings)[:60]:
            time = f"{finding['start']:.1f}s" if isinstance(finding.get("start"), (int, float)) else "-"
            pdf.row([time, (finding.get("severity") or "").replace("_", " "), f"{finding.get('title')}. {finding.get('fix') or ''}"], widths)
    for note in notes:
        pdf.text(note, size=8, colour="0.4 0.4 0.4", gap=2)
    return pdf.render()


# --- edit markers -------------------------------------------------------------------------------

_RESOLVE_COLOURS = {"must_fix": "ResolveColorRed", "should_fix": "ResolveColorYellow", "can_accept": "ResolveColorBlue"}


def _timecode(seconds: float, fps: int) -> str:
    frames = int(round(seconds * fps))
    hours, rest = divmod(frames, 3600 * fps)
    minutes, rest = divmod(rest, 60 * fps)
    secs, frame = divmod(rest, fps)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}:{frame:02d}"


def resolve_edl(markers: Sequence[dict[str, Any]], *, title: str, fps: int, start_hour: int = 1) -> str:
    """DaVinci Resolve 'Timeline Markers from EDL' format, one event per marker."""
    offset = start_hour * 3600
    lines = [f"TITLE: {_latin(title)[:60]}", "FCM: NON-DROP FRAME", ""]
    for index, marker in enumerate(markers, start=1):
        start = float(marker["start"])
        end = max(start + 1 / fps, float(marker.get("end") or start))
        duration_frames = max(1, int(round((end - start) * fps)))
        tc_in, tc_out = _timecode(offset + start, fps), _timecode(offset + start + 1 / fps, fps)
        name = _latin(marker["name"]).replace("|", "/")[:120]
        lines.append(f"{index:03d}  001      V     C        {tc_in} {tc_out} {tc_in} {tc_out}  ")
        lines.append(f" |C:{_RESOLVE_COLOURS.get(marker.get('severity'), 'ResolveColorBlue')} |M:{name} |D:{duration_frames}")
        lines.append("")
    return "\n".join(lines)


def premiere_xml(markers: Sequence[dict[str, Any]], *, title: str, fps: int, duration: float) -> str:
    """Final Cut Pro 7 XML (xmeml) sequence with markers; Premiere Pro imports it with File > Import."""
    total = int(round(duration * fps))
    items = []
    for marker in markers:
        start = int(round(float(marker["start"]) * fps))
        end = int(round(float(marker.get("end") or marker["start"]) * fps))
        items.append(
            "    <marker>\n"
            f"      <name>{html.escape(_latin(marker['name'])[:120])}</name>\n"
            f"      <comment>{html.escape(_latin(marker.get('comment') or '')[:500])}</comment>\n"
            f"      <in>{start}</in>\n      <out>{end if end > start else -1}</out>\n"
            "    </marker>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">\n  <sequence>\n'
        f"    <name>{html.escape(_latin(title)[:120])} - Articog review markers</name>\n"
        f"    <duration>{total}</duration>\n    <rate><timebase>{fps}</timebase><ntsc>FALSE</ntsc></rate>\n"
        + "\n".join(items) + "\n"
        "    <media><video><format><samplecharacteristics>"
        f"<rate><timebase>{fps}</timebase><ntsc>FALSE</ntsc></rate></samplecharacteristics></format></video></media>\n"
        "  </sequence>\n</xmeml>\n"
    )


def markers_csv(markers: Sequence[dict[str, Any]], fps: int) -> str:
    def cell(value: Any) -> str:
        text = _latin(value)
        if text.startswith(("=", "+", "-", "@")):
            text = "'" + text
        return '"' + text.replace('"', '""') + '"'

    rows = ["Marker,In,Out,Severity,Correction"]
    for marker in markers:
        rows.append(",".join([cell(marker["name"]), cell(_timecode(float(marker["start"]), fps)),
                              cell(_timecode(float(marker.get("end") or marker["start"]), fps)), cell(marker.get("severity") or ""),
                              cell(marker.get("comment") or "")]))
    return "\n".join(rows) + "\n"
