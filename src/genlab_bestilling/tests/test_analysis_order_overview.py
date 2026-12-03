from django.urls import reverse

from genlab_bestilling.models import AnalysisOrder, AnalysisType, Marker


def test_analysis_order_overview_shows_distinct_analysis_types(client, genlab_setup):
    order = AnalysisOrder.objects.create(
        genrequest_id=1,
        contact_person="Test Person",
        contact_email="test@example.com",
    )
    analysis_type = AnalysisType.objects.create(name="DNA sequencing")
    other_analysis_type = AnalysisType.objects.create(name="PCR")
    order.markers.add(
        Marker.objects.create(name="Marker A", analysis_type=analysis_type),
        Marker.objects.create(name="Marker B", analysis_type=analysis_type),
        Marker.objects.create(name="Marker C", analysis_type=other_analysis_type),
    )
    client.force_login(order.genrequest.creator)

    response = client.get(
        reverse(
            "genrequest-analysis-detail",
            kwargs={"genrequest_id": order.genrequest_id, "pk": order.pk},
        )
    )

    assert response.status_code == 200
    assert list(response.context["analysis_types"]) == ["DNA sequencing", "PCR"]
    assert "Analysis type(s): DNA sequencing, PCR" in response.content.decode()
