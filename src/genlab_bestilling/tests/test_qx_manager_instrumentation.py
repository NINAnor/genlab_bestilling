import csv
import io

import pytest

from genlab_bestilling.instrumentation import (
    InstrumentFileGenerationError,
    InstrumentPlateSnapshot,
    InstrumentWell,
    MarkerSnapshot,
    qx_manager,
)
from genlab_bestilling.models import Marker


def _snapshot(marker_names: tuple[str, ...]) -> InstrumentPlateSnapshot:
    wells = tuple(
        InstrumentWell(
            position=position,
            coordinate=f"{'ABCDEFGH'[position % 8]}{position // 8 + 1:02d}",
            row_major_index=(position % 8) * 12 + position // 8,
            has_sample=position == 0,
            sample_identifier="SAMPLE-1" if position == 0 else None,
            sample_name="sample one" if position == 0 else None,
            marker_name=marker_names[0] if position == 0 else None,
            control_name=None,
        )
        for position in range(96)
    )
    return InstrumentPlateSnapshot(
        plate_id="1",
        analysis_number="42",
        analysis_type_name="QX Manager",
        markers=tuple(MarkerSnapshot(name=name) for name in marker_names),
        wells=wells,
    )


def _rows(content: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(content.decode("utf-8"))))


def test_one_marker_generates_96_well_records_and_uses_analysis_number(monkeypatch):
    snapshot = _snapshot(("Target A",))
    monkeypatch.setattr(qx_manager, "build_snapshot", lambda _plate: snapshot)
    monkeypatch.setattr(
        qx_manager,
        "_marker_channels",
        lambda _snapshot: {"Target A": ("FAM", "None")},
    )

    generated = qx_manager.generate(object())
    rows = _rows(generated.content)

    assert generated.filename == "analysis_42.csv"
    assert len(rows) == 96
    assert rows[0]["Well"] == "A01"
    assert rows[0]["Sample"] == "SAMPLE-1"
    assert rows[0]["TargetName"] == "Target A"
    assert rows[0]["Signal Ch1"] == "FAM"
    assert rows[0]["Signal Ch2"] == "None"
    assert rows[1]["SampleType"] == "Unused"
    assert rows[1]["Signal Ch1"] == "None"
    assert rows[1]["Signal Ch2"] == "None"


def test_two_markers_generate_two_records_per_well_without_name_sort_channeling(
    monkeypatch,
):
    snapshot = _snapshot(("Z marker", "A marker"))
    monkeypatch.setattr(qx_manager, "build_snapshot", lambda _plate: snapshot)
    monkeypatch.setattr(
        qx_manager,
        "_marker_channels",
        lambda _snapshot: {
            "Z marker": ("FAM", "None"),
            "A marker": ("None", "VIC"),
        },
    )

    rows = _rows(qx_manager.generate(object()).content)

    assert len(rows) == 192
    assert [(row["Well"], row["TargetName"]) for row in rows[:2]] == [
        ("A01", "Z marker"),
        ("A01", "A marker"),
    ]
    assert [row["Sample"] for row in rows[:2]] == ["SAMPLE-1", "SAMPLE-1"]
    assert [row["Signal Ch1"] for row in rows[:2]] == ["FAM", "None"]
    assert [row["Signal Ch2"] for row in rows[:2]] == ["None", "VIC"]
    assert [row["SampleType"] for row in rows[2:4]] == ["Unused", "Unused"]


@pytest.mark.parametrize("dye", ["NED", "PET", "SYBR"])
def test_unsupported_dye_mapping_is_reported_instead_of_guessed(dye):
    with pytest.raises(
        InstrumentFileGenerationError, match=r"mapping.*not established"
    ):
        qx_manager._channel_values("Target A", dye)


def test_generation_rejects_marker_counts_outside_one_or_two(monkeypatch):
    snapshot = _snapshot(("A", "B", "C"))
    monkeypatch.setattr(qx_manager, "build_snapshot", lambda _plate: snapshot)

    with pytest.raises(InstrumentFileGenerationError, match="exactly one or two"):
        qx_manager.generate(object())


def test_marker_channel_options_include_requested_dyes():
    assert [value for value, _label in Marker.QXManagerChannel.choices] == [
        "FAM",
        "HEX",
        "VIC",
        "NED",
        "PET",
        "SYBR",
    ]
