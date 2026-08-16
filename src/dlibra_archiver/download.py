from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import httpx

from dlibra_archiver.paths import (
    DEFAULT_FILES_LAYOUT,
    classify,
    dest_dir,
    to_stored_path,
)

logger = logging.getLogger(__name__)

EXTENSION_BY_CONTENT_TYPE = {
    "image/x.djvu": ".djvu",
    "application/pdf": ".pdf",
}

_BLOCK_PAGE_RETRY_SECONDS = 20.0
_BLOCK_PAGE_MAX_ATTEMPTS = 6
_HTML_MARKERS = (
    b"<!doctype html",
    b"<html",
    b"high load - verifying browser",
    b"site is under high load",
    b"cf-browser-verification",
    b"just a moment...",
    b"attention required! | cloudflare",
)

_FILENAME_STAR_RE = re.compile(r"filename\*=(?P<charset>[^']*)'(?P<lang>[^']*)'(?P<value>\S+)", re.IGNORECASE)
_FILENAME_RE = re.compile(r'filename="?(?P<value>[^";]+)"?', re.IGNORECASE)


def parse_content_disposition_filename(header_value: str | None) -> str | None:
    if not header_value:
        return None
    star_match = _FILENAME_STAR_RE.search(header_value)
    if star_match:
        return urllib.parse.unquote(star_match.group("value"), encoding=star_match.group("charset") or "utf-8")
    match = _FILENAME_RE.search(header_value)
    if match:
        return match.group("value")
    return None


def _rate_limit(last_request_at: dict[str, float], host: str, min_gap: float) -> None:
    now = time.monotonic()
    last = last_request_at.get(host)
    if last is not None and (now - last) < min_gap:
        time.sleep(min_gap - (now - last))
    last_request_at[host] = time.monotonic()


def _fallback_filename(numeric_id: str, content_type_header: str | None) -> str:
    content_type = (content_type_header or "").split(";")[0].strip()
    ext = EXTENSION_BY_CONTENT_TYPE.get(content_type, "")
    return f"{numeric_id}{ext}"


def _is_block_page(response: httpx.Response) -> bool:
    content_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type in {"text/html", "application/xhtml+xml"}:
        return True
    head = response.content.lstrip()[:512].lower()
    return any(marker in head for marker in _HTML_MARKERS)


def _fetch_content(client: httpx.Client, url: str, numeric_id: str) -> httpx.Response:
    for attempt in range(1, _BLOCK_PAGE_MAX_ATTEMPTS + 1):
        response = client.get(url)
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code} on content endpoint")
        if not _is_block_page(response):
            return response
        logger.warning("content endpoint returned a high-load HTML page for %s (attempt %s)", numeric_id, attempt)
        print(
            f"download: high-load HTML for {numeric_id}, waiting {_BLOCK_PAGE_RETRY_SECONDS:.0f}s then retrying",
            file=sys.stderr,
        )
        if attempt < _BLOCK_PAGE_MAX_ATTEMPTS:
            time.sleep(_BLOCK_PAGE_RETRY_SECONDS)
    raise RuntimeError(f"high-load HTML page from content endpoint after {_BLOCK_PAGE_MAX_ATTEMPTS} attempts")


def _download_one(
    client: httpx.Client,
    content_template: str,
    numeric_id: str,
    dest_directory: Path,
) -> tuple[Path, str]:
    response = _fetch_content(client, content_template.format(id=numeric_id), numeric_id)
    filename = parse_content_disposition_filename(response.headers.get("content-disposition"))
    if filename is None:
        filename = _fallback_filename(numeric_id, response.headers.get("content-type"))

    dest_directory.mkdir(parents=True, exist_ok=True)
    dest_path = dest_directory / filename
    dest_path.write_bytes(response.content)
    return dest_path, hashlib.sha256(response.content).hexdigest()


def download(
    conn: sqlite3.Connection,
    library_key: str,
    content_template: str,
    rate_limit_seconds: float,
    files_root: Path,
    oai_ids: list[str],
    files_layout: str = DEFAULT_FILES_LAYOUT,
) -> dict:
    processed = 0
    succeeded: list[str] = []
    failed: list[dict] = []
    last_request_at: dict[str, float] = {}
    host = httpx.URL(content_template.format(id="0")).host

    with httpx.Client(follow_redirects=True, timeout=60) as client:
        for oai_id in oai_ids:
            processed += 1
            try:
                row = conn.execute(
                    "SELECT numeric_id, title, date FROM editions WHERE oai_id = ?", (oai_id,)
                ).fetchone()
                if row is None:
                    raise RuntimeError(f"unknown edition: {oai_id}")
                press_title, year, month = classify(row["title"], row["date"])
                conn.execute(
                    "UPDATE editions SET press_title = ?, year = ?, month = ? WHERE oai_id = ?",
                    (press_title, year, month, oai_id),
                )
                _rate_limit(last_request_at, host, rate_limit_seconds)
                dest_path, sha256 = _download_one(
                    client,
                    content_template,
                    row["numeric_id"],
                    dest_dir(files_root, press_title, year, month, files_layout),
                )
                downloaded_at = datetime.now(timezone.utc).isoformat()
                conn.execute(
                    "INSERT OR REPLACE INTO files (edition_oai_id, path, sha256, downloaded_at) VALUES (?, ?, ?, ?)",
                    (oai_id, to_stored_path(files_root, dest_path), sha256, downloaded_at),
                )
                conn.commit()
                succeeded.append(oai_id)
            except Exception as exc:  # noqa: BLE001 - per-item isolation is the point
                failed.append({"oai_id": oai_id, "error": str(exc)})

    return {
        "library": library_key,
        "processed": processed,
        "succeeded": succeeded,
        "failed": failed,
    }
