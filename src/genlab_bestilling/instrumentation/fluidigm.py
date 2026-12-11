"""Fluidigm BioMark 96-well sample setup file generator."""

from __future__ import annotations

import itertools
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import TYPE_CHECKING

from genlab_bestilling.instrumentation import (
    GeneratedFile,
    InstrumentFileGenerationError,
    InstrumentPlateSnapshot,
    build_snapshot,
)

SOAP_ENV = "http://schemas.xmlsoap.org/soap/envelope/"
SOAP_ENC = "http://schemas.xmlsoap.org/soap/encoding/"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
XSD = "http://www.w3.org/2001/XMLSchema"
CLR = "http://schemas.microsoft.com/soap/encoding/clr/1.0"
FLUIDIGM = (
    "http://schemas.microsoft.com/clr/nsassem/Fluidigm.BioMark.DataModel/"
    "DataModel%2C%20Version%3D1.1.0.0%2C%20Culture%3Dneutral%2C%20"
    "PublicKeyToken%3Dnull"
)
DISPENSING = (
    "http://schemas.microsoft.com/clr/nsassem/Fluidigm.BioMark.DataModel."
    "Dispensing/DataModel%2C%20Version%3D1.1.0.0%2C%20Culture%3Dneutral%2C%20"
    "PublicKeyToken%3Dnull"
)
COLLECTIONS = "http://schemas.microsoft.com/clr/ns/System.Collections"
SAMPLE_WELL_COUNT = 96
SAMPLE_TYPES = ("Unknown", "NTC", "Control")

ET.register_namespace("SOAP-ENV", SOAP_ENV)
ET.register_namespace("SOAP-ENC", SOAP_ENC)
ET.register_namespace("xsi", XSI)
ET.register_namespace("xsd", XSD)
ET.register_namespace("a1", FLUIDIGM)
ET.register_namespace("a2", DISPENSING)
ET.register_namespace("a4", COLLECTIONS)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from genlab_bestilling.instrumentation import InstrumentWell
    from genlab_bestilling.models import AnalysisPlate


def _qname(namespace: str, tag: str) -> str:
    return f"{{{namespace}}}{tag}"


def _element(
    parent: ET.Element,
    tag: str,
    *,
    namespace: str | None = None,
    text: str | int | None = None,
    attributes: dict[str, str] | None = None,
) -> ET.Element:
    element = ET.SubElement(
        parent,
        _qname(namespace, tag) if namespace else tag,
        attributes or {},
    )
    if text is not None:
        element.text = str(text)
    return element


class _SoapGraph:
    """Build SOAP-encoded objects while keeping references and arrays coherent."""

    def __init__(self) -> None:
        self._ids = itertools.count(1)
        self.body = ET.Element("placeholder")

    def new_id(self) -> str:
        return f"ref-{next(self._ids)}"

    def object(
        self,
        tag: str,
        *,
        namespace: str = FLUIDIGM,
        parent: ET.Element | None = None,
    ) -> tuple[str, ET.Element]:
        object_id = self.new_id()
        element = _element(
            parent if parent is not None else self.body,
            tag,
            namespace=namespace,
            attributes={"id": object_id},
        )
        return object_id, element

    def array(
        self,
        items: Iterable[str],
        *,
        array_type: str = "xsd:anyType",
        capacity: int | None = None,
        parent: ET.Element | None = None,
    ) -> str:
        item_ids = tuple(items)
        array_capacity = len(item_ids) if capacity is None else capacity
        if array_capacity < len(item_ids):
            msg = "SOAP array capacity cannot be smaller than its item count."
            raise ValueError(msg)
        array_id = self.new_id()
        array = _element(
            parent if parent is not None else self.body,
            "Array",
            namespace=SOAP_ENC,
            attributes={
                "id": array_id,
                _qname(SOAP_ENC, "arrayType"): f"{array_type}[{array_capacity}]",
            },
        )
        for item_id in item_ids:
            _element(array, "item", attributes={"href": f"#{item_id}"})
        return array_id

    def array_list(
        self,
        items: Iterable[str],
        *,
        capacity: int | None = None,
        version: int | None = None,
    ) -> str:
        item_ids = tuple(items)
        list_id = self.new_id()
        backing_array_id = self.array(item_ids, capacity=capacity)
        list_element = _element(
            self.body,
            "ArrayList",
            namespace=COLLECTIONS,
            attributes={"id": list_id},
        )
        _element(
            list_element,
            "_items",
            attributes={"href": f"#{backing_array_id}"},
        )
        _element(list_element, "_size", text=len(item_ids))
        _element(
            list_element,
            "_version",
            text=len(item_ids) if version is None else version,
        )
        return list_id

    @staticmethod
    def reference(parent: ET.Element, tag: str, object_id: str) -> None:
        _element(parent, tag, attributes={"href": f"#{object_id}"})

    @staticmethod
    def null(parent: ET.Element, tag: str, *, namespace: str | None = None) -> None:
        _element(
            parent,
            tag,
            namespace=namespace,
            attributes={_qname(XSI, "null"): "1"},
        )


