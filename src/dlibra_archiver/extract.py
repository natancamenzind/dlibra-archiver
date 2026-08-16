from __future__ import annotations

import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from dlibra_archiver.paths import from_stored_path


class ExtractionError(Exception):
    pass


_SUPPORTED_SUFFIXES = {".djvu", ".pdf"}


def _require_binary(name: str) -> None:
    if shutil.which(name) is None:
        raise ExtractionError(f"required binary not found on PATH: {name}")


def _suffix(path: Path) -> str:
    suffix = path.suffix
    if suffix not in _SUPPORTED_SUFFIXES:
        raise ExtractionError(f"unsupported file type: {path.suffix}")
    return suffix


def _run(args: list[str], *, text: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=text, check=True)


def get_page_count(path: Path) -> int:
    if _suffix(path) == ".djvu":
        _require_binary("djvused")
        out = _run(["djvused", "-e", "n", str(path)], text=True)
        return int(out.stdout.strip())
    _require_binary("pdfinfo")
    out = _run(["pdfinfo", str(path)], text=True)
    for line in out.stdout.splitlines():
        if line.startswith("Pages:"):
            return int(line.split(":", 1)[1].strip())
    raise ExtractionError(f"pdfinfo output missing 'Pages:' for {path}")


def extract_text_layer(path: Path, page_number: int) -> str:
    if _suffix(path) == ".djvu":
        _require_binary("djvutxt")
        out = _run(["djvutxt", f"--page={page_number}", str(path)], text=True)
        return out.stdout
    _require_binary("pdftotext")
    out = _run(
        ["pdftotext", "-layout", "-f", str(page_number), "-l", str(page_number), str(path), "-"],
        text=True,
    )
    return out.stdout


def _rasterize_page(path: Path, page_number: int, out_dir: Path) -> Path:
    if _suffix(path) == ".djvu":
        _require_binary("ddjvu")
        out_path = out_dir / f"page-{page_number}.ppm"
        _run(["ddjvu", "-format=ppm", f"-page={page_number}", str(path), str(out_path)])
        return out_path
    _require_binary("pdftoppm")
    prefix = out_dir / "page"
    _run(
        [
            "pdftoppm",
            "-png",
            "-r",
            "300",
            "-f",
            str(page_number),
            "-l",
            str(page_number),
            str(path),
            str(prefix),
        ]
    )
    matches = sorted(out_dir.glob(f"page-*{page_number}.png"))
    if not matches:
        raise ExtractionError(f"pdftoppm did not produce output for page {page_number} of {path}")
    return matches[0]


def ocr_page(image_path: Path) -> str:
    _require_binary("tesseract")
    out = _run(["tesseract", str(image_path), "stdout", "-l", "pol"], text=True)
    return out.stdout


def extract_edition(conn: sqlite3.Connection, oai_id: str, path: Path) -> bool:
    page_count = get_page_count(path)
    used_ocr = False
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for page_number in range(1, page_count + 1):
            text = extract_text_layer(path, page_number)
            if not text.strip():
                image_path = _rasterize_page(path, page_number, tmp_dir)
                text = ocr_page(image_path)
                used_ocr = True
            conn.execute(
                "INSERT INTO page_text (content, edition_oai_id, page_number) VALUES (?, ?, ?)",
                (text, oai_id, page_number),
            )
    conn.commit()
    return used_ocr


def extract(conn: sqlite3.Connection, library_key: str, files_root: Path, oai_ids: list[str]) -> dict:
    processed = 0
    succeeded: list[str] = []
    ocr_fallback_used: list[str] = []
    failed: list[dict] = []

    for oai_id in oai_ids:
        processed += 1
        try:
            row = conn.execute(
                "SELECT path FROM files WHERE edition_oai_id = ? ORDER BY path LIMIT 1", (oai_id,)
            ).fetchone()
            if row is None:
                raise ExtractionError(f"no downloaded file for edition: {oai_id}")
            path = from_stored_path(files_root, row["path"])
            if extract_edition(conn, oai_id, path):
                ocr_fallback_used.append(oai_id)
            else:
                succeeded.append(oai_id)
        except Exception as exc:  # noqa: BLE001 - per-item isolation is the point
            failed.append({"oai_id": oai_id, "error": str(exc)})

    return {
        "library": library_key,
        "processed": processed,
        "succeeded": succeeded,
        "ocr_fallback_used": ocr_fallback_used,
        "failed": failed,
    }
