from django.urls import reverse
from pytest_django.asserts import assertContains

from genlab_bestilling.models import AnalysisOrder, AnalysisType, Marker


def test_staff_order_overview_shows_distinct_analysis_types(admin_client, genlab_setup):
    order = AnalysisOrder.objects.create(
        genrequest_id=1,
        contact_person="Test Person",
        contact_email="test@example.com",
    )
    analysis_type = AnalysisType.objects.create(name="DNA sequencing")
    other_analysis_type = AnalysisType.objects.create(name="PCR")
    order.markers.add(
        Marker.objects.create(name="Marker A", analysis_type=other_analysis_type),
        Marker.objects.create(name="Marker B", analysis_type=analysis_type),
        Marker.objects.create(name="Marker C", analysis_type=analysis_type),
    )
    response = admin_client.get(
        reverse("staff:order-analysis-detail", kwargs={"pk": order.pk})
    )

    assertContains(response, "Analysis type(s)")
    assertContains(response, "DNA sequencing, PCR", count=1)