@dataclass(frozen=True)
class _WellLayout:
    label: str
    row: int
    column: int
    index: int
    well_type: str


@dataclass(frozen=True)
class _ContainerSetup:
    analysis_number: str
    used_well_count: int
    contents_id: str
    sample_array_id: str
    recording_id: str
    barcode_id: str


def _append_container_well(
    graph: _SoapGraph,
    layout: _WellLayout,
) -> str:
    object_id, element = graph.object("ContainerWell", namespace=DISPENSING)
    _element(element, "type", text=layout.well_type)
    _element(
        element,
        "strLabel",
        text=layout.label,
        attributes={"id": graph.new_id()},
    )
    _element(element, "nColumnIndex", text=layout.column)
    _element(
        element,
        "strRowIndex",
        text=chr(ord("A") + layout.row),
        attributes={"id": graph.new_id()},
    )
    _element(element, "nRowNumericIndex", text=layout.row + 1)
    _element(element, "index", text=layout.index)
    return object_id


def _append_chip_well(
    graph: _SoapGraph,
    layout: _WellLayout,
) -> str:
    object_id, element = graph.object("ChipUIRenderingDefinitionWell")
    _element(element, "type", text=layout.well_type)
    _element(
        element,
        "sbsRowIndex",
        text=chr(ord("A") + layout.row),
        attributes={"id": graph.new_id()},
    )
    _element(element, "sbsColIndex", text=layout.column)
    _element(
        element,
        "sbsLabel",
        text=layout.label,
        attributes={"id": graph.new_id()},
    )
    _element(element, "index", text=layout.index)
    _element(element, "bIsAvailableForUse", text="true")
    return object_id


def _build_well_mapping(
    graph: _SoapGraph,
) -> tuple[dict[int, str], dict[int, str], list[str]]:
    source_ids: dict[int, str] = {}
    target_ids: dict[int, str] = {}
    well_map_ids: list[str] = []

    for row in range(8):
        for column in range(12):
            sample_index = row * 12 + column
            source_ids[sample_index] = _append_container_well(
                graph,
                _WellLayout(
                    label=f"{chr(ord('A') + row)}{column + 1}",
                    row=row,
                    column=column + 1,
                    index=sample_index + 1,
                    well_type="Any",
                ),
            )

    for sample_index in range(SAMPLE_WELL_COUNT):
        row, column_offset = divmod(sample_index, 6)
        target_column = column_offset + 19
        target_label = f"{chr(ord('A') + row)}{target_column}"
        target_ids[sample_index] = _append_container_well(
            graph,
            _WellLayout(
                label=target_label,
                row=row,
                column=target_column,
                index=sample_index + 1,
                well_type="Reagent",
            ),
        )

        map_id, well_map = graph.object("WellMap", namespace=DISPENSING)
        graph.reference(well_map, "targetWell", target_ids[sample_index])
        graph.reference(well_map, "sourceWell", source_ids[sample_index])
        well_map_ids.append(map_id)

    return source_ids, target_ids, well_map_ids


