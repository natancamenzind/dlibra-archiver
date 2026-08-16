import json

import httpx
import pytest
from click.testing import CliRunner
from oaipmh_scythe import Scythe
from oaipmh_scythe.exceptions import BadArgument

from dlibra_archiver.cli import cli
from dlibra_archiver.db import get_connection
from tests.helpers import mock_httpx_client, seed_edition, seed_file, write_minimal_config


def _prepare(tmp_path, *cmd):
    db_path = tmp_path / "archiver.db"
    config_path = tmp_path / "config.yaml"
    write_minimal_config(config_path)
    return ["--db", str(db_path), "--config", str(config_path), *cmd], db_path


def test_bare_invocation_creates_db_with_schema(tmp_path):
    db_path = tmp_path / "archiver.db"
    result = CliRunner().invoke(cli, ["--db", str(db_path)])
    assert result.exit_code == 0
    assert db_path.exists()

    import sqlite3

    conn = sqlite3.connect(str(db_path))
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"editions", "files", "page_text"}.issubset(tables)


def test_bare_invocation_prints_help_not_json(tmp_path):
    result = CliRunner().invoke(cli, ["--db", str(tmp_path / "archiver.db")])
    assert "Usage:" in result.output


def test_unknown_library_is_fatal(tmp_path):
    args, _ = _prepare(tmp_path, "harvest", "--library", "nope", "--set", "x")
    result = CliRunner().invoke(cli, args)
    assert result.exit_code != 0
    assert result.stdout.strip() == ""


def test_harvest_stdout_is_pure_json_even_with_stderr_noise(tmp_path, monkeypatch):
    broken = """<?xml version="1.0" encoding="UTF-8"?>
<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
  <ListRecords>
    <record>
      <header></header>
    </record>
  </ListRecords>
</OAI-PMH>
"""

    def fake_request(self, query):
        return httpx.Response(
            200, content=broken.encode("utf-8"), request=httpx.Request("GET", "https://fake.example/oai")
        )

    monkeypatch.setattr(Scythe, "_request", fake_request)
    args, _ = _prepare(tmp_path, "harvest", "--library", "dbc", "--set", "x")
    result = CliRunner().invoke(cli, args)
    assert result.exit_code == 0
    assert json.loads(result.stdout)["library"] == "dbc"


def test_harvest_oaipmh_error_is_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr(Scythe, "_request", lambda self, query: (_ for _ in ()).throw(BadArgument("illegal set")))
    args, _ = _prepare(tmp_path, "harvest", "--library", "dbc", "--set", "!!!")
    result = CliRunner().invoke(cli, args)
    assert result.exit_code != 0
    assert result.stdout.strip() == ""
    assert "harvest failed" in result.stderr


@pytest.mark.parametrize(
    "cmd,extra",
    [
        ("download", []),
        ("download", ["--edition", "oai:x", "--pending"]),
        ("extract", []),
        ("extract", ["--edition", "oai:x", "--pending"]),
    ],
)
def test_edition_xor_pending_is_fatal(tmp_path, cmd, extra):
    args, _ = _prepare(tmp_path, cmd, "--library", "dbc", *extra)
    result = CliRunner().invoke(cli, args)
    assert result.exit_code != 0
    assert "Exactly one of --edition or --pending" in result.stderr


def test_download_unknown_edition_is_fatal(tmp_path):
    args, _ = _prepare(tmp_path, "download", "--library", "dbc", "--edition", "oai:missing")
    result = CliRunner().invoke(cli, args)
    assert result.exit_code != 0
    assert "unknown edition" in result.stderr


def test_download_edition_succeeds_and_emits_json(tmp_path, monkeypatch):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        args, db_path = _prepare(tmp_path, "download", "--library", "dbc", "--edition", "oai:dbc.wroc.pl:1503")
        # _prepare wrote config under tmp_path; use absolute paths already in args
        conn = get_connection(str(db_path))
        seed_edition(conn, "oai:dbc.wroc.pl:1503", "1503")
        conn.close()

        mock_httpx_client(
            monkeypatch,
            lambda request: httpx.Response(
                200,
                content=b"djvu",
                headers={"content-type": "image/x.djvu", "content-disposition": 'inline; filename="1503.djvu"'},
            ),
        )
        result = runner.invoke(cli, args, catch_exceptions=False)
        assert result.exit_code == 0
        parsed = json.loads(result.stdout)
        assert parsed["succeeded"] == ["oai:dbc.wroc.pl:1503"]
        conn = get_connection(str(db_path))
        assert conn.execute("SELECT COUNT(*) AS n FROM files").fetchone()["n"] == 1
        conn.close()


def test_download_pending_skips_already_downloaded(tmp_path, monkeypatch):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        args, db_path = _prepare(tmp_path, "download", "--library", "dbc", "--pending")
        conn = get_connection(str(db_path))
        seed_edition(conn, "oai:dbc.wroc.pl:1001", "1001")
        seed_edition(conn, "oai:dbc.wroc.pl:1002", "1002")
        seed_file(conn, "oai:dbc.wroc.pl:1001", "files/dbc/1001/x.pdf")
        conn.close()

        seen_ids: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_ids.append(str(request.url))
            return httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})

        mock_httpx_client(monkeypatch, handler)
        result = runner.invoke(cli, args, catch_exceptions=False)
        assert result.exit_code == 0
        parsed = json.loads(result.stdout)
        assert parsed["succeeded"] == ["oai:dbc.wroc.pl:1002"]
        assert all("/1001/" not in url for url in seen_ids)


def test_extract_missing_file_is_fatal(tmp_path):
    args, db_path = _prepare(tmp_path, "extract", "--library", "dbc", "--edition", "oai:dbc.wroc.pl:1")
    conn = get_connection(str(db_path))
    seed_edition(conn, "oai:dbc.wroc.pl:1", "1")
    conn.close()
    result = CliRunner().invoke(cli, args)
    assert result.exit_code != 0
    assert "no downloaded file" in result.stderr


def test_extract_pending_empty_emits_json(tmp_path):
    args, _ = _prepare(tmp_path, "extract", "--library", "dbc", "--pending")
    result = CliRunner().invoke(cli, args, catch_exceptions=False)
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "library": "dbc",
        "processed": 0,
        "succeeded": [],
        "ocr_fallback_used": [],
        "failed": [],
    }


def test_extract_edition_succeeds_and_emits_json(tmp_path, monkeypatch):
    args, db_path = _prepare(tmp_path, "extract", "--library", "dbc", "--edition", "oai:dbc.wroc.pl:1")
    conn = get_connection(str(db_path))
    seed_edition(conn, "oai:dbc.wroc.pl:1", "1")
    seed_file(conn, "oai:dbc.wroc.pl:1", "files/dbc/1/1.pdf")
    conn.close()

    monkeypatch.setattr(
        "dlibra_archiver.extract.extract",
        lambda conn, library_key, files_root, oai_ids: {
            "library": library_key,
            "processed": 1,
            "succeeded": oai_ids,
            "ocr_fallback_used": [],
            "failed": [],
        },
    )
    result = CliRunner().invoke(cli, args, catch_exceptions=False)
    assert result.exit_code == 0
    assert json.loads(result.stdout)["succeeded"] == ["oai:dbc.wroc.pl:1"]


def test_all_commands_exit_nonzero_only_on_fatal(tmp_path):
    args, _ = _prepare(tmp_path, "download", "--library", "nope", "--pending")
    (tmp_path / "config.yaml").write_text("libraries: {}\n", encoding="utf-8")
    result = CliRunner().invoke(cli, args)
    assert result.exit_code != 0
    assert result.stdout.strip() == ""
