import httpx
import pytest
from oaipmh_scythe import Scythe
from oaipmh_scythe.exceptions import BadArgument, NoRecordsMatch

from dlibra_archiver.harvest import _BurstScythe, harvest

LIST_RECORDS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
  <ListRecords>
    <record>
      <header>
        <identifier>oai:dbc.wroc.pl:1001</identifier>
        <datestamp>2020-01-01T00:00:00Z</datestamp>
        <setSpec>DBC:dbc:test</setSpec>
      </header>
      <metadata>
        <oai_dc:dc xmlns:dc="http://purl.org/dc/elements/1.1/"
                    xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/">
          <dc:title>Title One</dc:title>
          <dc:creator>Author A</dc:creator>
          <dc:creator>Author B</dc:creator>
          <dc:date>1920</dc:date>
          <dc:subject>Mining</dc:subject>
        </oai_dc:dc>
      </metadata>
    </record>
    <record>
      <header status="deleted">
        <identifier>oai:dbc.wroc.pl:1002</identifier>
        <datestamp>2020-01-01T00:00:00Z</datestamp>
        <setSpec>DBC:dbc:test</setSpec>
      </header>
    </record>
  </ListRecords>
</OAI-PMH>
"""

LIST_RECORDS_XML_UPDATED = """<?xml version="1.0" encoding="UTF-8"?>
<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
  <ListRecords>
    <record>
      <header>
        <identifier>oai:dbc.wroc.pl:1001</identifier>
        <datestamp>2021-06-01T00:00:00Z</datestamp>
        <setSpec>DBC:dbc:test</setSpec>
      </header>
      <metadata>
        <oai_dc:dc xmlns:dc="http://purl.org/dc/elements/1.1/"
                    xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/">
          <dc:title>Title One Revised</dc:title>
        </oai_dc:dc>
      </metadata>
    </record>
  </ListRecords>
</OAI-PMH>
"""

EMPTY_LIST_RECORDS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
  <error code="noRecordsMatch">empty</error>
</OAI-PMH>
"""


def _mock_scythe(monkeypatch, xml_body: str):
    def fake_request(self, query):
        request = httpx.Request("GET", "https://fake.example/oai")
        return httpx.Response(200, content=xml_body.encode("utf-8"), request=request)

    monkeypatch.setattr(Scythe, "_request", fake_request)


def test_harvest_inserts_new_and_skips_deleted(db_conn, monkeypatch):
    _mock_scythe(monkeypatch, LIST_RECORDS_XML)

    result = harvest(db_conn, "dbc", "https://fake.example/oai", "DBC:dbc:test")

    assert result == {
        "library": "dbc",
        "set_spec": "DBC:dbc:test",
        "new": 1,
        "updated": 0,
        "unchanged": 0,
        "failed": [],
    }
    row = db_conn.execute("SELECT * FROM editions WHERE oai_id = ?", ("oai:dbc.wroc.pl:1001",)).fetchone()
    assert row["title"] == "Title One"
    assert row["press_title"] == "Title One"
    assert row["year"] == "1920"
    assert row["month"] == "00"
    assert row["creator"] == "Author A; Author B"
    assert row["date"] == "1920"
    assert row["subject"] == "Mining"
    assert row["numeric_id"] == "1001"
    assert row["set_spec"] == "DBC:dbc:test"
    assert row["harvested_at"] == "2020-01-01T00:00:00Z"
    assert db_conn.execute("SELECT COUNT(*) AS n FROM editions").fetchone()["n"] == 1


def test_harvest_is_idempotent_on_unchanged_datestamp(db_conn, monkeypatch):
    _mock_scythe(monkeypatch, LIST_RECORDS_XML)
    harvest(db_conn, "dbc", "https://fake.example/oai", "DBC:dbc:test")

    result = harvest(db_conn, "dbc", "https://fake.example/oai", "DBC:dbc:test")
    assert result["new"] == 0
    assert result["updated"] == 0
    assert result["unchanged"] == 1