def _build_dispensing_steps(
    graph: _SoapGraph,
    source_ids: dict[int, str],
    target_ids: dict[int, str],
    well_map_ids: list[str],
) -> tuple[str, str]:
    dispense_step_ids: list[str] = []
    for source_column in range(12):
        hit_ids = [source_ids[row * 12 + source_column] for row in range(8)]
        hits_list_id = graph.array_list(hit_ids, capacity=8, version=9)
        first_sample_index = source_column
        step_id, step = graph.object("DispenseStep", namespace=DISPENSING)
        graph.reference(step, "hits", hits_list_id)
        _element(step, "overrideMapping", text="true")
        graph.reference(step, "targetWell", target_ids[first_sample_index])
        graph.reference(step, "sourceWell", source_ids[first_sample_index])
        dispense_step_ids.append(step_id)

    steps_list_id = graph.array_list(dispense_step_ids, capacity=16, version=14)
    maps_list_id = graph.array_list(well_map_ids, capacity=128, version=99)
    return steps_list_id, maps_list_id


def _build_graphics(graph: _SoapGraph, barcode_id: str) -> str:
    graphic_ids = []
    graphics = (
        ("Rectangle", ("0", "0", "32", "32")),
        ("FilledRectangle", ("-4.4250487E-07", "1.525879E-08", "29.8595", "29.8195")),
    )
    for graphic_type, dimensions in graphics:
        object_id, graphic = graph.object("ChipUIRenderingDefinitionGraphic")
        graph.null(graphic, "anchor")
        _element(graphic, "anchorPoint", text="Center")
        _element(graphic, "anchorTo", text="Center")
        _element(graphic, "type", text=graphic_type)
        rectangle = _element(graphic, "rect")
        for field, value in zip(
            ("x", "y", "width", "height"),
            dimensions,
            strict=True,
        ):
            _element(rectangle, field, text=value)
        graph.reference(graphic, "label", barcode_id)
        graphic_ids.append(object_id)
    return graph.array_list(graphic_ids, capacity=4, version=2)


def _build_chip_definition(graph: _SoapGraph, barcode_id: str) -> str:
    chip_well_ids: list[str] = []
    for well_type, first_column in (("Reagent", 1), ("Sample", 19)):
        for column_offset in range(6):
            for row in range(16):
                column = first_column + column_offset
                index = column_offset * 16 + row + 1
                label = f"{chr(ord('A') + row)}{column}"
                chip_well_ids.append(
                    _append_chip_well(
                        graph,
                        _WellLayout(
                            label=label,
                            row=row,
                            column=column,
                            index=index,
                            well_type=well_type,
                        ),
                    )
                )

    chip_wells_list_id = graph.array_list(chip_well_ids, capacity=256, version=192)
    graphics_list_id = _build_graphics(graph, barcode_id)
    chip_definition_id, chip_definition = graph.object("ChipUIRenderingDefinition")
    graph.reference(chip_definition, "wells", chip_wells_list_id)
    _element(chip_definition, "format", text="SBS384")
    _element(
        chip_definition,
        "SampleReagentWellLayoutID",
        text="96x96_WELL_LAYOUT_V1",
        attributes={"id": graph.new_id()},
    )
    _element(
        chip_definition,
        "Name",
        text="96.96 (138x)",
        attributes={"id": graph.new_id()},
    )
    _element(
        chip_definition,
        "ChipDefGUID",
        text="14DE959B-3099-4ac2-A151-7C37015974B1",
        attributes={"id": graph.new_id()},
    )
    graph.reference(chip_definition, "Graphics", graphics_list_id)
    return chip_definition_id


