"""Shared interfaces and persistence for code-generated instrument files."""

from __future__ import annotations

import importlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from django.apps import apps
from django.core.files.base import ContentFile
from django.db import transaction

if TYPE_CHECKING:
    from genlab_bestilling.models import AnalysisPlate


SOURCE_PREFIX = "genlab_bestilling.instrumentation"
SOURCE_ROOT = Path(__file__).resolve().parent
_RELATIVE_MODULE_PATH = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")
WELL_COUNT = 96


class InstrumentFileGenerationError(ValueError):
    """Raised when a plate cannot produce a valid instrument file."""


@dataclass(frozen=True)
class GeneratedFile:
    filename: str
    content: bytes
    extension: str
    content_type: str


@dataclass(frozen=True)
class MarkerSnapshot:
    name: str
    channel: str | None


@dataclass(frozen=True)
class InstrumentWell:
    position: int
    coordinate: str
    row_major_index: int
    has_sample: bool
    sample_identifier: str | None
    sample_name: str | None
    marker_name: str | None
    control_name: str | None

    @property
    def label(self) -> str | None:
        return self.sample_identifier or self.control_name

    @property
    def is_occupied(self) -> bool:
        return self.has_sample or self.control_name is not None


@dataclass(frozen=True)
class InstrumentPlateSnapshot:
    plate_id: str
    analysis_number: str
    analysis_type_name: str | None
    markers: tuple[MarkerSnapshot, ...]
    wells: tuple[InstrumentWell, ...]

    @property
    def row_major_wells(self) -> tuple[InstrumentWell, ...]:
        return tuple(sorted(self.wells, key=lambda well: well.row_major_index))

    @property
    def column_major_wells(self) -> tuple[InstrumentWell, ...]:
        return tuple(sorted(self.wells, key=lambda well: well.position))


@runtime_checkable
class InstrumentFileGenerator(Protocol):
    def __call__(self, plate: AnalysisPlate) -> GeneratedFile: ...


def build_snapshot(plate: AnalysisPlate) -> InstrumentPlateSnapshot:
    """Load a plate and its assignments once, without traversing polymorphic plates."""
    PlatePosition = apps.get_model("genlab_bestilling", "PlatePosition")

    markers = tuple(
        MarkerSnapshot(name=marker.name, channel=marker.instrument_channel)
        for marker in plate.markers.all().order_by("name")
    )
    fallback_marker = markers[0] if len(markers) == 1 else None
    wells: list[InstrumentWell] = []

    positions = (
        PlatePosition.objects.filter(plate_id=plate.pk)
        .select_related(
            "sample_raw",
            "sample_marker__sample",
            "sample_marker__marker",
            "positive_control",
        )
        .order_by("position")
    )
    for well in positions:
        sample_marker = well.sample_marker
        sample = sample_marker.sample if sample_marker else well.sample_raw
        marker = sample_marker.marker if sample_marker else None
        row_index = well.position % 8
        column_index = well.position // 8
        if marker:
            marker_name = marker.name
        elif sample and fallback_marker:
            marker_name = fallback_marker.name
        else:
            marker_name = None
        control_name = well.positive_control.name if well.positive_control else None
        wells.append(
            InstrumentWell(
                position=well.position,
                coordinate=f"{'ABCDEFGH'[row_index]}{column_index + 1:02d}",
                row_major_index=row_index * 12 + column_index,
                has_sample=sample is not None,
                sample_identifier=sample.genlab_id if sample else None,
                sample_name=(sample.name or sample.genlab_id) if sample else None,
                marker_name=marker_name,
                control_name=control_name,
            )
        )

    if len(wells) != WELL_COUNT:
        msg = (
            f"A {WELL_COUNT}-well plate must have {WELL_COUNT} positions; "
            f"found {len(wells)}."
        )
        raise InstrumentFileGenerationError(msg)

    return InstrumentPlateSnapshot(
        plate_id=str(plate.pk),
        analysis_number=str(plate.analysis_number),
        analysis_type_name=plate.analysis_type.name if plate.analysis_type else None,
        markers=markers,
        wells=tuple(wells),
    )


def resolve_generator(relative_path: str) -> InstrumentFileGenerator:
    """Resolve a validated relative path to a source-controlled generator module."""
    if not _RELATIVE_MODULE_PATH.fullmatch(relative_path):
        msg = "Instrument generator path must be a relative dotted module path."
        raise InstrumentFileGenerationError(msg)

    module_name = f"{SOURCE_PREFIX}.{relative_path}"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        msg = f"Instrument generator '{relative_path}' is not installed."
        raise InstrumentFileGenerationError(msg) from error

    module_file = getattr(module, "__file__", None)
    if not module_file or not Path(module_file).resolve().is_relative_to(SOURCE_ROOT):
        msg = f"Instrument generator '{relative_path}' is not source-controlled."
        raise InstrumentFileGenerationError(msg)

    generator = getattr(module, "generator", None)
    if not isinstance(generator, InstrumentFileGenerator):
        msg = (
            f"Instrument generator '{relative_path}' does not implement "
            "the generator interface."
        )
        raise InstrumentFileGenerationError(msg)
    return generator


def generate_instrument_file(plate: AnalysisPlate) -> GeneratedFile:
    analysis_type = plate.analysis_type
    if not analysis_type:
        msg = "This analysis plate has no analysis type."
        raise InstrumentFileGenerationError(msg)
    generator = analysis_type.get_instrument_file_generator()
    generated_file = generator(plate)
    if not isinstance(generated_file, GeneratedFile):
        msg = (
            f"Instrument generator '{analysis_type.instrument_file_generator}' "
            "returned an invalid file."
        )
        raise InstrumentFileGenerationError(msg)
    return generated_file


def save_instrument_file(plate_id: str) -> GeneratedFile:
    """Generate and replace the stored file without losing the last valid version."""
    AnalysisPlate = apps.get_model("genlab_bestilling", "AnalysisPlate")

    storage = AnalysisPlate._meta.get_field("instrument_file").storage
    new_name: str | None = None
    try:
        with transaction.atomic():
            plate = AnalysisPlate.objects.select_for_update().get(pk=plate_id)
            generated_file = generate_instrument_file(plate)
            old_name = plate.instrument_file.name
            requested_name = (
                f"analysis_orders/instrument_files/{plate.pk}/"
                f"{Path(generated_file.filename).name}"
            )
            new_name = storage.save(requested_name, ContentFile(generated_file.content))
            plate.instrument_file.name = new_name
            plate.save(update_fields=["instrument_file"])
    except Exception:
        if new_name:
            try:
                storage.delete(new_name)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Could not clean up failed instrument file %s", new_name
                )
        raise

    if old_name and old_name != new_name:
        try:
            storage.delete(old_name)
        except Exception:
            logging.getLogger(__name__).exception(
                "Could not delete replaced instrument file %s", old_name
            )
    return generated_file
