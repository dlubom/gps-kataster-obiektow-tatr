import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from gps_kataster_obiektow_tatr.id_allocation import IdSequence
from gps_kataster_obiektow_tatr.prefix_resolver import (
    OUTSIDE_COUNTRIES_CODE,
    OUTSIDE_COUNTRIES_MESSAGE,
    OUTSIDE_VALLEYS_CODE,
    OUTSIDE_VALLEYS_MESSAGE,
    PrefixResolution,
    PrefixResolutionArea,
    PrefixResolutionStatus,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSIGN_ID_PATH = REPO_ROOT / "scripts" / "assign_id.py"

spec = importlib.util.spec_from_file_location("assign_id", ASSIGN_ID_PATH)
assert spec is not None
assert spec.loader is not None
assign_id = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = assign_id
spec.loader.exec_module(assign_id)


class StubResolver:
    def __init__(self, resolution: PrefixResolution) -> None:
        self.resolution = resolution

    def resolve(self, *, lat: float, lon: float) -> PrefixResolution:
        return self.resolution


def test_empty_prefix_directory_gives_first_id(tmp_path: Path) -> None:
    assert assign_id.next_object_number(objects_dir=tmp_path) == 1


def test_existing_object_files_give_next_number(tmp_path: Path) -> None:
    prefix_dir = tmp_path / "O"
    prefix_dir.mkdir()
    (prefix_dir / "O-0001.yml").touch()
    (prefix_dir / "O-0002.yml").touch()
    (prefix_dir / "O-not-a-number.yml").touch()
    (prefix_dir / "OTHER-9999.yml").touch()

    assert assign_id.next_object_number(objects_dir=tmp_path) == 3


def test_large_existing_number_extends_beyond_four_digits(tmp_path: Path) -> None:
    prefix_dir = tmp_path / "O"
    prefix_dir.mkdir()
    (prefix_dir / "O-9999.yml").touch()

    assert assign_id.next_object_number(objects_dir=tmp_path) == 10000


def test_proposal_formats_resolver_warning(tmp_path: Path) -> None:
    resolution = PrefixResolution(
        status=PrefixResolutionStatus.WARNING,
        area=PrefixResolutionArea.POLAND,
        prefix="PL",
        code=OUTSIDE_VALLEYS_CODE,
        message=OUTSIDE_VALLEYS_MESSAGE,
        x_1992=485_000.123,
        y_1992=637_000.456,
    )

    proposal = assign_id.propose_id(
        lat=52.2297,
        lon=21.0122,
        objects_dir=tmp_path,
        resolver=StubResolver(resolution),
    )

    assert assign_id.format_proposal(proposal).splitlines() == [
        "proposed_id: O-0001",
        "sector_code: PL",
        "next_number: 1",
        "status: warning",
        "area: poland",
        "x_1992: 485000.12",
        "y_1992: 637000.46",
        f"warning: {OUTSIDE_VALLEYS_CODE}: {OUTSIDE_VALLEYS_MESSAGE}",
    ]


def test_resolution_without_prefix_exits_without_proposal(tmp_path: Path) -> None:
    resolution = PrefixResolution(
        status=PrefixResolutionStatus.ERROR,
        area=PrefixResolutionArea.OUTSIDE_PL_SK,
        prefix=None,
        code=OUTSIDE_COUNTRIES_CODE,
        message=OUTSIDE_COUNTRIES_MESSAGE,
        x_1992=320_000.0,
        y_1992=460_000.0,
    )

    with pytest.raises(assign_id.IdAssignmentError):
        assign_id.propose_id(
            lat=50.0755,
            lon=14.4378,
            objects_dir=tmp_path,
            resolver=StubResolver(resolution),
        )


def test_cli_accepts_lat_lon_and_prints_proposed_id(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(ASSIGN_ID_PATH),
            "--objects-dir",
            str(tmp_path),
            "49.23459299",
            "19.87589498",
        ],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )

    assert "proposed_id: O-0001" in result.stdout
    assert "status: ok" in result.stdout
    assert "warning:" not in result.stdout


