import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from dlibra_archiver.extract import (
    ExtractionError,
    extract,
    extract_edition,
    extract_text_layer,
    get_page_count,
)
from tests.helpers import seed_edition, seed_file

requires_poppler = pytest.mark.skipif(shutil.which("pdftotext") is None, reason="poppler-utils not installed")
requires_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")


def _make_text_pdf(path: Path, pages_text: list[str]) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    for text in pages_text:
        c.drawString(72, 700, text)
        c.showPage()
    c.save()


def _make_image_only_pdf(path: Path, text: str) -> None:
    image = Image.new("RGB", (1600, 400), "white")
    draw = ImageDraw.Draw(image)
    font = None
    for candidate in (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ):
        try:
            font = ImageFont.truetype(candidate, 72)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default(size=48)
    draw.text((40, 140), text, fill="black", font=font)
    img_path = path.with_suffix(".png")
    image.save(img_path)

    c = canvas.Canvas(str(path), pagesize=(1600, 400))
    c.drawImage(str(img_path), 0, 0, width=1600, height=400)
    c.showPage()
    c.save()


def test_require_binary_missing_raises(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(ExtractionError, match="required binary not found"):
        get_page_count(Path("x.pdf"))


def test_get_page_count_unsupported_extension_raises(tmp_path):
    bogus = tmp_path / "doc.txt"
    bogus.write_text("x")
    with pytest.raises(ExtractionError, match="unsupported"):
        get_page_count(bogus)


def test_extract_text_layer_unsupported_extension_raises(tmp_path):
    with pytest.raises(ExtractionError, match="unsupported"):
        extract_text_layer(tmp_path / "x.txt", 1)


@requires_poppler
def test_get_page_count_pdf(tmp_path):
    pdf_path = tmp_path / "doc.pdf"
    _make_text_pdf(pdf_path, ["page one", "page two", "page three"])
    assert get_page_count(pdf_path) == 3


@requires_poppler
def test_get_page_count_pdfinfo_missing_pages_raises(tmp_path, monkeypatch):
    pdf_path = tmp_path / "doc.pdf"
    _make_text_pdf(pdf_path, ["x"])

    class FakeCompleted:
        stdout = "Title: nope\n"

    monkeypatch.setattr("dlibra_archiver.extract._run", lambda *a, **k: FakeCompleted())
    with pytest.raises(ExtractionError, match="missing 'Pages:'"):
        get_page_count(pdf_path)


@requires_poppler
def test_extract_edition_uses_text_layer_when_present(db_conn, tmp_path):
    pdf_path = tmp_path / "1001.pdf"
    _make_text_pdf(pdf_path, ["hello from page one"])

    used_ocr = extract_edition(db_conn, "oai:dbc.wroc.pl:1001", pdf_path)

    assert used_ocr is False
    row = db_conn.execute(
        "SELECT content FROM page_text WHERE edition_oai_id = ? AND page_number = 1", ("oai:dbc.wroc.pl:1001",)
    ).fetchone()
    assert "hello from page one" in row["content"]


@requires_poppler
@requires_tesseract
def test_extract_edition_falls_back_to_ocr_when_text_layer_empty(db_conn, tmp_path):
    pdf_path = tmp_path / "1002.pdf"
    _make_image_only_pdf(pdf_path, "SCANNEDTEXT")

    used_ocr = extract_edition(db_conn, "oai:dbc.wroc.pl:1002", pdf_path)

    assert used_ocr is True
    row = db_conn.execute(
        "SELECT content FROM page_text WHERE edition_oai_id = ? AND page_number = 1", ("oai:dbc.wroc.pl:1002",)
    ).fetchone()
    recognized = row["content"].upper().replace(" ", "").replace("\n", "")
    assert sum(1 for ch in "SCANNEDTEXT" if ch in recognized) >= 8


@requires_poppler
def test_extract_batch_classifies_succeeded_vs_failed(db_conn, tmp_path):
    files_root = tmp_path / "files"
    pdf_dir = files_root / "dbc" / "1001"
    pdf_dir.mkdir(parents=True)
    pdf_path = pdf_dir / "1001.pdf"
    _make_text_pdf(pdf_path, ["hello"])

    seed_edition(db_conn, "oai:dbc.wroc.pl:1001", "1001")
    seed_file(db_conn, "oai:dbc.wroc.pl:1001", str(pdf_path.relative_to(files_root.parent)))

    result = extract(db_conn, "dbc", files_root, ["oai:dbc.wroc.pl:1001", "oai:dbc.wroc.pl:9999"])

    assert result["processed"] == 2
    assert result["succeeded"] == ["oai:dbc.wroc.pl:1001"]
    assert result["ocr_fallback_used"] == []
    assert result["failed"] == [
        {"oai_id": "oai:dbc.wroc.pl:9999", "error": "no downloaded file for edition: oai:dbc.wroc.pl:9999"}
    ]


def test_extract_batch_classifies_ocr_fallback(db_conn, tmp_path, monkeypatch):
    files_root = tmp_path / "files"
    pdf_dir = files_root / "dbc" / "7"
    pdf_dir.mkdir(parents=True)
    pdf_path = pdf_dir / "7.pdf"
    pdf_path.write_bytes(b"%PDF")
    seed_edition(db_conn, "oai:dbc.wroc.pl:7", "7")
    seed_file(db_conn, "oai:dbc.wroc.pl:7", str(pdf_path.relative_to(files_root.parent)))

    monkeypatch.setattr("dlibra_archiver.extract.extract_edition", lambda conn, oai_id, path: True)
    result = extract(db_conn, "dbc", files_root, ["oai:dbc.wroc.pl:7"])
    assert result["ocr_fallback_used"] == ["oai:dbc.wroc.pl:7"]
    assert result["succeeded"] == []


def test_djvu_helpers_dispatch_to_expected_binaries(tmp_path, monkeypatch):
    from dlibra_archiver.extract import _rasterize_page, ocr_page

    calls: list[list[str]] = []

    def fake_which(name: str):
        return f"/bin/{name}"

    def fake_run(args, *, text: bool = False):
        calls.append(args)

        class Result:
            stdout = "3" if args[0] == "djvused" else "ocr text"

        return Result()

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setattr("dlibra_archiver.extract._run", fake_run)

    path = tmp_path / "doc.djvu"
    path.write_bytes(b"AT&TFORM")
    assert get_page_count(path) == 3
    assert extract_text_layer(path, 2) == "ocr text"
    out = _rasterize_page(path, 1, tmp_path)
    assert out.name == "page-1.ppm"
    assert ocr_page(tmp_path / "page.png") == "ocr text"
    assert calls[0][0] == "djvused"
    assert calls[1][0] == "djvutxt"
    assert calls[2][0] == "ddjvu"
    assert calls[3][0] == "tesseract"


def test_rasterize_pdf_raises_when_pdftoppm_produces_nothing(tmp_path, monkeypatch):
    from dlibra_archiver.extract import _rasterize_page

    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr("dlibra_archiver.extract._run", lambda *a, **k: None)
    with pytest.raises(ExtractionError, match="pdftoppm did not produce"):
        _rasterize_page(tmp_path / "x.pdf", 1, tmp_path)


def test_rasterize_unsupported_extension_raises(tmp_path):
    from dlibra_archiver.extract import _rasterize_page

    with pytest.raises(ExtractionError, match="unsupported"):
        _rasterize_page(tmp_path / "x.txt", 1, tmp_path)


@pytest.mark.integration
def test_extract_real_dbc_djvu_and_pdf_editions(db_conn, tmp_path):
    from dlibra_archiver.download import download

    files_root = tmp_path / "files"
    for oai_id, numeric_id in [("oai:dbc.wroc.pl:1503", "1503"), ("oai:dbc.wroc.pl:1764", "1764")]:
        seed_edition(db_conn, oai_id, numeric_id)
    download(
        db_conn,
        "dbc",
        "https://www.dbc.wroc.pl/Content/{id}/download/",
        1.5,
        files_root,
        ["oai:dbc.wroc.pl:1503", "oai:dbc.wroc.pl:1764"],
    )

    result = extract(db_conn, "dbc", files_root, ["oai:dbc.wroc.pl:1503", "oai:dbc.wroc.pl:1764"])

    assert result["failed"] == []
    assert set(result["succeeded"]) | set(result["ocr_fallback_used"]) == {
        "oai:dbc.wroc.pl:1503",
        "oai:dbc.wroc.pl:1764",
    }
    page_count = db_conn.execute(
        "SELECT COUNT(*) AS n FROM page_text WHERE edition_oai_id = ?", ("oai:dbc.wroc.pl:1764",)
    ).fetchone()["n"]
    assert page_count > 0