def _build_recording(
    graph: _SoapGraph,
    steps_list_id: str,
    maps_list_id: str,
    chip_definition_id: str,
) -> str:
    recording_id, recording = graph.object("DispenseRecording", namespace=DISPENSING)
    _element(
        recording,
        "name",
        text="96.96-Sample-SBS96",
        attributes={"id": graph.new_id()},
    )
    _element(
        recording,
        "description",
        text="Dispensing scheme: from a SBS96 plate to 96.96 Sample Inlets",
        attributes={"id": graph.new_id()},
    )
    _element(recording, "mappingtype", text="Samples")
    _element(recording, "pipetteOrientation", text="Columns")
    _element(recording, "pipette", text="Tips8")
    _element(recording, "pipetteSpacing", text=9)
    graph.reference(recording, "steps", steps_list_id)
    graph.reference(recording, "wellmaps", maps_list_id)
    _element(recording, "SourcePlateContainerType", text="SBSPlate")
    _element(recording, "SourcePlateContainerFormat", text="SBS96")
    graph.null(recording, "SourcePlateDefinition")
    _element(recording, "TargetPlateContainerType", text="FICC")
    _element(recording, "TargetPlateContainerFormat", text="SBS384")
    graph.reference(recording, "TargetPlateDefinition", chip_definition_id)
    return recording_id


def _build_metadata(graph: _SoapGraph, barcode_id: str) -> str:
    """Build Fluidigm's fixed 96.96 dispensing and chip-layout metadata."""
    source_ids, target_ids, well_map_ids = _build_well_mapping(graph)
    steps_list_id, maps_list_id = _build_dispensing_steps(
        graph,
        source_ids,
        target_ids,
        well_map_ids,
    )
    chip_definition_id = _build_chip_definition(graph, barcode_id)
    return _build_recording(
        graph,
        steps_list_id,
        maps_list_id,
        chip_definition_id,
    )


def _validate_wells(wells: tuple[InstrumentWell, ...]) -> None:
    if len(wells) != SAMPLE_WELL_COUNT:
        msg = f"Fluidigm BioMark requires exactly {SAMPLE_WELL_COUNT} wells."
        raise InstrumentFileGenerationError(msg)

    for well in wells:
        if well.has_sample and not well.sample_identifier:
            msg = f"Sample in well {well.coordinate} has no Genlab ID."
            raise InstrumentFileGenerationError(msg)
        if well.has_sample and well.control_name:
            msg = f"Well {well.coordinate} cannot contain a sample and a control."
            raise InstrumentFileGenerationError(msg)

        if well.control_name is not None and not well.control_name:
            msg = f"Control in well {well.coordinate} has no configured name."
            raise InstrumentFileGenerationError(msg)


def _new_envelope(graph: _SoapGraph) -> ET.Element:
    envelope = ET.Element(
        _qname(SOAP_ENV, "Envelope"),
        {
            _qname(
                SOAP_ENV, "encodingStyle"
            ): "http://schemas.xmlsoap.org/soap/encoding/",
            "xmlns:clr": CLR,
            "xmlns:xsd": XSD,
        },
    )
    body = _element(envelope, "Body", namespace=SOAP_ENV)
    graph.body = body
    return envelope


def _append_sample_contents(graph: _SoapGraph) -> str:
    references_list_id = graph.array_list([])
    sample_type_ids = []
    for sample_type in SAMPLE_TYPES:
        type_id, type_element = graph.object(
            "DNASampleContents_x002B_DNASampleTypeContent"
        )
        _element(type_element, "SampleType", text=sample_type)
        _element(type_element, "bIncluded", text="true")
        sample_type_ids.append(type_id)
    type_contents_list_id = graph.array_list(sample_type_ids, capacity=4, version=3)

    contents_id, contents = graph.object("DNASampleContents")
    graph.reference(contents, "References", references_list_id)
    graph.reference(contents, "TypeContents", type_contents_list_id)
    _element(
        contents,
        "PassiveReferenceName",
        text="ROX",
        attributes={"id": graph.new_id()},
    )
    return contents_id


