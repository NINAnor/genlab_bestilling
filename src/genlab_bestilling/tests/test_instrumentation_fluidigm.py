import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest
from django.test import override_settings
from django.urls import reverse

from genlab_bestilling.instrumentation import (
    InstrumentFileGenerationError,
    InstrumentPlateSnapshot,
    InstrumentWell,
    fluidigm,
    resolve_generator,
)
from genlab_bestilling.models import AnalysisPlate, AnalysisType, PositiveControl


def _snapshot(*, missing_sample_id: bool = False) -> InstrumentPlateSnapshot:
    wells = []
    for index in range(96):
        row, column = divmod(index, 12)
        sample = index == 0
        control = index == 1
        wells.append(
            InstrumentWell(
                position=index,
                coordinate=f"{'ABCDEFGH'[row]}{column + 1:02d}",
                row_major_index=index,
                has_sample=sample,
                sample_identifier=(None if missing_sample_id else "GENLAB-0001")
                if sample
                else None,
                sample_name=None,
                marker_name=None,
                control_name="Configured positive control" if control else None,
            )
        )
    return InstrumentPlateSnapshot(
        plate_id="plate-id",
        analysis_number="742",
        analysis_type_name="SNP",
        markers=(),
        wells=tuple(wells),
    )


def _local_name(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def test_analysis_type_resolves_fluidigm_generator():
    assert resolve_generator("fluidigm") is fluidigm.generator


def test_fluidigm_generator_outputs_row_major_96_well_soap_xml(monkeypatch):
    snapshot = _snapshot()
    monkeypatch.setattr(fluidigm, "build_snapshot", lambda _plate: snapshot)
    plate = SimpleNamespace(name="Human readable name must be ignored")

    generated = fluidigm.generator(plate)
    # Generated content is trusted; no untrusted XML reaches this parser.
    root = ET.fromstring(generated.content)  # noqa: S314
    objects = list(root.iter())
    container = next(
        item for item in objects if _local_name(item) == "DNASampleContainer"
    )
    samples = [item for item in objects if _local_name(item) == "DNASample"]
    sample_names = [
        next(child for child in sample if _local_name(child) == "Name")
        for sample in samples
    ]

    assert generated.filename == "742.plt"
    assert generated.extension == ".plt"
    assert generated.content_type == "application/xml; charset=utf-8"
    assert _local_name(root) == "Envelope"
    assert (
        next(child for child in container if _local_name(child) == "Name").text == "742"
    )
    assert (
        next(child for child in container if _local_name(child) == "IndexedMethod").text
        == "RowByRow"
    )
    assert (
        next(
            child for child in container if _local_name(child) == "FirstInletLocation"
        ).text
        == "A01"
    )
    assert (
        next(
            child for child in container if _local_name(child) == "iNumberOfUsedWells"
        ).text
        == "2"
    )
    assert len(samples) == 96
    assert [name.text for name in sample_names[:2]] == [
        "GENLAB-0001",
        "Configured positive control",
    ]
    assert (
        sample_names[2].attrib.get("{http://www.w3.org/2001/XMLSchema-instance}null")
        == "1"
    )
    container_barcode = next(
        child for child in container if _local_name(child) == "Barcode"
    )
    control_barcode = next(
        child for child in samples[1] if _local_name(child) == "Barcode"
    )
    assert control_barcode.attrib["href"] == f"#{container_barcode.attrib['id']}"
    assert all(
        next(child for child in sample if _local_name(child) == "SampleType").text
        == "Unknown"
        for sample in samples
    )

    metadata = {(_local_name(item), item.text) for item in objects}
    assert ("PassiveReferenceName", "ROX") in metadata
    assert ("name", "96.96-Sample-SBS96") in metadata
    assert ("ContainerFormat", "SBS96") in metadata
    object_ids = {item.attrib["id"] for item in objects if "id" in item.attrib}
    assert all(
        item.attrib["href"][1:] in object_ids
        for item in objects
        if "href" in item.attrib
    )


def test_fluidigm_generator_requires_genlab_id_for_assigned_sample(monkeypatch):
    monkeypatch.setattr(
        fluidigm, "build_snapshot", lambda _plate: _snapshot(missing_sample_id=True)
    )

    with pytest.raises(InstrumentFileGenerationError, match="no Genlab ID"):
        fluidigm.generator(SimpleNamespace())


@pytest.mark.django_db(transaction=True)
def test_staff_ui_generates_fluidigm_file_with_configured_controls(
    admin_client,
    tmp_path,
):
    with override_settings(MEDIA_ROOT=tmp_path):
        analysis_type = AnalysisType.objects.create(
            name="SNP genotyping",
            instrument_file_generator="fluidigm",
        )
        plate = AnalysisPlate.objects.create(
            name="Do not use as container name",
            analysis_type=analysis_type,
        )
        control = PositiveControl.objects.create(name="Laboratory control 7")
        reserved = plate.positions.get(position=0)
        controlled = plate.positions.get(position=8)
        reserved.is_reserved = True
        reserved.save(update_fields=["is_reserved"])
        controlled.is_reserved = True
        controlled.positive_control = control
        controlled.save(update_fields=["is_reserved", "positive_control"])

        response = admin_client.post(
            reverse("staff:analysis-plates-instrument-file", kwargs={"pk": plate.pk})
        )

        assert response.status_code == 302
        plate.refresh_from_db()
        assert plate.instrument_file.name.endswith(f"/{plate.analysis_number}.plt")
        # Generated content is trusted; no untrusted XML reaches this parser.
        root = ET.fromstring(plate.instrument_file.read())  # noqa: S314
        nodes = list(root.iter())
        container = next(
            node for node in nodes if _local_name(node) == "DNASampleContainer"
        )
        samples = [node for node in nodes if _local_name(node) == "DNASample"]
        container_name = next(
            child for child in container if _local_name(child) == "Name"
        )
        used_wells = next(
            child for child in container if _local_name(child) == "iNumberOfUsedWells"
        )
        sample_name = next(
            child for child in samples[1] if _local_name(child) == "Name"
        )

        assert container_name.text == str(plate.analysis_number)
        assert used_wells.text == "1"
        assert sample_name.text == "Laboratory control 7"

        detail = admin_client.get(
            reverse("staff:analysis-plates-detail", kwargs={"pk": plate.pk})
        )
        assert detail.status_code == 200
        assert plate.instrument_file.url in detail.content.decode()
