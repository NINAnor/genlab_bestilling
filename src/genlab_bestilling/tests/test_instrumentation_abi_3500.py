from genlab_bestilling.instrumentation import (
    InstrumentPlateSnapshot,
    InstrumentWell,
    abi_3500,
)


def _snapshot() -> InstrumentPlateSnapshot:
    wells = tuple(
        InstrumentWell(
            position=position,
            coordinate=f"{'ABCDEFGH'[position % 8]}{position // 8 + 1:02d}",
            row_major_index=(position % 8) * 12 + position // 8,
            has_sample=position == 0,
            sample_identifier="G24ABC00123" if position == 0 else None,
            sample_name="Assigned sample" if position == 0 else None,
            marker_name="Marker 1" if position == 0 else None,
            control_name=None,
        )
        for position in range(96)
    )
    return InstrumentPlateSnapshot(
        plate_id="1",
        analysis_number="4801",
        analysis_type_name="ABI 3500",
        markers=(),
        wells=wells,
    )


def test_abi_rows_keep_fixed_settings_and_map_sample_and_marker():
    rows = abi_3500._sheet_rows(_snapshot())

    assert len(rows) == 102
    assert rows[0] == ("3500 Plate Layout File Version 1.0",)
    assert rows[2][:8] == (
        "Plate Name",
        "Application Type",
        "Capillary Length (cm)",
        "Polymer",
        "Number of Wells",
        "Owner Name",
        "Barcode Number",
        "Comments",
    )
    assert rows[3] == ("4801", "Fragment", "50", "POP7", "96", "KF", "", "")
    assert rows[5] == (
        "Well",
        "Sample Name",
        "Assay",
        "File Name Convention",
        "Results Group",
        "Sample Type",
        "User Defined Field 1",
        "User Defined Field 2",
        "User Defined Field 3",
        "User Defined Field 4",
        "User Defined Field 5",
        "Comments",
    )
    assert rows[6] == (
        "A01",
        "Assigned sample",
        "Copy Of Fragment_Analysis_Assay_xL",
        "Samplename_well_capillarynumber",
        "",
        "Sample",
        "",
        "",
        "",
        "",
        "",
        "Marker 1",
    )
    assert rows[7][0] == "B01"
    assert rows[-1][0] == "H12"


def test_generator_returns_legacy_xls_named_with_analysis_number(monkeypatch):
    monkeypatch.setattr(abi_3500, "build_snapshot", lambda _plate: _snapshot())

    generated = abi_3500.generator(object())

    assert generated.filename == "4801.xls"
    assert generated.extension == ".xls"
    assert generated.content_type == "application/vnd.ms-excel"
    assert generated.content.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))
    assert not generated.content.startswith(b"PK")
