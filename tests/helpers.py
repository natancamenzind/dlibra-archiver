import httpx

_ORIG_CLIENT = httpx.Client

MINIMAL_LIBRARY_CONFIG = """\
libraries:
  dbc:
    oai_endpoint: "https://fake.example/oai"
    content_template: "https://fake.example/Content/{id}/download/"
    rate_limit_seconds: 0.0
"""


def seed_edition(
    conn,
    oai_id: str,
    numeric_id: str,
    library: str = "dbc",
    title: str | None = None,
    date: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO editions (oai_id, library, numeric_id, title, date, harvested_at) VALUES (?, ?, ?, ?, ?, ?)",
        (oai_id, library, numeric_id, title, date, "2020-01-01T00:00:00Z"),
    )
    conn.commit()


def seed_file(conn, oai_id: str, path: str, sha256: str = "abc") -> None:
    conn.execute(
        "INSERT INTO files (edition_oai_id, path, sha256, downloaded_at) VALUES (?, ?, ?, ?)",
        (oai_id, path, sha256, "2020-01-01T00:00:00Z"),
    )
    conn.commit()


def mock_httpx_client(monkeypatch, handler) -> None:
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: _ORIG_CLIENT(
            transport=httpx.MockTransport(handler),
            **{k: v for k, v in kw.items() if k != "transport"},
        ),
    )


def write_minimal_config(path) -> None:
    path.write_text(MINIMAL_LIBRARY_CONFIG, encoding="utf-8")
