import pytest
from django.test import override_settings
from django.urls import reverse

from genlab_bestilling import instrumentation
from genlab_bestilling.instrumentation import (
    GeneratedFile,
    InstrumentFileGenerationError,
    build_snapshot,
    resolve_generator,
)
from genlab_bestilling.models import AnalysisPlate, AnalysisType


def _create_plate():
    analysis_type = AnalysisType.objects.create(
        name="Instrument base test",
        instrument_file_generator="test_generator",
    )
    return AnalysisPlate.objects.create(
        analysis_type=analysis_type,
        name="Human-readable plate label",
    )


def _generated_file(content: bytes = b"instrument setup") -> GeneratedFile:
    return GeneratedFile(
        filename="instrument.txt",
        content=content,
        extension=".txt",
        content_type="text/plain; charset=utf-8",
    )


@pytest.mark.django_db(transaction=True)
def test_snapshot_contains_analysis_number_and_both_well_orders():
    plate = _create_plate()

    snapshot = build_snapshot(plate)

    assert snapshot.analysis_number == str(plate.analysis_number)
    assert len(snapshot.wells) == 96
    assert [well.coordinate for well in snapshot.row_major_wells[:4]] == [
        "A01",
        "A02",
        "A03",
        "A04",
    ]
    assert [well.coordinate for well in snapshot.column_major_wells[:4]] == [
        "A01",
        "B01",
        "C01",
        "D01",
    ]


def test_generator_loader_rejects_traversal_and_missing_modules():
    with pytest.raises(InstrumentFileGenerationError, match="relative dotted"):
        resolve_generator("../formats.abi")
    with pytest.raises(InstrumentFileGenerationError, match="not installed"):
        resolve_generator("missing")


def test_analysis_type_requires_configured_generator():
    analysis_type = AnalysisType(name="No generator")

    with pytest.raises(InstrumentFileGenerationError, match="No instrument file"):
        analysis_type.get_instrument_file_generator()


@pytest.mark.django_db(transaction=True)
def test_staff_can_generate_and_download_an_instrument_file(
    admin_client, monkeypatch, tmp_path
):
    with override_settings(MEDIA_ROOT=tmp_path):
        plate = _create_plate()
        monkeypatch.setattr(
            instrumentation,
            "generate_instrument_file",
            lambda _plate: _generated_file(),
        )

        response = admin_client.post(
            reverse("staff:analysis-plates-instrument-file", kwargs={"pk": plate.pk})
        )

        assert response.status_code == 302
        plate.refresh_from_db()
        assert plate.instrument_file.name.endswith("/instrument.txt")
        assert plate.instrument_file.read() == b"instrument setup"
        assert not plate.result_file

        detail = admin_client.get(
            reverse("staff:analysis-plates-detail", kwargs={"pk": plate.pk})
        )
        assert detail.status_code == 200
        assert "Download Instrument File" in detail.content.decode()
        assert plate.instrument_file.url in detail.content.decode()


@pytest.mark.django_db(transaction=True)
def test_regeneration_replaces_file_and_failure_keeps_previous(monkeypatch, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        plate = _create_plate()
        calls = 0
        should_fail = False

        def generate(_plate):
            nonlocal calls
            if should_fail:
                msg = "invalid live plate state"
                raise InstrumentFileGenerationError(msg)
            calls += 1
            return _generated_file(f"instrument setup {calls}".encode())

        monkeypatch.setattr(instrumentation, "generate_instrument_file", generate)
        plate.generate_instrument_file()
        plate.refresh_from_db()
        previous_name = plate.instrument_file.name
        previous_path = tmp_path / previous_name

        plate.generate_instrument_file()
        plate.refresh_from_db()
        assert plate.instrument_file.name != previous_name
        assert not previous_path.exists()
        current_name = plate.instrument_file.name
        current_path = tmp_path / current_name
        assert plate.instrument_file.read() == b"instrument setup 2"

        should_fail = True
        with pytest.raises(InstrumentFileGenerationError, match="invalid live"):
            plate.generate_instrument_file()

        plate.refresh_from_db()
        assert plate.instrument_file.name == current_name
        assert current_path.exists()


@pytest.mark.django_db(transaction=True)
def test_storage_failure_keeps_previous_instrument_file(monkeypatch, tmp_path):
    with override_settings(MEDIA_ROOT=tmp_path):
        plate = _create_plate()
        monkeypatch.setattr(
            instrumentation,
            "generate_instrument_file",
            lambda _plate: _generated_file(),
        )
        plate.generate_instrument_file()
        plate.refresh_from_db()
        previous_name = plate.instrument_file.name
        previous_path = tmp_path / previous_name
        storage = AnalysisPlate._meta.get_field("instrument_file").storage

        def fail_save(*args, **kwargs):
            msg = "storage unavailable"
            raise OSError(msg)

        monkeypatch.setattr(storage, "save", fail_save)
        with pytest.raises(OSError, match="storage unavailable"):
            plate.generate_instrument_file()

        plate.refresh_from_db()
        assert plate.instrument_file.name == previous_name
        assert previous_path.exists()


@pytest.mark.django_db(transaction=True)
def test_instrument_action_requires_staff_login(client):
    plate = _create_plate()

    response = client.post(
        reverse("staff:analysis-plates-instrument-file", kwargs={"pk": plate.pk})
    )

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")
