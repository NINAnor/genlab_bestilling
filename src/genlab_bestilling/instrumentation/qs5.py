"""QS5 qPCR plate setup file generator."""

from __future__ import annotations

from typing import TYPE_CHECKING

from genlab_bestilling.instrumentation import (
    GeneratedFile,
    InstrumentFileGenerationError,
    build_snapshot,
)

if TYPE_CHECKING:
    from genlab_bestilling.models import AnalysisPlate


def generator(plate: AnalysisPlate) -> GeneratedFile:
    """Generate a 96-well, row-major QS5 setup file."""
    snapshot = build_snapshot(plate)
    wells = snapshot.row_major_wells
    for well in wells:
        if well.has_sample and not well.sample_identifier:
            msg = f"Sample in well {well.coordinate} has no Genlab ID."
            raise InstrumentFileGenerationError(msg)

    rows = [f"{well.coordinate}\t{well.label or ''}" for well in wells]
    return GeneratedFile(
        filename=f"{snapshot.analysis_number}.txt",
        content=("\n".join(rows) + "\n").encode("utf-8"),
        extension=".txt",
        content_type="text/plain; charset=utf-8",
    )
