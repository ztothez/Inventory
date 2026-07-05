from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class LstExtract:
    file_name: str
    material: str | None
    length_mm: int | None
    dimensions: str | None
    cutting_time_seconds: int | None


_TIME_RE = re.compile(
    r"DA,\d+,'INTERNAL_DATA',(?:101|103),1,[^\n]*'(\d{2}\s*:\s*\d{2}\s*:\s*\d{2})\s*\[h:min:s\]'",
    re.MULTILINE,
)

_DIMENSIONS_RE = re.compile(r'MSG\s*\(\s*["\']PART\s+DIMENSIONS\s*:\s*([^"\']+?)["\']', re.IGNORECASE)


def _time_to_seconds(value: str) -> int | None:
    if not value:
        return None
    parts = value.replace(" ", "").split(":")
    if len(parts) != 3:
        return None
    try:
        h, m, s = (int(p) for p in parts)
        return h * 3600 + m * 60 + s
    except ValueError:
        return None


def extract_time_seconds(text: str) -> int | None:
    m = _TIME_RE.search(text)
    if not m:
        return None
    return _time_to_seconds(m.group(1))


def extract_dimensions_and_length(text: str) -> tuple[str | None, int | None]:
    m = _DIMENSIONS_RE.search(text)
    if not m:
        return None, None
    dims_raw = m.group(1).strip()
    parts = re.split(r"\s*X\s*", dims_raw, flags=re.IGNORECASE)
    if not parts:
        return None, None
    # Drop corner radius if present (matches existing tool 3 logic)
    if len(parts) >= 4:
        parts.pop(3)
    try:
        length_mm = int(round(float(parts[0].strip().replace(",", "."))))
    except ValueError:
        length_mm = None
    dimensions = " X ".join(p.strip() for p in parts[1:] if p.strip()) or None
    return dimensions, length_mm


def extract_material(text: str) -> str | None:
    # Heuristic fallback: first quoted token like 1.4301, matching tool 3's fallback.
    m = re.search(r"(?:^|\n)[ \t]*(?:DA|\*)[^\n]*'(\d\.\d{3,4})'", text, flags=re.MULTILINE)
    return m.group(1) if m else None


def parse_lst(*, file_name: str, text: str) -> LstExtract:
    dimensions, length_mm = extract_dimensions_and_length(text)
    return LstExtract(
        file_name=file_name,
        material=extract_material(text),
        length_mm=length_mm,
        dimensions=dimensions,
        cutting_time_seconds=extract_time_seconds(text),
    )

