import hashlib
import time

import httpx
import pytest

from dlibra_archiver.download import download, parse_content_disposition_filename
from tests.helpers import mock_httpx_client, seed_edition


def test_parse_filename_extended_rfc5987():
    header = "inline; filename*=UTF-8''1503_De_re_metallica_czyli_Biblia_gornictwa_z_XVI_wieku.djvu"
    assert (
        parse_content_disposition_filename(header)
        == "1503_De_re_metallica_czyli_Biblia_gornictwa_z_XVI_wieku.djvu"
    )


def test_parse_filename_plain_quoted():
    header = 'inline; filename="53861_Mysl_Polska.pdf"'
    assert parse_content_disposition_filename(header) == "53861_Mysl_Polska.pdf"


def test_parse_filename_unquoted():
    assert parse_content_disposition_filename("attachment; filename=plain.pdf") == "plain.pdf"


def test_parse_filename_missing_header_returns_none():
    assert parse_content_disposition_filename(None) is None


def test_parse_filename_unmatched_header_returns_none():
    assert parse_content_disposition_filename("inline; something=else") is None


def test_download_one_edition_writes_file_and_files_row(db_conn, tmp_path, monkeypatch):
    seed_edition(db_conn, "oai:dbc.wroc.pl:1503", "1503")
    file_bytes = b"fake djvu bytes"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/Content/1503/download/"
        return httpx.Response(
            200,
            content=file_bytes,
            headers={
                "content-type": "image/x.djvu",
                "content-disposition": "inline; filename*=UTF-8''1503_test.djvu",
            },
        )

    mock_httpx_client(monkeypatch, handler)
    files_root = tmp_path / "files"
    result = download(
        db_conn, "dbc", "https://www.dbc.wroc.pl/Content/{id}/download/", 0.0, files_root, ["oai:dbc.wroc.pl:1503"]
    )

    assert result["processed"] == 1
    assert result["succeeded"] == ["oai:dbc.wroc.pl:1503"]
    assert result["failed"] == []
    assert (files_root / "unknown" / "0000" / "00" / "1503_test.djvu").read_bytes() == file_bytes
    row = db_conn.execute("SELECT * FROM files WHERE edition_oai_id = ?", ("oai:dbc.wroc.pl:1503",)).fetchone()
    assert row["sha256"] == hashlib.sha256(file_bytes).hexdigest()
    assert row["path"] == "files/unknown/0000/00/1503_test.djvu"
    edition = db_conn.execute(
        "SELECT press_title, year, month FROM editions WHERE oai_id = ?", ("oai:dbc.wroc.pl:1503",)
    ).fetchone()
    assert dict(edition) == {"press_title": "unknown", "year": "0000", "month": "00"}


def test_download_falls_back_to_content_type_extension(db_conn, tmp_path, monkeypatch):
    seed_edition(db_conn, "oai:dbc.wroc.pl:1764", "1764")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"%PDF-fake", headers={"content-type": "application/pdf"})

    mock_httpx_client(monkeypatch, handler)
    files_root = tmp_path / "files"
    result = download(
        db_conn, "dbc", "https://www.dbc.wroc.pl/Content/{id}/download/", 0.0, files_root, ["oai:dbc.wroc.pl:1764"]
    )

    assert result["succeeded"] == ["oai:dbc.wroc.pl:1764"]
    assert (files_root / "unknown" / "0000" / "00" / "1764.pdf").exists()


def test_download_falls_back_to_bare_numeric_id_without_content_type(db_conn, tmp_path, monkeypatch):
    seed_edition(db_conn, "oai:dbc.wroc.pl:9", "9")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"raw")

    mock_httpx_client(monkeypatch, handler)
    files_root = tmp_path / "files"
    download(db_conn, "dbc", "https://www.dbc.wroc.pl/Content/{id}/download/", 0.0, files_root, ["oai:dbc.wroc.pl:9"])
    assert (files_root / "unknown" / "0000" / "00" / "9").exists()


