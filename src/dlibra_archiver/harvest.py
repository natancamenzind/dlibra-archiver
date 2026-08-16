from __future__ import annotations

import logging
import sqlite3
import sys
import time
from typing import Literal

from oaipmh_scythe import Scythe
from oaipmh_scythe.exceptions import NoRecordsMatch, OAIPMHException

from dlibra_archiver.paths import classify

logger = logging.getLogger(__name__)

# DBC serves ~20 records per ListRecords page and shows a high-load HTML
# interstitial after a burst of ~12 pages. Sleep between bursts, not pages.
_OAI_BURST_PAGES = 8
_OAI_BURST_PAUSE_SECONDS = 2.0
_OAI_HTML_RETRY_SECONDS = 20.0

UpsertStatus = Literal["new", "updated", "unchanged"]


def _numeric_id(oai_id: str) -> str:
    return oai_id.rsplit(":", 1)[-1]


def _join(values: list[str] | None) -> str | None:
    if not values:
        return None
    joined = "; ".join(v for v in values if v is not None)
    return joined or None


class _BurstScythe(Scythe):
    def __init__(self, endpoint: str, **kwargs):
        super().__init__(endpoint, **kwargs)
        self._requests_in_burst = 0

    def _request(self, query: dict[str, str]):
        if self._requests_in_burst >= _OAI_BURST_PAGES:
            time.sleep(_OAI_BURST_PAUSE_SECONDS)
            self._requests_in_burst = 0
        response = super()._request(query)
        self._requests_in_burst += 1
        content_type = (response.headers.get("content-type") or "").lower()
        if "html" in content_type and "xml" not in content_type:
            logger.warning("OAI endpoint returned HTML (high-load page); retrying after a pause")
            print("harvest: DBC high-load page, pausing then retrying", file=sys.stderr)
            time.sleep(_OAI_HTML_RETRY_SECONDS)
            response = super()._request(query)
            self._requests_in_burst = 1
        return response


def _upsert_edition(
    conn: sqlite3.Connection,
    *,
    oai_id: str,
    library_key: str,
    numeric_id: str,
    title: str | None,
    creator: str | None,
    date: str | None,
    subject: str | None,
    set_spec: str | None,
    datestamp: str | None,
) -> UpsertStatus:
    press_title, year, month = classify(title, date)
    row = conn.execute("SELECT harvested_at FROM editions WHERE oai_id = ?", (oai_id,)).fetchone()

    if row is None:
        conn.execute(
            """
            INSERT INTO editions
                (oai_id, library, numeric_id, title, creator, date, subject, set_spec,
                 harvested_at, press_title, year, month)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                oai_id,
                library_key,
                numeric_id,
                title,
                creator,
                date,
                subject,
                set_spec,
                datestamp,
                press_title,
                year,
                month,
            ),
        )
        return "new"
    if datestamp is not None and datestamp > row["harvested_at"]:
        conn.execute(
            """
            UPDATE editions
            SET title = ?, creator = ?, date = ?, subject = ?, set_spec = ?, harvested_at = ?,
                press_title = ?, year = ?, month = ?
            WHERE oai_id = ?
            """,
            (title, creator, date, subject, set_spec, datestamp, press_title, year, month, oai_id),
        )
        return "updated"
    conn.execute(
        "UPDATE editions SET press_title = ?, year = ?, month = ? WHERE oai_id = ?",
        (press_title, year, month, oai_id),
    )
    return "unchanged"


def harvest(conn: sqlite3.Connection, library_key: str, oai_endpoint: str, set_spec: str) -> dict:
    new = 0
    updated = 0
    unchanged = 0
    failed: list[dict] = []
    seen = 0

    try:
        with _BurstScythe(oai_endpoint) as scythe:
            iterator = scythe.list_records(metadata_prefix="oai_dc", set_=set_spec, ignore_deleted=True)
            while True:
                try:
                    record = next(iterator)
                except (StopIteration, NoRecordsMatch):
                    break
                except OAIPMHException:
                    raise
                except Exception as exc:  # noqa: BLE001 - parse errors must not abort the invocation
                    logger.warning("harvest failed while parsing a record: %s", exc)
                    failed.append({"oai_id": None, "error": str(exc)})
                    break

                seen += 1
                oai_id = record.header.identifier
                try:
                    metadata = record.metadata
                    status = _upsert_edition(
                        conn,
                        oai_id=oai_id,
                        library_key=library_key,
                        numeric_id=_numeric_id(oai_id),
                        title=_join(metadata.get("title")),
                        creator=_join(metadata.get("creator")),
                        date=_join(metadata.get("date")),
                        subject=_join(metadata.get("subject")),
                        set_spec=record.header.setSpecs[0] if record.header.setSpecs else None,
                        datestamp=record.header.datestamp,
                    )
                    if status == "new":
                        new += 1
                    elif status == "updated":
                        updated += 1
                    else:
                        unchanged += 1
                except Exception as exc:  # noqa: BLE001 - per-record isolation is the point
                    logger.warning("harvest failed for %s: %s", oai_id, exc)
                    failed.append({"oai_id": oai_id, "error": str(exc)})

                if seen % 20 == 0:
                    conn.commit()
                    print(f"harvest: {seen} records ({new} new)", file=sys.stderr)
    except NoRecordsMatch:
        pass

    conn.commit()
    return {
        "library": library_key,
        "set_spec": set_spec,
        "new": new,
        "updated": updated,
        "unchanged": unchanged,
        "failed": failed,
    }