def _append_samples(
    graph: _SoapGraph,
    wells: tuple[InstrumentWell, ...],
    barcode_id: str,
) -> str:
    sample_ids = [graph.new_id() for _ in wells]
    name_ids = [graph.new_id() if well.label else None for well in wells]
    sample_array_id = graph.array(sample_ids, array_type="a1:Sample")
    for sample_id, name_id, well in zip(sample_ids, name_ids, wells, strict=True):
        sample = _element(
            graph.body,
            "DNASample",
            namespace=FLUIDIGM,
            attributes={"id": sample_id},
        )
        _element(sample, "SampleType", text="Unknown")
        _element(sample, "dRelativeConcentration", text=1)
        graph.null(sample, "CompareRefID")
        graph.null(sample, "CompareRefToID")
        graph.null(sample, "IDKey")
        if name_id:
            _element(sample, "Name", text=well.label, attributes={"id": name_id})
        else:
            graph.null(sample, "Name")
        graph.null(sample, "ReferenceID")
        if well.control_name:
            graph.reference(sample, "Barcode", barcode_id)
        else:
            graph.null(sample, "Barcode")
        graph.null(sample, "Description")
    return sample_array_id


def _append_container(
    graph: _SoapGraph,
    setup: _ContainerSetup,
) -> None:
    _, container = graph.object("DNASampleContainer")
    graph.reference(container, "dnaSampleContents", setup.contents_id)
    graph.reference(container, "SampleArray", setup.sample_array_id)
    graph.reference(container, "ToChipContainerMapping", setup.recording_id)
    _element(
        container,
        "SampleMap",
        namespace=None,
        attributes={_qname(XSI, "type"): "xsd:anyType", _qname(XSI, "null"): "1"},
    )
    _element(container, "ContainerType", text="SBSPlate")
    _element(container, "ContainerFormat", text="SBS96")
    _element(
        container,
        "iNumberOfUsedWells",
        text=setup.used_well_count,
    )
    _element(container, "iNumberOfColumns", text=12)
    _element(container, "iNumberOfWells", text=SAMPLE_WELL_COUNT)
    _element(
        container,
        "FirstInletLocation",
        text="A01",
        attributes={"id": graph.new_id()},
    )
    _element(container, "IndexedMethod", text="RowByRow")
    graph.null(container, "WellContent")
    _element(
        container,
        "ContainerTypeName",
        text="96 Wellplate",
        attributes={"id": graph.new_id()},
    )
    _element(
        container,
        "Name",
        text=setup.analysis_number,
        attributes={"id": graph.new_id()},
    )
    graph.null(container, "ReferenceID")
    _element(container, "Barcode", attributes={"id": setup.barcode_id})
    graph.null(container, "Description")


def _render_soap(snapshot: InstrumentPlateSnapshot) -> bytes:
    wells = snapshot.row_major_wells
    _validate_wells(wells)
    graph = _SoapGraph()
    envelope = _new_envelope(graph)
    contents_id = _append_sample_contents(graph)
    barcode_id = graph.new_id()
    recording_id = _build_metadata(graph, barcode_id)
    sample_array_id = _append_samples(graph, wells, barcode_id)
    _append_container(
        graph,
        _ContainerSetup(
            analysis_number=snapshot.analysis_number,
            used_well_count=sum(well.is_occupied for well in wells),
            contents_id=contents_id,
            sample_array_id=sample_array_id,
            recording_id=recording_id,
            barcode_id=barcode_id,
        ),
    )
    return ET.tostring(envelope, encoding="utf-8", xml_declaration=True)


def generator(plate: AnalysisPlate) -> GeneratedFile:
    """Generate a 96-well BioMark SOAP/XML plate setup file."""
    snapshot = build_snapshot(plate)
    analysis_number = snapshot.analysis_number
    filename = f"{analysis_number}.plt"
    return GeneratedFile(
        filename=filename,
        content=_render_soap(snapshot),
        extension=".plt",
        content_type="application/xml; charset=utf-8",
    )