@pytest.mark.parametrize("extension", ["yml", "yaml", "sql"])
def test_assignment_scans_file_suffixes_and_ignores_false_id_names(tmp_path, extension):
    prefix_dir = tmp_path / "O"
    prefix_dir.mkdir()
    for name in [
        "O-0001.yml",
        f"O-0042.{extension}",
        "O-0042.sql",
        "OTHER-9999.yml",
        "O-9999.yml.bak",
        "O-9998.YML",
        "O-bad.yml",
        "O--9999.yml",
        "O-9999.yml\n",
        "O-9999.txt",
    ]:
        (prefix_dir / name).touch()
    (prefix_dir / "O-9999.yml").mkdir()
    before = set(prefix_dir.iterdir())
    assert [assign_id.next_object_number(objects_dir=tmp_path) for _ in range(2)] == [
        43,
        43,
    ]
    assert set(prefix_dir.iterdir()) == before


@pytest.mark.parametrize(
    ("prefix", "width", "existing", "reserved", "expected"),
    [
        ("KSW", 4, [], [], ["KSW-0001", "KSW-0002"]),
        ("KSW", 4, ["KSW-0001", "KSW-0009", "KSW-0009"], [], ["KSW-0010", "KSW-0011"]),
        ("KSW", 4, ["KSW-0009"], ["KSW-0012", "KSW-0011"], ["KSW-0013", "KSW-0014"]),
        ("KSW", 4, ["C-9999", "CHZ-9999", "m-999"], [], ["KSW-0001", "KSW-0002"]),
        ("C", 4, ["KSW-9999", "C-9999"], [], ["C-10000", "C-10001"]),
        ("m", 3, ["m-001", "m-003", "m-003"], ["m-009"], ["m-010", "m-011"]),
        ("m", 3, ["m-999"], [], ["m-1000", "m-1001"]),
        ("m", 3, ["M-999", "m--999", "m-999x", "m-999\n", " m-999"], [], ["m-001", "m-002"]),
    ],
)
def test_id_sequence_respects_namespace_maximum_and_batch_reservations(
    prefix, width, existing, reserved, expected
):
    original_existing, original_reserved = existing[:], reserved[:]
    sequence = IdSequence(prefix, width=width, existing_ids=existing, reserved_ids=reserved)
    assert [sequence.next_id(), sequence.next_id()] == expected
    assert (existing, reserved) == (original_existing, original_reserved)


def test_reserving_more_ids_never_reuses_a_number():
    sequence = IdSequence("KSW", existing_ids=["KSW-0001"])
    assert sequence.next_id() == "KSW-0002"
    sequence.reserve(["KSW-0001", "KSW-0002", "CHZ-9999"])
    assert sequence.next_id() == "KSW-0003"
    sequence.reserve(["KSW-0010"])
    assert sequence.next_id() == "KSW-0011"


def test_same_next_id_across_sectors(tmp_path):
    (tmp_path / "O").mkdir()
    (tmp_path / "O/O-9999.yml").touch()
    proposals = [
        assign_id.propose_id(lat=lat, lon=lon, objects_dir=tmp_path)
        for lat, lon in [(49.23459299, 19.87589498), (49.2418333, 19.92359727)]
    ]
    assert [p.resolution.prefix for p in proposals] == ["KSW", "MLZ"]
    assert [p.object_id for p in proposals] == ["O-10000", "O-10000"]


@pytest.mark.parametrize("relative", ["O-1034.yml", "KSW/O-1034.yaml", "O/sub/O-1034.yml"])
def test_misplaced_object_is_reported_and_its_id_is_reserved(tmp_path, relative, capsys):
    (tmp_path / "O").mkdir()
    (tmp_path / "O/O-1033.yml").touch()
    misplaced = tmp_path / relative
    misplaced.parent.mkdir(parents=True, exist_ok=True)
    misplaced.touch()
    assert assign_id.main(["--objects-dir", str(tmp_path), "49.23459299", "19.87589498"]) == 0
    captured = capsys.readouterr()
    assert "proposed_id: O-1035" in captured.out
    assert str(misplaced) in captured.err
    assert str(tmp_path / "O") in captured.err
