CREATE TABLE IF NOT EXISTS editions (
    oai_id          TEXT PRIMARY KEY,
    library         TEXT NOT NULL,
    numeric_id      TEXT NOT NULL,
    title           TEXT,
    creator         TEXT,
    date            TEXT,
    subject         TEXT,
    set_spec        TEXT,
    harvested_at    TEXT NOT NULL,
    press_title     TEXT,
    year            TEXT,
    month           TEXT
);

CREATE TABLE IF NOT EXISTS files (
    edition_oai_id  TEXT NOT NULL REFERENCES editions(oai_id),
    path            TEXT NOT NULL,
    sha256          TEXT NOT NULL,
    downloaded_at   TEXT NOT NULL,
    PRIMARY KEY (edition_oai_id, path)
);

CREATE VIRTUAL TABLE IF NOT EXISTS page_text USING fts5(
    content,
    edition_oai_id UNINDEXED,
    page_number UNINDEXED
);