def test_download_records_http_error_as_failed_not_fatal(db_conn, tmp_path, monkeypatch):
    seed_edition(db_conn, "oai:dbc.wroc.pl:1050", "1050")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b"not found")

    mock_httpx_client(monkeypatch, handler)
    result = download(
        db_conn,
        "dbc",
        "https://www.dbc.wroc.pl/Content/{id}/download/",
        0.0,
        tmp_path / "files",
        ["oai:dbc.wroc.pl:1050"],
    )

    assert result["processed"] == 1
    assert result["succeeded"] == []
    assert result["failed"] == [{"oai_id": "oai:dbc.wroc.pl:1050", "error": "HTTP 404 on content endpoint"}]


def test_download_unknown_edition_is_failed_not_fatal(db_conn, tmp_path, monkeypatch):
    mock_httpx_client(monkeypatch, lambda request: httpx.Response(200, content=b"x"))
    result = download(
        db_conn, "dbc", "https://www.dbc.wroc.pl/Content/{id}/download/", 0.0, tmp_path / "files", ["oai:missing"]
    )
    assert result["failed"] == [{"oai_id": "oai:missing", "error": "unknown edition: oai:missing"}]


HIGH_LOAD_HTML = b"""<!DOCTYPE html>
<html>
<head><title>High Load - Verifying Browser</title></head>
<body><h2>Site is under high load</h2></body>
</html>
"""


def test_download_retries_high_load_html_then_saves_real_file(db_conn, tmp_path, monkeypatch):
    seed_edition(db_conn, "oai:dbc.wroc.pl:122735", "122735")
    attempts = {"n": 0}
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(200, content=HIGH_LOAD_HTML, headers={"content-type": "text/html"})
        return httpx.Response(
            200,
            content=b"%PDF-real",
            headers={"content-type": "application/pdf", "content-disposition": 'inline; filename="122735.pdf"'},
        )

    mock_httpx_client(monkeypatch, handler)
    files_root = tmp_path / "files"
    result = download(
        db_conn, "dbc", "https://www.dbc.wroc.pl/Content/{id}/download/", 0.0, files_root, ["oai:dbc.wroc.pl:122735"]
    )

    assert result["succeeded"] == ["oai:dbc.wroc.pl:122735"]
    assert result["failed"] == []
    assert attempts["n"] == 2
    assert sleeps and sleeps[0] > 0
    dest = files_root / "unknown" / "0000" / "00" / "122735.pdf"
    assert dest.read_bytes() == b"%PDF-real"
    assert not (files_root / "unknown" / "0000" / "00" / "122735").exists()


def test_download_does_not_save_high_load_html_after_retries(db_conn, tmp_path, monkeypatch):
    seed_edition(db_conn, "oai:dbc.wroc.pl:122734", "122734")
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=HIGH_LOAD_HTML, headers={"content-type": "text/html"})

    mock_httpx_client(monkeypatch, handler)
    files_root = tmp_path / "files"
    result = download(
        db_conn, "dbc", "https://www.dbc.wroc.pl/Content/{id}/download/", 0.0, files_root, ["oai:dbc.wroc.pl:122734"]
    )

    assert result["succeeded"] == []
    assert len(result["failed"]) == 1
    assert result["failed"][0]["oai_id"] == "oai:dbc.wroc.pl:122734"
    assert "high-load" in result["failed"][0]["error"].lower()
    written = list(files_root.rglob("*")) if files_root.exists() else []
    assert not any(path.is_file() for path in written)
    assert db_conn.execute("SELECT 1 FROM files WHERE edition_oai_id = ?", ("oai:dbc.wroc.pl:122734",)).fetchone() is None


