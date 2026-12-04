from django.urls import include, path
from rest_framework.routers import DefaultRouter

from staff.api import (
    AnalysisOrderSampleMarkerViewSet,
    AnalysisOrdersListViewSet,
    AnalysisPlatesViewSet,
    ExtractionPlatesViewSet,
    OrderAPIView,
    PositiveControlViewSet,
    SampleMarkerViewSet,
)

from .views import (
    AnalysisOrderDetailView,
    AnalysisOrderListView,
    AnalysisPlateCreateView,
    AnalysisPlateDetailView,
    AnalysisPlateInstrumentFileView,
    AnalysisPlatePositionsView,
    AnalysisPlateUpdateView,
    AnalysisPlateUploadView,
    DashboardView,
    EquipmentOrderDetailView,
    EqupimentOrderListView,
    ExtractionOrderDetailView,
    ExtractionOrderListView,
    ExtractionPlateCreateView,
    ExtractionPlateDetailView,
    ExtractionPlateIsolateActionView,
    ExtractionPlateListView,
    ExtractionPlatePositionsView,
    ExtractionPlateUpdateView,
    GenerateGenlabIDsView,
    GenrequestDetailView,
    GenrequestListView,
    MarkAsSeenView,
    OrderExtractionSamplesListView,
    OrderPrioritizedAdminView,
    OrderToDraftActionView,
    OrderToNextStatusActionView,
    ProjectArchiveActionView,
    ProjectDetailView,
    ProjectListView,
    ProjectValidateActionView,
    SampleDetailView,
    SampleLabView,
    SampleMarkersView,
    SamplesListView,
    StaffEditView,
    UpdateInternalNote,
)

app_name = "staff"

router = DefaultRouter()
router.register(
    "api/analysis-plates", AnalysisPlatesViewSet, basename="api-analysis-plates"
)
router.register(
    "api/extraction-plates", ExtractionPlatesViewSet, basename="api-extraction-plates"
)
router.register(
    "api/positive-controls", PositiveControlViewSet, basename="api-positive-controls"
)
router.register(
    "api/sample-markers", SampleMarkerViewSet, basename="api-sample-markers"
)
router.register(
    "api/analysis-orders", AnalysisOrdersListViewSet, basename="api-analysis-orders"
)

