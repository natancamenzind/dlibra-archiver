from pathlib import Path

import pytest

from dlibra_archiver.paths import (
    DEFAULT_FILES_LAYOUT,
    classify,
    dest_dir,
    from_stored_path,
    month_from,
    press_title_from,
    to_stored_path,
    year_from,
)


def test_press_title_strips_duplicated_dc_titles_and_issue_suffix():
    title = (
        "Gazeta Warszawska. R.1790 Nr 11; "
        "Gazeta Warszawska. R.1790 Nr 11; "
        "Gazeta Warszawska. R.1790 Nr 11"
    )
    assert press_title_from(title) == "Gazeta Warszawska"


def test_press_title_strips_trailing_year():
    assert press_title_from("Posłaniec Niedzielny, 1911") == "Posłaniec Niedzielny"


def test_press_title_keeps_plain_title():
    assert press_title_from("Title One") == "Title One"


def test_press_title_unknown_when_empty():
    assert press_title_from(None) == "unknown"
    assert press_title_from("  ") == "unknown"


def test_press_title_sanitizes_path_separators():
    assert "/" not in press_title_from("Foo / Bar")
    assert "\\" not in press_title_from("Foo / Bar")


def test_year_from_date_field():
    assert year_from("1790") == "1790"
    assert year_from("1790-03-15") == "1790"
    assert year_from(None) == "0000"
    assert year_from("undated") == "0000"


def test_month_from_iso_date_or_year_only():
    assert month_from("1790-03-15") == "03"
    assert month_from("1790-3") == "03"
    assert month_from("1790") == "00"
    assert month_from(None) == "00"


def test_dest_dir_default_layout():
    root = Path("/tmp/files")
    path = dest_dir(root, *classify("Gazeta Warszawska. R.1790 Nr 11", "1790"))
    assert path == root / "Gazeta Warszawska" / "1790" / "00"


def test_dest_dir_respects_custom_layout():
    root = Path("/tmp/files")
    press_title, year, month = classify("Gazeta Warszawska", "1790-11-02")
    path = dest_dir(root, press_title, year, month, layout="{year}/{press_title}")
    assert path == root / "1790" / "Gazeta Warszawska"


def test_default_files_layout_placeholders():
    assert DEFAULT_FILES_LAYOUT == "{press_title}/{year}/{month}"


def test_dest_dir_rejects_parent_traversal_in_layout():
    with pytest.raises(ValueError, match=r"\.\."):
        dest_dir(Path("/tmp/files"), "Title", "1790", "00", layout="{press_title}/../x")


def test_stored_path_is_relative_to_files_parent():
    files_root = Path("/tmp/files")
    dest = files_root / "Gazeta" / "1790" / "00" / "x.pdf"
    stored = to_stored_path(files_root, dest)
    assert stored == "files/Gazeta/1790/00/x.pdf"
    assert from_stored_path(files_root, stored) == dest
