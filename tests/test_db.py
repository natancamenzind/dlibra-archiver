import sqlite3

from dlibra_archiver.db import get_connection


def test_get_connection_creates_schema(tmp_path):
    db_path = str(tmp_path / "archiver.db")
    conn = get_connection(db_path)
    tables = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table')").fetchall()
    }
    assert {"editions", "files", "page_text"}.issubset(tables)
    conn.close()


def test_get_connection_is_idempotent(tmp_path):
    db_path = str(tmp_path / "archiver.db")
    get_connection(db_path).close()
    conn = get_connection(db_path)  # must not raise on second call
    assert conn.execute("SELECT COUNT(*) AS n FROM editions").fetchone()["n"] == 0
    conn.close()


def test_editions_schema_columns(tmp_path):
    conn = get_connection(str(tmp_path / "archiver.db"))
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(editions)").fetchall()}
    assert columns == {
        "oai_id", "library", "numeric_id", "title", "creator",
        "date", "subject", "set_spec", "harvested_at",
        "press_title", "year", "month",
    }
    conn.close()


def test_get_connection_adds_layout_columns_to_existing_editions_table(tmp_path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE editions (
            oai_id TEXT PRIMARY KEY,
            library TEXT NOT NULL,
            numeric_id TEXT NOT NULL,
            title TEXT,
            creator TEXT,
            date TEXT,
            subject TEXT,
            set_spec TEXT,
            harvested_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()

    conn = get_connection(str(db_path))
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(editions)").fetchall()}
    assert {"press_title", "year", "month"} <= columns
    conn.close()


def test_files_table_enforces_composite_primary_key(tmp_path):
    conn = get_connection(str(tmp_path / "archiver.db"))
    conn.execute(
        "INSERT INTO editions (oai_id, library, numeric_id, harvested_at) VALUES (?, ?, ?, ?)",
        ("oai:dbc.wroc.pl:1", "dbc", "1", "2020-01-01T00:00:00Z"),
    )
    conn.execute(
        "INSERT INTO files (edition_oai_id, path, sha256, downloaded_at) VALUES (?, ?, ?, ?)",
        ("oai:dbc.wroc.pl:1", "files/dbc/1/x.pdf", "abc", "2020-01-01T00:00:00Z"),
    )
    conn.commit()
    try:
        conn.execute(
            "INSERT INTO files (edition_oai_id, path, sha256, downloaded_at) VALUES (?, ?, ?, ?)",
            ("oai:dbc.wroc.pl:1", "files/dbc/1/x.pdf", "def", "2020-01-02T00:00:00Z"),
        )
        raised = False
    except sqlite3.IntegrityError:
        raised = True
    assert raised
    conn.close()


def test_page_text_is_fts5(tmp_path):
    conn = get_connection(str(tmp_path / "archiver.db"))
    conn.execute(
        "INSERT INTO page_text (content, edition_oai_id, page_number) VALUES (?, ?, ?)",
        ("hello world", "oai:dbc.wroc.pl:1", 1),
    )
    conn.commit()
    row = conn.execute("SELECT content FROM page_text WHERE page_text MATCH 'hello'").fetchone()
    assert row["content"] == "hello world"
    conn.close()