def test_download_rate_limit_sleeps_between_requests(db_conn, tmp_path, monkeypatch):
    seed_edition(db_conn, "oai:dbc.wroc.pl:1", "1")
    seed_edition(db_conn, "oai:dbc.wroc.pl:2", "2")
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    mock_httpx_client(monkeypatch, lambda request: httpx.Response(200, content=b"x", headers={"content-type": "application/pdf"}))

    download(
        db_conn,
        "dbc",
        "https://www.dbc.wroc.pl/Content/{id}/download/",
        0.25,
        tmp_path / "files",
        ["oai:dbc.wroc.pl:1", "oai:dbc.wroc.pl:2"],
    )
    assert sleeps and sleeps[0] > 0


def test_download_uses_press_title_year_month_and_saves_them(db_conn, tmp_path, monkeypatch):
    seed_edition(
        db_conn,
        "oai:dbc.wroc.pl:122745",
        "122745",
        title="Gazeta Warszawska. R.1790 Nr 11; Gazeta Warszawska. R.1790 Nr 11",
        date="1790",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"%PDF-gw",
            headers={"content-type": "application/pdf", "content-disposition": 'inline; filename="122745.pdf"'},
        )

    mock_httpx_client(monkeypatch, handler)
    files_root = tmp_path / "files"
    result = download(
        db_conn, "dbc", "https://www.dbc.wroc.pl/Content/{id}/download/", 0.0, files_root, ["oai:dbc.wroc.pl:122745"]
    )

    assert result["succeeded"] == ["oai:dbc.wroc.pl:122745"]
    dest = files_root / "Gazeta Warszawska" / "1790" / "00" / "122745.pdf"
    assert dest.read_bytes() == b"%PDF-gw"
    row = db_conn.execute("SELECT path FROM files WHERE edition_oai_id = ?", ("oai:dbc.wroc.pl:122745",)).fetchone()
    assert row["path"] == "files/Gazeta Warszawska/1790/00/122745.pdf"
    edition = db_conn.execute(
        "SELECT press_title, year, month FROM editions WHERE oai_id = ?", ("oai:dbc.wroc.pl:122745",)
    ).fetchone()
    assert dict(edition) == {"press_title": "Gazeta Warszawska", "year": "1790", "month": "00"}


def test_download_respects_custom_files_layout(db_conn, tmp_path, monkeypatch):
    seed_edition(db_conn, "oai:dbc.wroc.pl:11", "11", title="Gazeta Warszawska", date="1790-11-02")
    mock_httpx_client(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            content=b"%PDF",
            headers={"content-type": "application/pdf", "content-disposition": 'inline; filename="11.pdf"'},
        ),
    )
    files_root = tmp_path / "files"
    download(
        db_conn,
        "dbc",
        "https://www.dbc.wroc.pl/Content/{id}/download/",
        0.0,
        files_root,
        ["oai:dbc.wroc.pl:11"],
        files_layout="{year}/{press_title}",
    )
    assert (files_root / "1790" / "Gazeta Warszawska" / "11.pdf").exists()


@pytest.mark.integration
def test_download_real_dbc_djvu_and_pdf_editions(db_conn, tmp_path):
    seed_edition(db_conn, "oai:dbc.wroc.pl:1503", "1503")
    seed_edition(db_conn, "oai:dbc.wroc.pl:1764", "1764")
    files_root = tmp_path / "files"

    result = download(
        db_conn,
        "dbc",
        "https://www.dbc.wroc.pl/Content/{id}/download/",
        1.5,
        files_root,
        ["oai:dbc.wroc.pl:1503", "oai:dbc.wroc.pl:1764"],
    )

    assert result["failed"] == []
    assert set(result["succeeded"]) == {"oai:dbc.wroc.pl:1503", "oai:dbc.wroc.pl:1764"}
    assert len(list(files_root.rglob("*.djvu"))) == 1
    assert len(list(files_root.rglob("*.pdf"))) == 1
    pending = db_conn.execute(
        """
        SELECT oai_id FROM editions e
        WHERE e.library = 'dbc' AND NOT EXISTS (SELECT 1 FROM files f WHERE f.edition_oai_id = e.oai_id)
        """
    ).fetchall()
    assert pending == []
