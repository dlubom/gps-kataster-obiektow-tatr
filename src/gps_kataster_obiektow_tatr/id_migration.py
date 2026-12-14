"""Closed, one-time mapping of the six approved object identifiers."""

import csv
import hashlib
from pathlib import Path

MIGRATION_FILE = Path(__file__).resolve().parents[2] / "config/object-id-migration.csv"


def migration_bytes() -> bytes:
    # Changing this contract requires a code review, even for an edited or removed row.
    content = MIGRATION_FILE.read_bytes()
    if (
        hashlib.sha256(content).hexdigest()
        != "37cf4e9bc53e2a37d7f569ee5d08568340e6c227b40f119d0ce6275583aafe13"
    ):
        raise ValueError("Unexpected object ID migration registry")
    return content


def retired_ids() -> dict[str, str]:
    rows = csv.DictReader(migration_bytes().decode("utf-8").splitlines())
    return {row["old_object_id"]: row["new_object_id"] for row in rows}
