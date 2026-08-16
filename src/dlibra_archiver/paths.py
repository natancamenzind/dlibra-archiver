from __future__ import annotations

import re
from pathlib import Path

DEFAULT_FILES_LAYOUT = "{press_title}/{year}/{month}"

_ISSUE_SUFFIX_RE = re.compile(
    r"""
    (?:
        \.\s*R\.?\s*\d{4}(?:\s*,?\s*Nr\.?\s*\d+)?
      | ,\s*\d{4}(?:\s*,?\s*nr\.?\s*\d+)?
      | \s+nr\.?\s*\d+
      | \s+Jg\.\s*\d+
    )\s*$
    """,
    re.IGNORECASE | re.VERBOSE,
)
_UNSAFE_COMPONENT_RE = re.compile(r'[<>:"|?*\\/\x00-\x1f]')
_WHITESPACE_RE = re.compile(r"\s+")


def press_title_from(title: str | None) -> str:
    if not title or not title.strip():
        return "unknown"
    first = title.split(";")[0].strip()
    previous = None
    while previous != first:
        previous = first
        first = _ISSUE_SUFFIX_RE.sub("", first).strip()
    sanitized = _UNSAFE_COMPONENT_RE.sub("-", first)
    sanitized = _WHITESPACE_RE.sub(" ", sanitized).strip(" .-")
    return sanitized[:120] if sanitized else "unknown"


def year_from(date: str | None) -> str:
    if not date:
        return "0000"
    match = re.search(r"\d{4}", date)
    return match.group(0) if match else "0000"


def month_from(date: str | None) -> str:
    if not date:
        return "00"
    match = re.search(r"\d{4}[-/.](\d{1,2})", date)
    if not match:
        return "00"
    month = int(match.group(1))
    if 1 <= month <= 12:
        return f"{month:02d}"
    return "00"


def classify(title: str | None, date: str | None) -> tuple[str, str, str]:
    return press_title_from(title), year_from(date), month_from(date)


def dest_dir(
    files_root: Path,
    press_title: str,
    year: str,
    month: str,
    layout: str = DEFAULT_FILES_LAYOUT,
) -> Path:
    try:
        rendered = layout.format(press_title=press_title, year=year, month=month)
    except KeyError as exc:
        raise ValueError(f"unknown files_layout placeholder: {exc}") from exc
    relative = Path(rendered)
    if ".." in relative.parts:
        raise ValueError("files_layout must not contain '..'")
    return files_root.joinpath(*relative.parts)


def to_stored_path(files_root: Path, dest_path: Path) -> str:
    """Path stored in `files.path`: relative to the parent of `files/` (typically cwd)."""
    return str(dest_path.relative_to(files_root.parent))


def from_stored_path(files_root: Path, stored: str) -> Path:
    return files_root.parent / stored
