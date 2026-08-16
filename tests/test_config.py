import pytest

from dlibra_archiver.config import ConfigError, LibraryConfig, get_files_layout, get_library, load_config
from dlibra_archiver.paths import DEFAULT_FILES_LAYOUT

VALID_CONFIG = """
libraries:
  dbc:
    oai_endpoint: "https://www.dbc.wroc.pl/dlibra/oai-pmh-repository.xml"
    content_template: "https://www.dbc.wroc.pl/Content/{id}/download/"
    rate_limit_seconds: 1.5
"""


def test_load_config_parses_library(tmp_config):
    path = tmp_config(VALID_CONFIG)
    libraries = load_config(path)
    assert libraries["dbc"] == LibraryConfig(
        key="dbc",
        oai_endpoint="https://www.dbc.wroc.pl/dlibra/oai-pmh-repository.xml",
        content_template="https://www.dbc.wroc.pl/Content/{id}/download/",
        rate_limit_seconds=1.5,
    )


def test_load_config_missing_file_raises(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(str(tmp_path / "nope.yaml"))


def test_load_config_invalid_yaml_raises(tmp_config):
    path = tmp_config("libraries: [unterminated")
    with pytest.raises(ConfigError, match="Invalid YAML"):
        load_config(path)


def test_load_config_missing_libraries_key_raises(tmp_config):
    path = tmp_config("not_libraries: {}")
    with pytest.raises(ConfigError, match="libraries"):
        load_config(path)


def test_load_config_missing_required_field_raises(tmp_config):
    path = tmp_config(
        """
libraries:
  dbc:
    oai_endpoint: "https://example.org/oai"
"""
    )
    with pytest.raises(ConfigError, match="content_template"):
        load_config(path)


def test_get_library_unknown_key_raises(tmp_config):
    path = tmp_config(VALID_CONFIG)
    with pytest.raises(ConfigError, match="Unknown library"):
        get_library(path, "nope")


def test_get_library_returns_config(tmp_config):
    path = tmp_config(VALID_CONFIG)
    lib = get_library(path, "dbc")
    assert lib.key == "dbc"
    assert lib.rate_limit_seconds == 1.5


def test_get_files_layout_defaults_when_omitted(tmp_config):
    path = tmp_config(VALID_CONFIG)
    assert get_files_layout(path) == DEFAULT_FILES_LAYOUT


def test_get_files_layout_reads_override(tmp_config):
    path = tmp_config(
        """
files_layout: "{year}/{press_title}"
libraries:
  dbc:
    oai_endpoint: "https://example.org/oai"
    content_template: "https://example.org/Content/{id}/download/"
    rate_limit_seconds: 1.5
"""
    )
    assert get_files_layout(path) == "{year}/{press_title}"
