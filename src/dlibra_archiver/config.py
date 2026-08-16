from __future__ import annotations

from dataclasses import dataclass

import yaml

from dlibra_archiver.paths import DEFAULT_FILES_LAYOUT

REQUIRED_FIELDS = ("oai_endpoint", "content_template", "rate_limit_seconds")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class LibraryConfig:
    key: str
    oai_endpoint: str
    content_template: str
    rate_limit_seconds: float


def _read_raw(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
    except FileNotFoundError as exc:
        raise ConfigError(f"Config file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc

    if not isinstance(raw, dict) or "libraries" not in raw:
        raise ConfigError(f"Config {path} is missing the top-level 'libraries' key")
    return raw


def load_config(path: str) -> dict[str, LibraryConfig]:
    raw = _read_raw(path)

    libraries: dict[str, LibraryConfig] = {}
    for key, entry in raw["libraries"].items():
        missing = [field for field in REQUIRED_FIELDS if field not in entry]
        if missing:
            raise ConfigError(f"Library '{key}' in {path} is missing required fields: {missing}")
        libraries[key] = LibraryConfig(
            key=key,
            oai_endpoint=entry["oai_endpoint"],
            content_template=entry["content_template"],
            rate_limit_seconds=float(entry["rate_limit_seconds"]),
        )
    return libraries


def get_library(path: str, key: str) -> LibraryConfig:
    libraries = load_config(path)
    if key not in libraries:
        raise ConfigError(f"Unknown library '{key}' in {path}. Known libraries: {sorted(libraries)}")
    return libraries[key]


def get_files_layout(path: str) -> str:
    layout = _read_raw(path).get("files_layout")
    if isinstance(layout, str) and layout.strip():
        return layout.strip()
    return DEFAULT_FILES_LAYOUT
