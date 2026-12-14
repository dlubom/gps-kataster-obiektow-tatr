"""Regression tests for the historical exception and subsequent ordinary edits."""

import csv
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from gps_kataster_obiektow_tatr import id_migration
from gps_kataster_obiektow_tatr.data_loader import DataKind, LoadedDataset, LoadedYamlRecord
from gps_kataster_obiektow_tatr.history import compare_history

PAIRS = {
    "BYZ-0020": "BYW-0045",
    "CHZ-0011": "CHW-0057",
    "KSW-0127": "KSZ-0118",
    "KSZ-0006": "KSW-0268",
    "MLZ-0045": "STR-0047",
    "PL-0019": "CHW-0058",
}


def test_closed_registry(tmp_path, monkeypatch):
    assert id_migration.retired_ids() == PAIRS
    with id_migration.MIGRATION_FILE.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == [
            "old_object_id",
            "new_object_id",
            "name_local",
            "old_sector_code",
            "new_sector_code",
            "reason",
        ]
        rows = list(reader)
    assert len(rows) == len(set(PAIRS.values())) == 6
    for row in rows:
        old, new = row["old_object_id"], row["new_object_id"]
        assert row["old_sector_code"] == old.split("-")[0]
        assert row["new_sector_code"] == new.split("-")[0]
        assert row["name_local"] and row["reason"]
        path = Path("data/objects") / row["old_sector_code"] / (old + ".yml")
        assert not path.exists()
    other = tmp_path / "copy.csv"
    other.write_bytes(id_migration.migration_bytes().replace(b"CHW-0057", b"CHW-0058"))
    monkeypatch.setattr(id_migration, "MIGRATION_FILE", other)
    with pytest.raises(ValueError, match="registry"):
        id_migration.retired_ids()


@pytest.fixture
def migration():
    old_records = []
    new_records = []
    for old, new in PAIRS.items():
        path = Path("data/objects") / new.split("-")[0] / (new + ".yml")
        # Simulate the original auto policy independently of future Best choices.
        current = yaml.safe_load(path.read_text())
        current["best_measurement"] = {"mode": "auto"}
        previous = deepcopy(current)
        previous.update(
            id=old,
            id_assignment=dict(
                method="auto",
                assigned_prefix=old.split("-")[0],
                assigned_from_measurement_id="m-001",
                prefix_override_reason=None,
            ),
        )
        new_records.append(LoadedYamlRecord(DataKind.OBJECT, path, current, current))
        old_records.append(
            LoadedYamlRecord(DataKind.OBJECT, Path(old + ".yml"), previous, previous)
        )
    return LoadedDataset(tuple(old_records), (), ()), LoadedDataset(tuple(new_records), (), ())


def test_history_exception_is_one_way_and_one_time(migration):
    old, new = migration
    assert compare_history(old, new) == ()
    assert len(compare_history(new, old)) == 6
    changed = deepcopy(new)
    changed.objects[0].data["best_measurement"].update(mode="manual", measurement_id="m-001")
    assert compare_history(new, changed) == ()
    changed.objects[0].data["measurements"][0]["input_x"] += 1
    assert compare_history(new, changed)[0].code == "HISTORY_MEASUREMENT_CHANGED"
    assert compare_history(replace(old, objects=old.objects + new.objects[:1]), new)


@pytest.mark.parametrize(
    "damage", ["position", "order", "ref", "cave", "best", "id", "assignment", "delete"]
)
def test_migration_rejects_other_changes(migration, damage):
    old, new = migration
    obj = new.objects[0].data
    if damage == "position":
        obj["measurements"][0]["input_y"] += 0.1
    elif damage == "order":
        obj["measurements"].reverse()
    elif damage == "ref":
        obj["external_refs"][0]["external_id"] = "wrong"
    elif damage == "cave":
        obj["cave_id"] = "C-9999"
    elif damage == "best":
        obj["best_measurement"]["mode"] = "manual"
    elif damage == "id":
        obj["id"] = "BYW-9999"
    elif damage == "assignment":
        obj["id_assignment"]["assigned_from_measurement_id"] = "m-001"
    else:
        new = replace(new, objects=new.objects[1:])
    assert compare_history(old, new)[0].code == "HISTORY_OBJECT_DELETED"