def test_harvest_backfills_layout_fields_on_unchanged_record(db_conn, monkeypatch):
    db_conn.execute(
        """
        INSERT INTO editions (oai_id, library, numeric_id, title, date, harvested_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        ("oai:dbc.wroc.pl:1001", "dbc", "1001", "Title One", "1920", "2020-01-01T00:00:00Z"),
    )
    db_conn.commit()
    _mock_scythe(monkeypatch, LIST_RECORDS_XML)
    result = harvest(db_conn, "dbc", "https://fake.example/oai", "DBC:dbc:test")
    assert result["unchanged"] == 1
    row = db_conn.execute(
        "SELECT press_title, year, month FROM editions WHERE oai_id = ?", ("oai:dbc.wroc.pl:1001",)
    ).fetchone()
    assert dict(row) == {"press_title": "Title One", "year": "1920", "month": "00"}


def test_harvest_updates_when_datestamp_is_newer(db_conn, monkeypatch):
    _mock_scythe(monkeypatch, LIST_RECORDS_XML)
    harvest(db_conn, "dbc", "https://fake.example/oai", "DBC:dbc:test")

    _mock_scythe(monkeypatch, LIST_RECORDS_XML_UPDATED)
    result = harvest(db_conn, "dbc", "https://fake.example/oai", "DBC:dbc:test")

    assert result["updated"] == 1
    row = db_conn.execute(
        "SELECT title, press_title, year, month, harvested_at FROM editions WHERE oai_id = ?",
        ("oai:dbc.wroc.pl:1001",),
    ).fetchone()
    assert row["title"] == "Title One Revised"
    assert row["press_title"] == "Title One Revised"
    assert row["year"] == "0000"
    assert row["month"] == "00"
    assert row["harvested_at"] == "2021-06-01T00:00:00Z"


def test_harvest_empty_set_returns_zeros(db_conn, monkeypatch):
    class FakeScythe:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def list_records(self, **kwargs):
            raise NoRecordsMatch("empty")

    monkeypatch.setattr("dlibra_archiver.harvest._BurstScythe", FakeScythe)
    result = harvest(db_conn, "dbc", "https://fake.example/oai", "DBC:dbc:empty")
    assert result == {
        "library": "dbc",
        "set_spec": "DBC:dbc:empty",
        "new": 0,
        "updated": 0,
        "unchanged": 0,
        "failed": [],
    }


def test_harvest_bad_argument_is_fatal(db_conn, monkeypatch):
    def fake_request(self, query):
        raise BadArgument("illegal set syntax")

    monkeypatch.setattr(Scythe, "_request", fake_request)
    with pytest.raises(BadArgument):
        harvest(db_conn, "dbc", "https://fake.example/oai", "!!!not-a-set!!!")


def test_harvest_records_per_record_processing_failure(db_conn, monkeypatch):
    class BoomHeader:
        identifier = "oai:dbc.wroc.pl:boom"
        setSpecs = []

        @property
        def datestamp(self):
            raise RuntimeError("broken metadata")

    class BoomRecord:
        header = BoomHeader()
        metadata = {}

    class BoomIter:
        def __init__(self):
            self._done = False

        def __iter__(self):
            return self

        def __next__(self):
            if self._done:
                raise StopIteration
            self._done = True
            return BoomRecord()

    class FakeScythe:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def list_records(self, **kwargs):
            return BoomIter()

    monkeypatch.setattr("dlibra_archiver.harvest._BurstScythe", FakeScythe)
    result = harvest(db_conn, "dbc", "https://fake.example/oai", "DBC:dbc:test")
    assert result["failed"] == [{"oai_id": "oai:dbc.wroc.pl:boom", "error": "broken metadata"}]


def test_burst_scythe_retries_html_interstitial(monkeypatch):
    calls = {"n": 0}
    sleeps: list[float] = []
    monkeypatch.setattr("dlibra_archiver.harvest.time.sleep", sleeps.append)

    html = httpx.Response(
        200,
        content=b"<html>busy</html>",
        headers={"content-type": "text/html"},
        request=httpx.Request("GET", "https://fake.example/oai"),
    )
    xml = httpx.Response(
        200,
        content=EMPTY_LIST_RECORDS_XML.encode("utf-8"),
        headers={"content-type": "text/xml"},
        request=httpx.Request("GET", "https://fake.example/oai"),
    )

    def fake_request(self, query):
        calls["n"] += 1
        return html if calls["n"] == 1 else xml

    monkeypatch.setattr(Scythe, "_request", fake_request)
    with _BurstScythe("https://fake.example/oai") as scythe:
        response = scythe._request({"verb": "ListRecords"})
    assert "xml" in response.headers["content-type"]
    assert sleeps == [20.0]


def test_burst_scythe_pauses_after_burst_pages(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr("dlibra_archiver.harvest.time.sleep", sleeps.append)
    monkeypatch.setattr(
        "dlibra_archiver.harvest._OAI_BURST_PAGES",
        2,
    )
    responses = [
        httpx.Response(
            200,
            content=b"<ok/>",
            headers={"content-type": "text/xml"},
            request=httpx.Request("GET", "https://fake.example/oai"),
        )
        for _ in range(3)
    ]

    def fake_request(self, query):
        return responses.pop(0)

    monkeypatch.setattr(Scythe, "_request", fake_request)
    with _BurstScythe("https://fake.example/oai") as scythe:
        scythe._request({"verb": "ListRecords"})
        scythe._request({"verb": "ListRecords"})
        scythe._request({"verb": "ListRecords"})
    assert sleeps == [2.0]


def test_harvest_prints_progress_every_20_records(db_conn, monkeypatch, capsys):
    records = []
    for i in range(20):
        records.append(
            f"""
    <record>
      <header>
        <identifier>oai:dbc.wroc.pl:{i}</identifier>
        <datestamp>2020-01-01T00:00:00Z</datestamp>
        <setSpec>DBC:dbc:test</setSpec>
      </header>
      <metadata>
        <oai_dc:dc xmlns:dc="http://purl.org/dc/elements/1.1/"
                    xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/">
          <dc:title>T{i}</dc:title>
        </oai_dc:dc>
      </metadata>
    </record>"""
        )
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
  <ListRecords>
{''.join(records)}
  </ListRecords>
</OAI-PMH>
"""
    _mock_scythe(monkeypatch, xml)
    result = harvest(db_conn, "dbc", "https://fake.example/oai", "DBC:dbc:test")
    assert result["new"] == 20
    assert "harvest: 20 records" in capsys.readouterr().err


@pytest.mark.integration
def test_harvest_real_dbc_endpoint_respects_set_filter(db_conn):
    result = harvest(
        db_conn,
        "dbc",
        "https://www.dbc.wroc.pl/dlibra/oai-pmh-repository.xml",
        "DBC:dbc:DolnoslaskaDigitalLibrary:wystawy",
    )
    assert result["failed"] == []
    assert result["new"] == 15
    row = db_conn.execute(
        "SELECT title, numeric_id FROM editions WHERE oai_id = ?", ("oai:dbc.wroc.pl:1503",)
    ).fetchone()
    assert row["numeric_id"] == "1503"
    assert row["title"] == 'De re metallica czyli "Biblia górnictwa"'

    result2 = harvest(
        db_conn,
        "dbc",
        "https://www.dbc.wroc.pl/dlibra/oai-pmh-repository.xml",
        "DBC:dbc:DolnoslaskaDigitalLibrary:wystawy",
    )
    assert result2 == {
        "library": "dbc",
        "set_spec": "DBC:dbc:DolnoslaskaDigitalLibrary:wystawy",
        "new": 0,
        "updated": 0,
        "unchanged": 15,
        "failed": [],
    }
