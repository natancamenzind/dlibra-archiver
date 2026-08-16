import pytest

from dlibra_archiver.db import get_connection
from dlibra_archiver.download import download
from dlibra_archiver.extract import extract
from dlibra_archiver.harvest import harvest

MBC_OAI_ENDPOINT = "https://mbc.cyfrowemazowsze.pl/dlibra/oai-pmh-repository.xml"
MBC_CONTENT_TEMPLATE = "https://mbc.cyfrowemazowsze.pl/Content/{id}/download/"


@pytest.mark.integration
def test_mbc_harvest_download_extract_end_to_end(tmp_path):
    conn = get_connection(str(tmp_path / "archiver.db"))

    harvest_result = harvest(conn, "mbc", MBC_OAI_ENDPOINT, "MDL:CD:BiblWars")
    assert harvest_result["failed"] == []
    assert harvest_result["new"] == 8  # verified live: this set has exactly 8 records, no resumption token

    files_root = tmp_path / "files"
    pending = [
        row["oai_id"]
        for row in conn.execute(
            "SELECT oai_id FROM editions WHERE library = 'mbc' "
            "AND NOT EXISTS (SELECT 1 FROM files f WHERE f.edition_oai_id = editions.oai_id)"
        ).fetchall()
    ]
    download_result = download(conn, "mbc", MBC_CONTENT_TEMPLATE, 1.5, files_root, pending)
    assert download_result["failed"] == []
    assert download_result["processed"] == 8

    extract_result = extract(conn, "mbc", files_root, download_result["succeeded"])
    assert extract_result["failed"] == []
    assert set(extract_result["succeeded"]) | set(extract_result["ocr_fallback_used"]) == set(
        download_result["succeeded"]
    )


@pytest.mark.integration
def test_mbc_download_known_pdf_edition(tmp_path):
    conn = get_connection(str(tmp_path / "archiver.db"))
    conn.execute(
        "INSERT INTO editions (oai_id, library, numeric_id, harvested_at) VALUES (?, ?, ?, ?)",
        ("oai:mbc.cyfrowemazowsze.pl:53861", "mbc", "53861", "2020-01-01T00:00:00Z"),
    )
    conn.commit()
    files_root = tmp_path / "files"

    result = download(
        conn, "mbc", MBC_CONTENT_TEMPLATE, 1.5, files_root, ["oai:mbc.cyfrowemazowsze.pl:53861"]
    )

    assert result["succeeded"] == ["oai:mbc.cyfrowemazowsze.pl:53861"]
    pdf_files = list(files_root.rglob("*.pdf"))
    assert len(pdf_files) == 1
    # verified live: MBC uses a plain quoted Content-Disposition, unlike DBC's filename*= form
    assert pdf_files[0].name == "53861_Mysl_Polska_dwutygodnik_poswiecony_zyciu_i_kulturz.pdf"
