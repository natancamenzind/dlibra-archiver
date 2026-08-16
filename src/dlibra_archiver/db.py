from __future__ import annotations

import sqlite3
from importlib import resources

_LAYOUT_COLUMNS = ("press_title", "year", "month")


def _ensure_editions_layout_columns(conn: sqlite3.Connection) -> None:
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(editions)")}
    for column in _LAYOUT_COLUMNS:
        if column not in existing:
            conn.execute(f"ALTER TABLE editions ADD COLUMN {column} TEXT")


def get_connection(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    schema_sql = resources.files("dlibra_archiver").joinpath("schema.sql").read_text(encoding="utf-8")
    conn.executescript(schema_sql)
    _ensure_editions_layout_columns(conn)
    conn.commit()
    return conn