urlpatterns = [
    path("", DashboardView.as_view(), name="dashboard"),
    path("projects/", ProjectListView.as_view(), name="projects-list"),
    path("projects/<str:pk>/", ProjectDetailView.as_view(), name="projects-detail"),
    path(
        "projects/<str:pk>/verify/",
        ProjectValidateActionView.as_view(),
        name="projects-verify",
    ),
    path(
        "projects/<str:pk>/archive/",
        ProjectArchiveActionView.as_view(),
        name="projects-archive",
    ),
    path(
        "genrequests/",
        GenrequestListView.as_view(),
        name="genrequests-list",
    ),
    path(
        "genrequests/<int:pk>/",
        GenrequestDetailView.as_view(),
        name="genrequests-detail",
    ),
    path(
        "orders/analysis/", AnalysisOrderListView.as_view(), name="order-analysis-list"
    ),
    path(
        "orders/equipment/",
        EqupimentOrderListView.as_view(),
        name="order-equipment-list",
    ),
    path(
        "orders/extraction/",
        ExtractionOrderListView.as_view(),
        name="order-extraction-list",
    ),
    path(
        "orders/analysis/<int:pk>/",
        AnalysisOrderDetailView.as_view(),
        name="order-analysis-detail",
    ),
    path(
        "orders/<int:pk>/to-draft/",
        OrderToDraftActionView.as_view(),
        name="order-to-draft",
    ),
    path(
        "orders/<int:pk>/to-next-status/",
        OrderToNextStatusActionView.as_view(),
        name="order-to-next-status",
    ),
    path(
        "<str:model_type>/<int:pk>/add-staff/",
        StaffEditView.as_view(),
        name="add-staff",
    ),
    path(
        "orders/extraction/<int:pk>/samples/",
        OrderExtractionSamplesListView.as_view(),
        name="order-extraction-samples",
    ),
    path(
        "orders/extraction/<int:pk>/samples/lab",
        SampleLabView.as_view(),
        name="order-extraction-samples-lab",
    ),
    path(
        "orders/extraction/<int:pk>/samples/generate-genlab-ids/",
        GenerateGenlabIDsView.as_view(),
        name="generate-genlab-ids",
    ),
    path(
        "orders/samples/update/internal-note/",
        UpdateInternalNote.as_view(),
        name="update-internal-note",
    ),
    path(
        "samples/",
        SamplesListView.as_view(),
        name="samples-list",
    ),
    path(
        "samples/<int:pk>/",
        SampleDetailView.as_view(),
        name="samples-detail",
    ),
    path(
        "orders/equipment/<int:pk>/",
        EquipmentOrderDetailView.as_view(),
        name="order-equipment-detail",
    ),
    path(
        "order/mark-as-seen/<int:pk>/",
        MarkAsSeenView.as_view(),
        name="mark-as-seen",
    ),
    path(
        "orders/extraction/<int:pk>/",
        ExtractionOrderDetailView.as_view(),
        name="order-extraction-detail",
    ),
    path(
        "extraction-plates/",
        ExtractionPlateListView.as_view(),
        name="extraction-plates-list",
    ),
    path(
        "extraction-plates/create/",
        ExtractionPlateCreateView.as_view(),
        name="extraction-plates-create",
    ),
    path(
        "extraction-plates/<uuid:pk>/",
        ExtractionPlateDetailView.as_view(),
        name="extraction-plates-detail",
    ),
    path(
        "extraction-plates/<uuid:pk>/update/",
        ExtractionPlateUpdateView.as_view(),
        name="extraction-plates-update",
    ),
    path(
        "extraction-plates/<uuid:pk>/isolate/",
        ExtractionPlateIsolateActionView.as_view(),
        name="extraction-plates-isolate",
    ),
    path(
        "analysis-plates/",
        SampleMarkersView.as_view(),
        name="analysis-plates-list",
    ),
    path(
        "analysis-plates/create/",
        AnalysisPlateCreateView.as_view(),
        name="analysis-plates-create",
    ),
    path(
        "analysis-plates/<uuid:pk>/",
        AnalysisPlateDetailView.as_view(),
        name="analysis-plates-detail",
    ),
    path(
        "analysis-plates/<uuid:pk>/update/",
        AnalysisPlateUpdateView.as_view(),
        name="analysis-plates-update",
    ),
    path(
        "analysis-plates/<uuid:pk>/results/",
        AnalysisPlateUploadView.as_view(),
        name="analysis-plates-results",
    ),
    path(
        "analysis-plates/<uuid:pk>/instrument-file/",
        AnalysisPlateInstrumentFileView.as_view(),
        name="analysis-plates-instrument-file",
    ),
    path(
        "orders/<int:pk>/priority/",
        OrderPrioritizedAdminView.as_view(),
        name="order-priority",
    ),
    path(
        "orders/<int:pk>/assign-staff/",
        OrderAPIView.as_view(),
        name="order-assign-staff",
    ),
    path(
        "extraction-plates/<uuid:pk>/positions/",
        ExtractionPlatePositionsView.as_view(),
        name="extraction-plates-positions",
    ),
    path(
        "analysis-plates/<uuid:pk>/positions/",
        AnalysisPlatePositionsView.as_view(),
        name="analysis-plates-positions",
    ),
    # API: list sample markers for an analysis order
    path(
        "api/analysis-orders/<int:order_pk>/sample-markers/",
        AnalysisOrderSampleMarkerViewSet.as_view({"get": "list"}),
        name="api-analysis-order-sample-markers",
    ),
    # Router-based API endpoints
    path("", include(router.urls)),
]
