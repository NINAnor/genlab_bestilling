import pytest

from genlab_bestilling.instrumentation import generate_instrument_file
from genlab_bestilling.models import (
    AnalysisPlate,
    AnalysisType,
    Area,
    PlatePosition,
    PositiveControl,
    Sample,
    Species,
)


@pytest.mark.django_db(transaction=True)
def test_qs5_generator_writes_96_row_major_wells_and_uses_analysis_number():
    analysis_type = AnalysisType.objects.create(
        name="QS5 qPCR",
        instrument_file_generator="qs5",
    )
    plate = AnalysisPlate.objects.create(
        analysis_type=analysis_type,
        name="Do not use this name",
    )
    species = Species.objects.create(
        name="Test species",
        area=Area.objects.create(name="Test area"),
    )
    sample = Sample.objects.create(
        species=species,
        year=2026,
        genlab_id="G26ABC00001",
    )
    PlatePosition.objects.filter(plate=plate, position=0).update(sample_raw=sample)
    control = PositiveControl.objects.create(name="QS5 Positive Control")
    control_position = PlatePosition.objects.get(plate=plate, position=8)
    control_position.is_reserved = True
    control_position.positive_control = control
    control_position.save()

    generated_file = generate_instrument_file(plate)
    rows = generated_file.content.decode("utf-8").splitlines()
    expected_coordinates = [
        f"{row}{column:02d}" for row in "ABCDEFGH" for column in range(1, 13)
    ]
    parsed_rows = [row.split("\t") for row in rows]

    assert generated_file.filename == f"{plate.analysis_number}.txt"
    assert generated_file.filename != f"{plate.name}.txt"
    assert generated_file.extension == ".txt"
    assert generated_file.content_type == "text/plain; charset=utf-8"
    assert len(parsed_rows) == 96
    assert all(len(row) == 2 for row in parsed_rows)
    assert [row[0] for row in parsed_rows] == expected_coordinates
    assert parsed_rows[0] == ["A01", "G26ABC00001"]
    assert parsed_rows[1] == ["A02", "QS5 Positive Control"]
    assert parsed_rows[-1] == ["H12", ""]
