"""Load catalogue source records from YAML."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

from gps_kataster_obiektow_tatr.yaml_io import load_unique_yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = REPO_ROOT / "data"
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_CATALOG_BYTES = 256 * 1024 * 1024
FORMAT_MARKER = "catalog.json"
CATALOG_FORMAT = {"format": "postgresql-yaml", "schema_version": 2}

OBJECTS_DIR_NAME = "objects"
CAVES_DIR_NAME = "caves"
RELATIONS_DIR_NAME = "relations"
DATA_DIRECTORIES = (OBJECTS_DIR_NAME, CAVES_DIR_NAME, RELATIONS_DIR_NAME, "publications")


class DataKind(StrEnum):
    """Kinds of domain YAML records loaded from ``data/``."""

    OBJECT = "object"
    CAVE = "cave"
    RELATION = "relation"
    PUBLICATION = "publication"


@dataclass(frozen=True, slots=True)
class LoadedYamlRecord:
    """A YAML record plus its file path for validation reports."""

    kind: DataKind
    path: Path
    data: dict[str, Any]
    raw_data: dict[str, Any]


@dataclass(frozen=True, slots=True, kw_only=True)
class MeasurementRegion:
    """PostGIS sector of one measurement, independent of the object ID."""

    object_id: str
    measurement_id: str
    sector_code: str | None
    sector_name: str | None


@dataclass(frozen=True, slots=True)
class LoadedDataset:
    """Records in stable order; the entry point defines source or read-model semantics."""

    objects: tuple[LoadedYamlRecord, ...]
    caves: tuple[LoadedYamlRecord, ...]
    relations: tuple[LoadedYamlRecord, ...]

    publications: tuple[LoadedYamlRecord, ...] = ()
    # SQL read-model metadata, separate from authored records and their YAML.
    measurement_regions: tuple[MeasurementRegion, ...] = ()

    def records(self) -> tuple[LoadedYamlRecord, ...]:
        """Return all loaded records in stable validation order."""

        return (*self.objects, *self.caves, *self.relations, *self.publications)


class YamlDataLoadError(ValueError):
    """Raised when a YAML source file cannot be loaded as a domain record."""

    def __init__(self, path: Path, message: str) -> None:
        self.path = path
        super().__init__(f"{path}: {message}")


class DataDirectoryError(ValueError):
    """Raised when a required source dataset directory is missing or is a file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        super().__init__(f"{path}: required data directory is missing or is not a directory")


def require_data_directory(path: Path) -> None:
    """Reject a missing/file directory before build output or YAML record operations."""
    if not path.is_dir():
        raise DataDirectoryError(path)


def require_dataset_layout(data_dir: Path, *, canonical: bool) -> None:
    """Require all entity directories; only legacy may omit its bibliography."""
    require_data_directory(data_dir)
    for name in DATA_DIRECTORIES:
        path = data_dir / name
        if canonical or name != "publications" or path.exists():
            require_data_directory(path)


def load_yaml_dataset(data_dir: Path = DEFAULT_DATA_DIR) -> LoadedDataset:
    """Read current v2 YAML only, guarding files before parsing their contents."""
    marker = data_dir / FORMAT_MARKER
    if not marker.is_file():
        raise YamlDataLoadError(marker, "Canonical YAML catalogue format marker is missing")
    try:
        metadata = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise YamlDataLoadError(marker, "Invalid catalogue format marker") from exc
    if metadata != CATALOG_FORMAT:
        raise YamlDataLoadError(marker, "Unsupported catalogue storage format")
    require_dataset_layout(data_dir, canonical=True)
    size = 0
    for name in DATA_DIRECTORIES:
        for path in iter_yaml_paths(data_dir / name):
            if path.is_symlink():
                raise YamlDataLoadError(path, "YAML snapshots must not be symlinks")
            file_size = path.stat().st_size
            size += file_size
            if file_size > MAX_FILE_BYTES or size > MAX_CATALOG_BYTES:
                raise YamlDataLoadError(path, "YAML snapshot size limit exceeded")
    return _load_dataset_records(data_dir)


def _load_dataset_records(data_dir: Path) -> LoadedDataset:
    """Read records after the caller checks the current or accepted-history layout."""
    for name in DATA_DIRECTORIES:
        if path := next((data_dir / name).rglob("*.sql"), None):
            raise YamlDataLoadError(path, "SQL snapshots are not YAML catalogue data")
    return LoadedDataset(
        objects=load_records(
            data_dir / OBJECTS_DIR_NAME,
            kind=DataKind.OBJECT,
            normalize=_normalize_object,
        ),
        caves=load_records(
            data_dir / CAVES_DIR_NAME,
            kind=DataKind.CAVE,
            normalize=_normalize_cave,
        ),
        relations=load_records(
            data_dir / RELATIONS_DIR_NAME,
            kind=DataKind.RELATION,
            normalize=_normalize_relation,
        ),
        publications=load_records(
            data_dir / "publications",
            kind=DataKind.PUBLICATION,
            normalize=_normalize_relation,
        ),
    )


def load_records(
    root_dir: Path,
    *,
    kind: DataKind,
    normalize: _Normalizer,
) -> tuple[LoadedYamlRecord, ...]:
    """Load all YAML records below ``root_dir`` in deterministic path order."""

    return tuple(
        _load_record(path, kind=kind, normalize=normalize) for path in iter_yaml_paths(root_dir)
    )


def iter_yaml_paths(root_dir: Path) -> tuple[Path, ...]:
    """Return sorted YAML paths, including symlinks so callers can reject them."""

    if not root_dir.exists():
        return ()

    paths = [
        path
        for suffix in ("*.yml", "*.yaml")
        for path in root_dir.rglob(suffix)
        if path.is_symlink() or path.is_file()
    ]
    return tuple(sorted(paths))


type _Normalizer = Callable[[dict[str, Any]], dict[str, Any]]


def _load_record(
    path: Path,
    *,
    kind: DataKind,
    normalize: _Normalizer,
) -> LoadedYamlRecord:
    raw_data = _load_yaml_mapping(path)
    return LoadedYamlRecord(
        kind=kind,
        path=path,
        raw_data=raw_data,
        data=normalize(raw_data),
    )


def _load_yaml_mapping(path: Path) -> dict[str, Any]:
    try:
        data = load_unique_yaml(path)
    except yaml.YAMLError as exc:
        raise YamlDataLoadError(path, f"invalid YAML: {exc}") from exc

    if not isinstance(data, dict):
        raise YamlDataLoadError(path, "YAML document must be a mapping")

    return data


def _normalize_object(raw_data: dict[str, Any]) -> dict[str, Any]:
    data = deepcopy(raw_data)
    _setdefault_list(data, "external_refs")
    _setdefault_list(data, "measurements")
    _setdefault_list(data, "attachments")

    measurements = data.get("measurements")
    if isinstance(measurements, list):
        for measurement in measurements:
            if isinstance(measurement, dict):
                _setdefault_list(measurement, "tags")

    return data


def _normalize_cave(raw_data: dict[str, Any]) -> dict[str, Any]:
    data = deepcopy(raw_data)
    _setdefault_list(data, "external_refs")
    _setdefault_list(data, "object_ids")
    return data


def _normalize_relation(raw_data: dict[str, Any]) -> dict[str, Any]:
    return deepcopy(raw_data)


def _setdefault_list(data: dict[str, Any], key: str) -> None:
    if key not in data:
        data[key] = []
