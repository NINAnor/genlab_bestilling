"""Excel 97-2003 plate-layout files for the ABI 3500 instrument."""

from __future__ import annotations

from io import BytesIO
from typing import TYPE_CHECKING

import xlwt

from genlab_bestilling.instrumentation import (
    GeneratedFile,
    InstrumentPlateSnapshot,
    build_snapshot,
)

if TYPE_CHECKING:
    from genlab_bestilling.models import AnalysisPlate


_VERSION = "3500 Plate Layout File Version 1.0"
_APPLICATION_TYPE = "Fragment"
_CAPILLARY_LENGTH_CM = "50"
_POLYMER = "POP7"
_WELL_COUNT = "96"
_OWNER_NAME = "KF"
_ASSAY = "Copy Of Fragment_Analysis_Assay_xL"
_FILE_NAME_CONVENTION = "Samplename_well_capillarynumber"
_SAMPLE_TYPE = "Sample"

_PLATE_DETAILS_HEADER = (
    "Plate Name",
    "Application Type",
    "Capillary Length (cm)",
    "Polymer",
    "Number of Wells",
    "Owner Name",
    "Barcode Number",
    "Comments",
)
_WELL_HEADER = (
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


def _sheet_rows(snapshot: InstrumentPlateSnapshot) -> list[tuple[str, ...]]:
    rows = [
        (_VERSION,),
        (),
        _PLATE_DETAILS_HEADER,
        (
            snapshot.analysis_number,
            _APPLICATION_TYPE,
            _CAPILLARY_LENGTH_CM,
            _POLYMER,
            _WELL_COUNT,
            _OWNER_NAME,
            "",
            "",
        ),
        (),
        _WELL_HEADER,
    ]

    rows.extend(
        (
            well.coordinate,
            well.sample_name or "",
            _ASSAY,
            _FILE_NAME_CONVENTION,
            "",
            _SAMPLE_TYPE,
            "",
            "",
            "",
            "",
            "",
            well.marker_name or "",
        )
        for well in snapshot.column_major_wells
    )
    return rows


def generator(plate: AnalysisPlate) -> GeneratedFile:
    """Generate an ABI 3500 plate layout as an Excel 97-2003 workbook."""
    snapshot = build_snapshot(plate)
    workbook = xlwt.Workbook(encoding="utf-8")
    worksheet = workbook.add_sheet("Plate Layout")

    for row_index, row in enumerate(_sheet_rows(snapshot)):
        for column_index, value in enumerate(row):
            worksheet.write(row_index, column_index, value)

    content = BytesIO()
    workbook.save(content)
    return GeneratedFile(
        filename=f"{snapshot.analysis_number}.xls",
        content=content.getvalue(),
        extension=".xls",
        content_type="application/vnd.ms-excel",
    )
