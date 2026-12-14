"""Generate QX Manager 2.2.0.71 plate setup CSV (provisional; pending confirmation)."""

from __future__ import annotations

import csv
import io
from typing import TYPE_CHECKING

from genlab_bestilling.instrumentation import (
    GeneratedFile,
    InstrumentFileGenerationError,
    InstrumentPlateSnapshot,
    InstrumentWell,
    build_snapshot,
)
from genlab_bestilling.models import Marker

if TYPE_CHECKING:
    from genlab_bestilling.models import AnalysisPlate

FILENAME_PREFIX = "analysis_"
CSV_HEADERS = (
    "Well",
    "Sample",
    "SampleType",
    "SampleDesc1",
    "SampleDesc2",
    "Experiment",
    "ExperimentType",
    "SupermixName",
    "AssayType",
    "TargetName",
    "TargetType",
    "Signal Ch1",
    "Signal Ch2",
    "Reference Copies",
    "Well Notes",
    "Plot?",
    "RdqConversionFactor",
)

# QX200 QX Manager documents FAM/EvaGreen on Ch1 and HEX/VIC on Ch2.
# SYBR is not listed as EvaGreen, and NED/PET are not supported in its two-channel
# assay table, so those selections cannot be mapped without guessing.
SIGNAL_CHANNELS = {
    Marker.QXManagerChannel.FAM: ("FAM", "None"),
    Marker.QXManagerChannel.HEX: ("None", "HEX"),
    Marker.QXManagerChannel.VIC: ("None", "VIC"),
}


def _channel_values(marker_name: str, dye: str) -> tuple[str, str]:
    try:
        return SIGNAL_CHANNELS[dye]
    except KeyError as error:
        supported = ", ".join(SIGNAL_CHANNELS)
        msg = (
            f"QX Manager channel mapping for {dye!r} on marker {marker_name!r} "
            f"is not established by the documented two-channel format. "
            f"Supported mappings: {supported}."
        )
        raise InstrumentFileGenerationError(msg) from error


def _marker_channels(snapshot: InstrumentPlateSnapshot) -> dict[str, tuple[str, str]]:
    markers = Marker.objects.filter(
        name__in=[marker.name for marker in snapshot.markers]
    )
    configured = {marker.name: marker.qx_manager_channel for marker in markers}
    channels: dict[str, tuple[str, str]] = {}
    for marker in snapshot.markers:
        dye = configured.get(marker.name, "")
        if not dye:
            msg = f"Marker {marker.name!r} has no QX Manager channel configured."
            raise InstrumentFileGenerationError(msg)
        channels[marker.name] = _channel_values(marker.name, dye)
    return channels


def _record(
    well: InstrumentWell, marker_name: str, channels: tuple[str, str]
) -> tuple[str, ...]:
    occupied = well.is_occupied
    sample_type = "Unknown" if well.has_sample else "Positive Control"
    if not occupied:
        sample_type = "Unused"

    return (
        well.coordinate,
        well.label or "",
        sample_type,
        "",
        "",
        "",
        "",
        "",
        "Single target per channel",
        marker_name if occupied else "",
        "Unknown" if occupied else "",
        *(channels if occupied else ("None", "None")),
        "",
        "",
        "FALSE",
        "",
    )


def generate(plate: AnalysisPlate) -> GeneratedFile:
    snapshot = build_snapshot(plate)
    if len(snapshot.markers) not in (1, 2):
        msg = "QX Manager generation requires exactly one or two selected markers."
        raise InstrumentFileGenerationError(msg)

    channels = _marker_channels(snapshot)
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(CSV_HEADERS)

    for well in snapshot.row_major_wells:
        for marker in snapshot.markers:
            writer.writerow(_record(well, marker.name, channels[marker.name]))

    filename = f"{FILENAME_PREFIX}{snapshot.analysis_number}.csv"
    return GeneratedFile(
        filename=filename,
        content=output.getvalue().encode("utf-8"),
        extension=".csv",
        content_type="text/csv; charset=utf-8",
    )


generator = generate
