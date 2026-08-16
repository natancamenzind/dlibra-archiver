from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, NoReturn

import click
import httpx
from oaipmh_scythe.exceptions import OAIPMHException

from dlibra_archiver import config as config_module
from dlibra_archiver import db as db_module
from dlibra_archiver import download as download_module
from dlibra_archiver import extract as extract_module
from dlibra_archiver import harvest as harvest_module

_PENDING_DOWNLOAD_SQL = """
SELECT oai_id FROM editions e
WHERE e.library = ? AND NOT EXISTS (SELECT 1 FROM files f WHERE f.edition_oai_id = e.oai_id)
"""
_EDITION_EXISTS_SQL = "SELECT 1 FROM editions WHERE oai_id = ? AND library = ?"
_PENDING_EXTRACT_SQL = """
SELECT DISTINCT e.oai_id FROM editions e
JOIN files f ON f.edition_oai_id = e.oai_id
WHERE e.library = ?
  AND NOT EXISTS (SELECT 1 FROM page_text pt WHERE pt.edition_oai_id = e.oai_id)
"""
_EDITION_HAS_FILE_SQL = """
SELECT 1 FROM editions e
JOIN files f ON f.edition_oai_id = e.oai_id
WHERE e.oai_id = ? AND e.library = ?
"""


def emit(result: dict) -> None:
    click.echo(json.dumps(result, ensure_ascii=False))


def fatal_error(message: str) -> NoReturn:
    click.echo(message, err=True)
    sys.exit(1)


def _get_library(ctx: click.Context, library_key: str) -> config_module.LibraryConfig:
    try:
        return config_module.get_library(ctx.obj["config_path"], library_key)
    except config_module.ConfigError as exc:
        fatal_error(str(exc))


def _require_edition_xor_pending(edition_oai_id: str | None, pending: bool) -> None:
    if bool(edition_oai_id) == bool(pending):
        fatal_error("Exactly one of --edition or --pending must be given")


def _resolve_oai_ids(
    conn: sqlite3.Connection,
    library_key: str,
    edition_oai_id: str | None,
    *,
    edition_sql: str,
    missing: str,
    pending_sql: str,
) -> list[str]:
    if edition_oai_id:
        if conn.execute(edition_sql, (edition_oai_id, library_key)).fetchone() is None:
            fatal_error(missing)
        return [edition_oai_id]
    return [row["oai_id"] for row in conn.execute(pending_sql, (library_key,)).fetchall()]


@contextmanager
def _db(ctx: click.Context) -> Iterator:
    conn = db_module.get_connection(ctx.obj["db_path"])
    try:
        yield conn
    finally:
        conn.close()


@click.group(invoke_without_command=True, no_args_is_help=False)
@click.option("--config", "config_path", default="config.yaml", show_default=True, type=click.Path())
@click.option("--db", "db_path", default="archiver.db", show_default=True, type=click.Path())
@click.pass_context
def cli(ctx: click.Context, config_path: str, db_path: str) -> None:
    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config_path
    ctx.obj["db_path"] = db_path
    db_module.get_connection(db_path).close()
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


@cli.command("harvest")
@click.option("--library", "library_key", required=True)
@click.option("--set", "set_spec", required=True)
@click.pass_context
def harvest_cmd(ctx: click.Context, library_key: str, set_spec: str) -> None:
    lib = _get_library(ctx, library_key)
    with _db(ctx) as conn:
        try:
            result = harvest_module.harvest(conn, library_key, lib.oai_endpoint, set_spec)
        except (OAIPMHException, httpx.HTTPError, httpx.TransportError) as exc:
            fatal_error(f"harvest failed: {exc}")
    emit(result)


@cli.command("download")
@click.option("--library", "library_key", required=True)
@click.option("--edition", "edition_oai_id", default=None)
@click.option("--pending", "pending", is_flag=True, default=False)
@click.pass_context
def download_cmd(ctx: click.Context, library_key: str, edition_oai_id: str | None, pending: bool) -> None:
    _require_edition_xor_pending(edition_oai_id, pending)
    lib = _get_library(ctx, library_key)
    with _db(ctx) as conn:
        oai_ids = _resolve_oai_ids(
            conn,
            library_key,
            edition_oai_id,
            edition_sql=_EDITION_EXISTS_SQL,
            missing=f"unknown edition for library '{library_key}': {edition_oai_id}",
            pending_sql=_PENDING_DOWNLOAD_SQL,
        )
        result = download_module.download(
            conn,
            library_key,
            lib.content_template,
            lib.rate_limit_seconds,
            Path("files"),
            oai_ids,
            files_layout=config_module.get_files_layout(ctx.obj["config_path"]),
        )
    emit(result)


@cli.command("extract")
@click.option("--library", "library_key", required=True)
@click.option("--edition", "edition_oai_id", default=None)
@click.option("--pending", "pending", is_flag=True, default=False)
@click.pass_context
def extract_cmd(ctx: click.Context, library_key: str, edition_oai_id: str | None, pending: bool) -> None:
    _require_edition_xor_pending(edition_oai_id, pending)
    _get_library(ctx, library_key)
    with _db(ctx) as conn:
        oai_ids = _resolve_oai_ids(
            conn,
            library_key,
            edition_oai_id,
            edition_sql=_EDITION_HAS_FILE_SQL,
            missing=f"no downloaded file for edition in library '{library_key}': {edition_oai_id}",
            pending_sql=_PENDING_EXTRACT_SQL,
        )
        result = extract_module.extract(conn, library_key, Path("files"), oai_ids)
    emit(result)
