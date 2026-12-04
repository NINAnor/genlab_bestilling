import logging
from typing import Any

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.db import models
from django.db.models import Count, OuterRef, Prefetch, QuerySet, Subquery
from django.forms import Form
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils.timezone import now
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import DetailView, TemplateView, UpdateView
from django.views.generic.detail import SingleObjectMixin
from django_filters.views import FilterView
from django_tables2.views import SingleTableMixin

from genlab_bestilling.instrumentation import InstrumentFileGenerationError
from genlab_bestilling.models import (
    AnalysisOrder,
    AnalysisPlate,
    Area,
    EquipmentOrder,
    ExtractionOrder,
    ExtractionPlate,
    Genrequest,
    IsolationMethod,
    Marker,
    Order,
    Plate,
    Sample,
    SampleIsolationMethod,
)
from nina.models import Project
from shared.sentry import report_errors
from shared.views import ActionView, FormsetCreateView, FormsetUpdateView
from staff.mixins import (
    SafeRedirectMixin,
    annotate_priority_order,
    annotate_status_order,
)
from staff.pagination import CursorPaginatedTableMixin

from .filters import (
    AnalysisOrderFilter,
    AnalysisPlateFilter,
    EquipmentOrderFilter,
    ExtractionOrderFilter,
    ExtractionPlateFilter,
    GenrequestFilter,
    OrderSampleFilter,
    ProjectFilter,
    SampleFilter,
    SampleLabFilter,
)
from .forms import (
    AnalysisPlateForm,
    AnalysisPlateResultForm,
    ExtractionPlateForm,
    OrderStaffForm,
)
from .tables import (
    AnalysisOrderPlatesTable,
    AnalysisOrderTable,
    AnalysisPlateTable,
    EquipmentOrderTable,
    ExtractionOrderTable,
    ExtractionPlateTable,
    GenrequestOrderTable,
    GenrequestTable,
    OrderExtractionSampleTable,
    ProjectGenrequestTable,
    ProjectOrderTable,
    ProjectTable,
    SampleStatusTable,
    SampleTable,
)


class StaffMixin(LoginRequiredMixin, UserPassesTestMixin):
    def get_template_names(self) -> list[str]:
        names = super().get_template_names()  # type: ignore[misc]
        return [
            name.replace("genlab_bestilling", "staff").replace("nina", "staff")
            for name in names
        ]

    def test_func(self) -> bool:
        return self.request.user.is_superuser or self.request.user.is_genlab_staff()  # type: ignore[attr-defined]


class DashboardView(StaffMixin, TemplateView):
    template_name = "staff/dashboard.html"

    class Params:
        area = "area"

    def get_area_from_query(self) -> Area | None:
        area_id = self.request.GET.get(self.Params.area)
        if area_id:
            try:
                return Area.objects.get(pk=area_id)
            except Area.DoesNotExist:
                return None
        return None

    def get_areas(self) -> QuerySet[Area]:
        return Area.objects.all().order_by("name")

    def get_context_data(self, **kwargs) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)

        context["now"] = now()
        context["areas"] = self.get_areas()
        context["area"] = self.get_area_from_query()

        return context


class AnalysisOrderListView(
    CursorPaginatedTableMixin, StaffMixin, SingleTableMixin, FilterView
):
    model = AnalysisOrder
    table_class = AnalysisOrderTable
    filterset_class = AnalysisOrderFilter

    order_field_map: dict[str, tuple[str, ...]] = {
        "id": ("id",),
        "priority": ("priority_order",),
        "status": ("status_order",),
        "area": ("genrequest__area__name",),
        "description": ("genrequest__name",),
        "expected_delivery_date": ("expected_delivery_date",),
    }
    default_order_by = ("-priority", "status")

    def get_queryset(self) -> QuerySet[AnalysisOrder]:
        return annotate_status_order(
            annotate_priority_order(
                super()
                .get_queryset()
                .select_related(
                    "genrequest",
                    "polymorphic_ctype",
                    "genrequest__samples_owner",
                    "genrequest__project",
                    "genrequest__area",
                )
                .prefetch_related("samples__species", "responsible_staff", "markers")
                .annotate(total_samples=Count("samples"))
            )
        )


class ExtractionOrderListView(
    CursorPaginatedTableMixin, StaffMixin, SingleTableMixin, FilterView
):
    model = ExtractionOrder
    table_class = ExtractionOrderTable
    filterset_class = ExtractionOrderFilter

    order_field_map: dict[str, tuple[str, ...]] = {
        "id": ("id",),
        "priority": ("priority_order",),
        "status": ("status_order",),
        "area": ("genrequest__area__name",),
        "description": ("genrequest__name",),
        "confirmed_at": ("confirmed_at",),
    }
    default_order_by = ("-priority", "status")

    def get_queryset(self) -> QuerySet[ExtractionOrder]:
        return annotate_status_order(
            annotate_priority_order(
                super()
                .get_queryset()
                .select_related(
                    "genrequest",
                    "genrequest__samples_owner",
                    "polymorphic_ctype",
                    "genrequest__project",
                    "genrequest__area",
                )
                .prefetch_related("species", "sample_types", "responsible_staff")
                .annotate(
                    total_samples=Count("samples"),
                    total_samples_isolated=models.Count(
                        "samples", filter=models.Q(samples__is_isolated=True)
                    ),
                )
            )
        )


# class ExtractionPlateListView(StaffMixin, SingleTableMixin, FilterView):
#     model = ExtractionPlate
#     table_class = PlateTable
#     filterset_class = ExtractionPlateFilter

#     def get_queryset(self) -> QuerySet[ExtractionPlate]:
#         return (
#             super()
#             .get_queryset()
#             .select_related()
#             .prefetch_related("sample_positions")
#             .annotate(samples_count=models.Count("sample_positions"))
#         )


class EqupimentOrderListView(
    CursorPaginatedTableMixin, StaffMixin, SingleTableMixin, FilterView
):
    model = EquipmentOrder
    table_class = EquipmentOrderTable
    filterset_class = EquipmentOrderFilter

    # Only a subset of the table's columns are mapped here (the ones used by
    # the default sort, plus `name`) - clicking an unmapped column header
    # simply has no effect rather than erroring; add more entries here if
    # sorting by other columns is needed.
    order_field_map: dict[str, tuple[str, ...]] = {
        "is_urgent": ("is_urgent",),
        "last_modified_at": ("last_modified_at",),
        "created_at": ("created_at",),
        "name": ("name",),
    }
    default_order_by = ("-is_urgent", "last_modified_at", "created_at")

    def get_queryset(self) -> QuerySet[EquipmentOrder]:
        return (
            super()
            .get_queryset()
            .select_related(
                "genrequest",
                "polymorphic_ctype",
                "genrequest__samples_owner",
                "genrequest__project",
                "genrequest__area",
            )
            .prefetch_related("sample_types")
        )


class AnalysisOrderDetailView(StaffMixin, DetailView):
    model = AnalysisOrder

    def get_queryset(self) -> QuerySet[AnalysisOrder]:
        return (
            super()
            .get_queryset()
            .select_related(
                "genrequest",
                "genrequest__samples_owner",
                "genrequest__project",
                "genrequest__area",
            )
            .prefetch_related(
                "markers", "samples", "responsible_staff", "results_contacts"
            )
            .annotate(sample_count=Count("samples"))
        )

    # Retrieves extraction orders associated with the samples in the analysis order
    # with annotated sample counts to avoid N+1 queries
    def get_extraction_orders_with_sample_counts(
        self, samples: QuerySet[Sample]
    ) -> QuerySet[ExtractionOrder]:
        sample_ids = list(samples.values_list("id", flat=True))
        return (
            ExtractionOrder.objects.filter(samples__in=sample_ids)
            .distinct()
            .annotate(
                matching_sample_count=Count(
                    "samples", filter=models.Q(samples__id__in=sample_ids)
                ),
                analysis_order_count=Count("analysis_orders", distinct=True),
            )
        )

    def get_plates_for_order(self, analysis_order: AnalysisOrder) -> QuerySet:
        """Get all AnalysisPlates connected to this order via sample markers."""
        return (
            AnalysisPlate.objects.filter(positions__sample_marker__order=analysis_order)
            .distinct()
            .annotate(
                sample_count=Count(
                    "positions",
                    filter=models.Q(
                        positions__sample_marker__order=analysis_order,
                        positions__sample_marker__isnull=False,
                    ),
                )
            )
            .order_by("-analysis_date", "-created_at")
        )

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)

        analysis_order = self.object
        samples = analysis_order.samples.all()

        # Get extraction orders with annotated sample counts (single query)
        extraction_orders = list(self.get_extraction_orders_with_sample_counts(samples))

        # Build the sample counts dict from annotated values
        extraction_order_sample_counts = {
            eo: eo.matching_sample_count for eo in extraction_orders
        }

        # Check if there's exactly one extraction order with multiple analysis orders
        extraction_has_multiple = (
            len(extraction_orders) == 1
            and extraction_orders[0].analysis_order_count > 1
        )

        context["extraction_order_sample_counts"] = extraction_order_sample_counts
        context["extraction_orders"] = extraction_orders
        context["extraction_has_multiple_analysis_orders"] = extraction_has_multiple

        # Add plates table
        plates = self.get_plates_for_order(analysis_order)
        context["plates_table"] = AnalysisOrderPlatesTable(plates)

        return context


class EquipmentOrderDetailView(StaffMixin, DetailView):
    model = EquipmentOrder


class MarkAsSeenView(StaffMixin, DetailView, SafeRedirectMixin):
    model = Order

    def get_object(self) -> Order:
        return Order.objects.get(pk=self.kwargs["pk"])

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        try:
            order = self.get_object()
            order.toggle_seen()
            order.update_status()

            messages.success(request, _("Order is marked as seen"))
        except Exception as e:
            report_errors(e)
            messages.error(request, f"Error: {str(e)}")

        return redirect(self.get_next_url())

    def get_fallback_url(self) -> str:
        return self.get_object().get_absolute_staff_url()


class ExtractionOrderDetailView(StaffMixin, DetailView):
    model = ExtractionOrder

    # Prefetch species to avoid N+1 queries when accessing species in the template
    def get_queryset(self) -> QuerySet[ExtractionOrder]:
        return super().get_queryset().prefetch_related("species")

    def get_analysis_orders_for_samples(
        self, samples: QuerySet[Sample]
    ) -> QuerySet[AnalysisOrder]:
        """
        Retrieves analysis orders associated with the samples in the extraction order.
        """
        return AnalysisOrder.objects.filter(samples__in=samples).distinct()

    def analysis_has_multiple_extraction_orders(
        self, *, analysis_orders: QuerySet[AnalysisOrder]
    ) -> bool:
        """
        Checks if the analysis orders have multiple extraction orders.
        This is used to determine which type of link to show in the template.
        """
        if analysis_orders.count() != 1:
            return False

        analysis_order = analysis_orders.first()

        extraction_order_ids = analysis_order.samples.values_list(  # type: ignore[union-attr] # We have already checked for existance.
            "order_id", flat=True
        ).distinct()
        return extraction_order_ids.count() > 1

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        extraction_order = self.object
        samples = extraction_order.samples.all()
        analysis_orders = self.get_analysis_orders_for_samples(samples=samples)
        context["analysis_orders"] = analysis_orders
        context["analysis_has_multiple_extraction_orders"] = (
            self.analysis_has_multiple_extraction_orders(
                analysis_orders=analysis_orders
            )
        )
        return context


class OrderExtractionSamplesListView(
    CursorPaginatedTableMixin,
    StaffMixin,
    SingleTableMixin,
    SafeRedirectMixin,
    FilterView,
):
    """Staff extraction samples page.

    Uses cursor (keyset) pagination instead of django-tables2's built-in
    page-number pagination - see `staff.pagination.CursorPaginatedTableMixin`.
    """

    # Field used as the unique "tiebreaker" for keyset/cursor pagination
    # (see `staff.pagination`). Change this if `id` isn't suitable (e.g. a
    # different unique, non-nullable field should be used instead).
    tiebreaker_field = "id"

    # Maps a table column's `sort` alias to the actual queryset field(s)
    # used to order/seek on. Only columns listed here can be sorted by -
    # this both mirrors which columns are orderable on the table and keeps
    # the cursor "seek" filter (see `staff.pagination`) safe/predictable.
    order_field_map: dict[str, tuple[str, ...]] = {
        "id": ("id",),
        "name": ("name_as_int", "name"),
        "species": ("species_id",),
        "type": ("type_id",),
        "location": ("location_id",),
        "year": ("year",),
        "pop_id": ("pop_id",),
        "notes": ("notes",),
    }
    default_order_by = ("species", "id")

    model = Sample
    table_class = OrderExtractionSampleTable
    filterset_class = OrderSampleFilter

    class Params:
        sample_id = "sample_id"

    def get_queryset(self) -> QuerySet[Sample]:
        return (
            super()
            .get_queryset()
            .select_related("type", "location", "species", "order")
            .filter(order=self.kwargs["pk"])
            .annotate_numeric_name()
        )

    def get_context_data(self, **kwargs) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        order = ExtractionOrder.objects.get(pk=self.kwargs.get("pk"))
        context["order"] = order

        # Pre-compute counts to avoid N+1 queries in template
        total_samples = order.samples.count()
        filled_count = order.samples.filter(genlab_id__isnull=False).count()

        context["total_samples"] = total_samples
        context["filled_count"] = filled_count
        context["progress_percent"] = (
            (float(filled_count) / float(total_samples)) * 100
            if total_samples > 0
            else 0
        )
        return context

    def get_fallback_url(self) -> str:
        return reverse(
            "staff:order-extraction-samples", kwargs={"pk": self.kwargs["pk"]}
        )

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        sample_id = request.POST.get(self.Params.sample_id)
        if sample_id:
            sample = get_object_or_404(Sample, pk=sample_id)
            sample.is_prioritised = not sample.is_prioritised
            sample.save()

        if self.has_next_url():
            return HttpResponseRedirect(self.get_next_url())

        return self.get(
            request, *args, **kwargs
        )  # Re-render the view with updated data


class SamplesListView(
    CursorPaginatedTableMixin, StaffMixin, SingleTableMixin, FilterView
):
    model = Sample
    table_class = SampleTable
    filterset_class = SampleFilter

    # `sample_status` is intentionally not mapped: it has no underlying
    # queryset field/annotation to order by (see `SampleStatusMixinTable`),
    # so clicking that column header simply has no effect.
    order_field_map: dict[str, tuple[str, ...]] = {
        "id": ("id",),
        "name": ("name_as_int", "name"),
        "guid": ("guid",),
        "species": ("species_id",),
        "type": ("type_id",),
        "location": ("location_id",),
        "year": ("year",),
        "pop_id": ("pop_id",),
        "notes": ("notes",),
        "order__id": ("order__id",),
        "order__status": ("order__status",),
        "order__genrequest__project": ("order__genrequest__project",),
        "position__plate": ("position__plate",),
    }
    default_order_by = ("species", "id")

    def get_queryset(self) -> QuerySet[Sample]:
        return (
            super()
            .get_queryset()
            .select_related(
                "type",
                "location",
                "species",
                "order",
                "order__genrequest",
                "order__genrequest__project",
            )
            .prefetch_related(
                "order__responsible_staff",
                Prefetch(
                    "position__plate",
                    queryset=ExtractionPlate.objects.all(),
                ),
                Prefetch(
                    "markers",
                    queryset=Marker.objects.order_by("name")
                    .distinct()
                    .select_related("analysis_type"),
                ),
            )
            .exclude(order__status=Order.OrderStatus.DRAFT)
            .annotate_numeric_name()
        )


class SampleDetailView(StaffMixin, DetailView):
    model = Sample

    def get_queryset(self) -> QuerySet[Sample]:
        return (
            super()
            .get_queryset()
            .select_related("species", "position", "order", "type")
            .prefetch_related(
                "markers",
                "isolation_method",
            )
        )

    def get_context_data(self, **kwargs) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        referer = self.request.GET.get("from")
        if referer:
            context["url"] = referer
        else:
            # Fallback to a default page
            context["url"] = reverse("staff:samples-list")
        return context


class SampleLabView(
    CursorPaginatedTableMixin,
    StaffMixin,
    SingleTableMixin,
    SafeRedirectMixin,
    FilterView,
):
    # TODO: move away the logic, validation logic should be in a form,
    # any other logic should be in a manager/model method (FAT models, THIN views)
    # TODO: write test to assert the behavior
    MARKED = "marked"
    PLUCKED = "plucked"
    ISOLATED = "isolated"
    INVALID = "invalid"
    VALID_STATUSES = [MARKED, PLUCKED, ISOLATED, INVALID]

    template_name = "staff/sample_lab.html"
    table_class = SampleStatusTable
    filterset_class = SampleLabFilter

    # `genlab_id` is guaranteed non-null here (see `get_queryset()`'s
    # `genlab_id__isnull=False` filter), so it's safe to use as the default
    # sort for cursor/keyset pagination.
    order_field_map: dict[str, tuple[str, ...]] = {
        "id": ("id",),
        "genlab_id": ("genlab_id",),
        "marked": ("is_marked",),
        "plucked": ("is_plucked",),
        "isolated": ("is_isolated",),
        "invalid": ("is_invalid",),
        "type": ("type_id",),
    }
    default_order_by = ("genlab_id",)

    class Params:
        status = "status"
        isolation_method = "isolation_method"

    def get_order(self) -> ExtractionOrder:
        if not hasattr(self, "_order"):
            self._order = get_object_or_404(ExtractionOrder, pk=self.kwargs["pk"])
        return self._order

    def get_queryset(self) -> QuerySet[Sample]:
        print("get_queryset")
        return (
            Sample.objects.filter(order=self.get_order(), genlab_id__isnull=False)
            .select_related(
                "position",
                "position__plate",
                "type",
                "order",
            )
            .prefetch_related(
                Prefetch(
                    "isolation_method",
                    queryset=IsolationMethod.objects.order_by("name").distinct(),
                ),
            )
            .annotate(
                plate_qiagen_id=Subquery(
                    ExtractionPlate.objects.filter(
                        plate_ptr=OuterRef("position__plate")
                    ).values("qiagen_id")[:1]
                )
            )
        )

    def get_isolation_methods(self) -> QuerySet[IsolationMethod, str]:
        # Query directly instead of reusing `get_queryset()`, which has an
        # expensive `select_related`/`prefetch_related`/correlated
        # `Subquery` annotation that would otherwise run against *every*
        # sample in the order (not just the current page) on every request,
        # just to compute this distinct list of sample types.
        print("here")
        types = (
            Sample.objects.filter(order=self.get_order(), genlab_id__isnull=False)
            .values_list("type", flat=True)
            .distinct()
        )
        return (
            IsolationMethod.objects.filter(sample_types__in=types)
            .values_list("name", flat=True)
            .distinct()
        )

    def get_base_fields(self) -> list[str]:
        return self.VALID_STATUSES

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        order = self.get_order()

        # print("order")

        # Pre-compute counts to avoid N+1 queries in template
        total_samples = order.samples.count()
        isolated_count = order.samples.filter(is_isolated=True).count()

        context["progress_percent"] = (
            (float(isolated_count) / float(total_samples)) * 100
            if total_samples > 0
            else 0
        )

        context.update(
            {
                "order": order,
                "total_samples": total_samples,
                "isolated_count": isolated_count,
                "statuses": self.get_base_fields(),
                "isolation_methods": self.get_isolation_methods(),
            }
        )
        return context

    def get_fallback_url(self) -> str:
        return reverse(
            "staff:order-extraction-samples-lab", kwargs={"pk": self.get_order().pk}
        )

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        # TODO: use a form instead of manual extraction
        status_name = request.POST.get(self.Params.status)
        selected_ids = request.POST.getlist(f"checked-{self.get_order().pk}")
        isolation_method = request.POST.get(self.Params.isolation_method)

        replicate = request.POST.get("replicate")
        plate_id = request.POST.get("plate_id")

        if not selected_ids:
            messages.error(request, "No samples selected.")
            return HttpResponseRedirect(self.get_next_url())

        if replicate and len(selected_ids) > 1:
            messages.error(request, "Select a single sample")
            return HttpResponseRedirect(self.get_next_url())

        order = self.get_order()

        # Get the selected samples
        samples = Sample.objects.filter(id__in=selected_ids).order_by("genlab_id")

        if status_name:
            self.assign_status_to_samples(samples, status_name, request)
            if status_name in [self.ISOLATED, self.INVALID]:
                # Cannot use "samples" here
                # because we need to check all samples in the order
                order.update_status()

        if isolation_method:
            self.update_isolation_methods(samples, isolation_method, request)

        if replicate:
            first_sample = samples.first()
            if first_sample:
                first_sample.replicate(int(replicate))

        if plate_id:
            plate = get_object_or_404(ExtractionPlate, pk=plate_id)
            try:
                sample_list = list(
                    samples.filter(
                        is_marked=True,
                        is_invalid=False,
                        position__isnull=True,
                    )
                )
                plate.populate(sample_list)
                if len(sample_list) > 0:
                    messages.success(
                        request,
                        f"Populated {len(sample_list)} samples in the plate {plate}.",
                    )
                else:
                    messages.warning(
                        request,
                        "Only marked and not invalid samples can be populated, no samples were added.",  # noqa: E501
                    )
            except Plate.NotEnoughPositions:
                messages.error(request, "Not enough empty positions in the plate.")
                return HttpResponseRedirect(self.get_next_url())
            except ExtractionPlate.SampleNotAllowed as exc:
                messages.error(request, str(exc))
                return HttpResponseRedirect(self.get_next_url())

        return HttpResponseRedirect(self.get_next_url())

    def statuses_with_lower_or_equal_priority(self, status_name: str) -> list[str]:
        if status_name != "invalid":
            index = self.VALID_STATUSES.index(status_name)
            return self.VALID_STATUSES[: index + 1]
        return [status_name]

    def assign_status_to_samples(
        self,
        samples: QuerySet,
        status_name: str,
        request: HttpRequest,
    ) -> None:
        if status_name not in self.VALID_STATUSES:
            messages.error(request, f"Status '{status_name}' is not valid.")
            return

        statuses_to_turn_on = self.statuses_with_lower_or_equal_priority(status_name)
        field_name = f"is_{status_name}"

        samples_to_turn_off_ids = list(
            samples.filter(**{field_name: True}).values_list("id", flat=True)
        )
        samples_to_turn_on_ids = list(
            samples.filter(**{field_name: False}).values_list("id", flat=True)
        )

        turn_off_updates: dict[str, Any] = {field_name: False}
        if status_name == self.ISOLATED:
            turn_off_updates["isolated_at"] = None
        Sample.objects.filter(id__in=samples_to_turn_off_ids).update(**turn_off_updates)

        update_dict: dict[str, Any] = {
            f"is_{status}": True for status in statuses_to_turn_on
        }
        if status_name == self.ISOLATED:
            update_dict["isolated_at"] = now()
        Sample.objects.filter(id__in=samples_to_turn_on_ids).update(**update_dict)

        messages.success(request, "Samples updated successfully")

    # Checks if all samples in the order are isolated
    # If they are, it updates the order status to completed
    def check_all_isolated(self, samples: QuerySet) -> None:
        if not samples.exclude(is_invalid=True).filter(is_isolated=False).exists():
            self.get_order().to_completed()
            messages.success(
                self.request,
                "All samples are isolated. The order status is updated to completed.",
            )
        elif self.get_order().status == Order.OrderStatus.COMPLETED:
            self.get_order().to_processing()
            messages.success(
                self.request,
                "Not all samples are isolated. The order status is updated to processing.",  # noqa: E501
            )

    def update_isolation_methods(
        self, samples: QuerySet, isolation_method: str, request: HttpRequest
    ) -> None:
        selected_isolation_method = IsolationMethod.objects.filter(
            name=isolation_method
        ).first()

        if selected_isolation_method is None:
            messages.error(
                request,
                f"Isolation method '{isolation_method}' not found.",
            )
            return

        for sample in samples:
            # Remove any existing methods for this sample
            SampleIsolationMethod.objects.filter(sample=sample).delete()

            # Add the new one
            SampleIsolationMethod.objects.create(
                sample=sample, isolation_method=selected_isolation_method
            )
        messages.success(
            request,
            f"{samples.count()} samples updated with isolation method '{isolation_method}'.",  # noqa: E501
        )


class UpdateInternalNote(StaffMixin, ActionView):
    class Params:
        sample_id = "sample_id"
        field_name = "field_name"
        field_value = "field_value"

    def post(self, request: HttpRequest, *args, **kwargs) -> JsonResponse:
        sample_id = request.POST.get(self.Params.sample_id)
        field_name = request.POST.get(self.Params.field_name)
        field_value = request.POST.get(self.Params.field_value)

        if not sample_id or not field_name or field_value is None:
            return JsonResponse({"error": "Invalid input"}, status=400)

        try:
            sample = Sample.objects.get(id=sample_id)

            if field_name == "internal_note-input":
                sample.internal_note = field_value
                sample.save()

            return JsonResponse({"success": True})
        except Sample.DoesNotExist:
            return JsonResponse({"error": "Sample not found"}, status=404)


class StaffEditView(StaffMixin, SingleObjectMixin, TemplateView):
    form_class = OrderStaffForm
    template_name = "staff/order_staff_edit.html"

    def get_queryset(self) -> QuerySet[Order] | QuerySet[Genrequest]:
        model_type = self._get_model_type()
        if model_type == "genrequest":
            return Genrequest.objects.all()
        return Order.objects.all()

    def _get_model_type(self) -> str:
        """Returns model type based on request data."""
        return self.kwargs["model_type"]

    def get(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        self.object = self.get_object()
        return super().get(request, *args, **kwargs)

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        self.object = self.get_object()
        form = self.form_class(request.POST, order=self.object)

        if form.is_valid():
            responsible_staff = form.cleaned_data.get("responsible_staff", [])
            self.object.responsible_staff.set(responsible_staff)

            messages.add_message(
                request,
                messages.SUCCESS,
                "Staff assignment updated successfully",
            )
            model_type = self._get_model_type()
            return HttpResponseRedirect(self.get_success_url(model_type))

        return self.render_to_response(self.get_context_data(form=form))

    def get_context_data(self, **kwargs) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        context["object"] = self.object
        context["form"] = self.form_class(order=self.object)
        context["model_type"] = self._get_model_type()

        return context

    def get_success_url(self, model_type: str | None) -> str:
        if model_type == "genrequest":
            return reverse(
                "genrequest-detail",
                kwargs={"pk": self.object.id},
            )

        return reverse_lazy(
            f"staff:order-{model_type}-detail",
            kwargs={"pk": self.object.pk},
        )


class OrderToDraftActionView(SingleObjectMixin, ActionView):
    model = Order

    def get_queryset(self) -> QuerySet[Order]:
        return super().get_queryset()

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        self.object: Order = self.get_object()
        return super().post(request, *args, **kwargs)

    def form_valid(self, form: Form) -> HttpResponse:
        try:
            # TODO: check state transition
            self.object.to_draft()
            messages.add_message(
                self.request,
                messages.SUCCESS,
                _("The order was converted back to a draft"),
            )
        except Exception as e:
            report_errors(e)
            messages.add_message(
                self.request,
                messages.ERROR,
                f"Error: {str(e)}",
            )

        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse_lazy(f"staff:order-{self.object.get_type()}-list")

    def form_invalid(self, form: Form) -> HttpResponse:
        return HttpResponseRedirect(self.get_success_url())


class OrderToNextStatusActionView(SingleObjectMixin, ActionView):
    model = Order

    def get_queryset(self) -> QuerySet[Order]:
        return Order.objects.all()

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        self.object = self.get_object()
        return super().post(request, *args, **kwargs)

    def form_valid(self, form: Form) -> HttpResponse:
        try:
            # TODO: check state transition
            self.object.to_next_status()
            messages.add_message(
                self.request,
                messages.SUCCESS,
                _(f"The order status changed to {self.object.get_status_display()}"),
            )
        except Exception as e:
            report_errors(e)
            messages.add_message(
                self.request,
                messages.ERROR,
                f"Error: {str(e)}",
            )

        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse_lazy(
            f"staff:order-{self.object.get_type()}-detail",
            kwargs={"pk": self.object.pk},
        )

    def form_invalid(self, form: Form) -> HttpResponse:
        return HttpResponseRedirect(self.get_success_url())


class GenerateGenlabIDsView(SingleObjectMixin, StaffMixin, SafeRedirectMixin):
    model = ExtractionOrder

    def get_object(self) -> ExtractionOrder:
        return ExtractionOrder.objects.get(pk=self.kwargs["pk"])

    def get_fallback_url(self) -> str:
        return reverse_lazy(
            "staff:order-extraction-samples", kwargs={"pk": self.object.pk}
        )

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        self.object = self.get_object()

        # getlist automatically reads the values in the order presented in the table
        selected_ids = request.POST.getlist("checked")

        if not selected_ids:
            messages.error(request, "No samples were selected.")
            return HttpResponseRedirect(self.get_next_url())

        if not self.object.confirmed_at:
            messages.error(
                request, "Order needs to be confirmed before generating genlab IDs"
            )
            return HttpResponseRedirect(self.get_next_url())

        try:
            self.object.order_selected_checked(selected_samples=selected_ids)
            messages.add_message(
                request,
                messages.SUCCESS,
                _(f"Genlab IDs generated for {len(selected_ids)} samples."),
            )
        except Exception as e:
            report_errors(e)
            messages.add_message(
                request,
                messages.ERROR,
                f"Error: {str(e)}",
            )

        return HttpResponseRedirect(self.get_next_url())


class ProjectListView(
    CursorPaginatedTableMixin, StaffMixin, SingleTableMixin, FilterView
):
    model = Project
    table_class = ProjectTable
    filterset_class = ProjectFilter

    # `Project`'s primary key is `number` (a `CharField`), not `id`.
    tiebreaker_field = "number"
    # `toggle_active` is intentionally not mapped: it's an actions column
    # with no underlying orderable field.
    order_field_map: dict[str, tuple[str, ...]] = {
        "number": ("number",),
        "name": ("name",),
        "verified_at": ("verified_at",),
    }
    default_order_by = ("number",)


class ProjectDetailView(StaffMixin, DetailView):
    model = Project

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        ctx = super().get_context_data(**kwargs)

        # Get genetic projects (genrequests) for this project
        genrequests = (
            Genrequest.objects.filter(project=self.object)
            .select_related("area", "project")
            .prefetch_related("species", "sample_types")
        )
        ctx["genrequests_table"] = ProjectGenrequestTable(data=genrequests)

        # Get orders for all genetic projects under this project
        orders = (
            Order.objects.filter(genrequest__project=self.object)
            .select_related(
                "genrequest",
                "genrequest__area",
                "genrequest__project",
                "polymorphic_ctype",
            )
            .prefetch_related("responsible_staff")
            .annotate(
                total_samples=Subquery(
                    Sample.objects.filter(order_id=OuterRef("pk"))
                    .values("order_id")
                    .annotate(cnt=Count("id"))
                    .values("cnt")[:1]
                )
            )
            .order_by("-created_at")
        )
        ctx["orders_table"] = ProjectOrderTable(data=orders)

        return ctx


class GenrequestListView(
    CursorPaginatedTableMixin, StaffMixin, SingleTableMixin, FilterView
):
    """Staff-only, unrestricted list of all genetic projects (genrequests).

    Unlike the customer-facing `genrequest-list` view, this view does not
    scope results by ownership/organization membership: any staff user
    (`StaffMixin`) can see every genetic project.
    """

    model = Genrequest
    table_class = GenrequestTable
    filterset_class = GenrequestFilter

    order_field_map: dict[str, tuple[str, ...]] = {
        "id": ("id",),
        "name": ("name",),
        "project": ("project_id",),
        "area": ("area_id",),
        "expected_total_samples": ("expected_total_samples",),
        "expected_samples_delivery_date": ("expected_samples_delivery_date",),
        "expected_analysis_delivery_date": ("expected_analysis_delivery_date",),
        "created_at": ("created_at",),
    }
    default_order_by = ("-created_at",)

    def get_queryset(self) -> QuerySet[Genrequest]:
        return (
            super()
            .get_queryset()
            .select_related("area", "project")
            .prefetch_related("species", "sample_types")
        )


class GenrequestDetailView(StaffMixin, DetailView):
    """Staff-only, unrestricted detail page for a genetic project.

    Unlike the customer-facing `genrequest-detail` view, access here is not
    scoped by `filter_allowed(user)` ownership/organization membership: any
    staff user (`StaffMixin`) can view any genetic project. This is the fix
    for the reported bug where staff got page-not-found on genrequests they
    didn't own.
    """

    model = Genrequest

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        ctx = super().get_context_data(**kwargs)

        orders = (
            Order.objects.filter(genrequest=self.object)
            .select_related("polymorphic_ctype")
            .prefetch_related("responsible_staff")
            .annotate(
                total_samples=Subquery(
                    Sample.objects.filter(order_id=OuterRef("pk"))
                    .values("order_id")
                    .annotate(cnt=Count("id"))
                    .values("cnt")[:1]
                )
            )
            .order_by("-created_at")
        )
        ctx["orders_table"] = GenrequestOrderTable(data=orders)

        return ctx


class ProjectValidateActionView(SingleObjectMixin, SafeRedirectMixin, ActionView):
    model = Project

    def get_queryset(self) -> QuerySet[Project]:
        return super().get_queryset().filter(verified_at=None)

    def form_valid(self, form: Form) -> HttpResponse:
        self.object = self.get_object()
        self.object.verified_at = now()
        self.object.save()
        messages.add_message(
            self.request,
            messages.SUCCESS,
            _("The project is verified"),
        )

        return super().form_valid(form)

    def get_success_url(self) -> str:
        return self.get_next_url()

    def get_fallback_url(self) -> str:
        return self.request.GET.get("next", reverse("staff:projects-list"))

    def form_invalid(self, form: Form) -> HttpResponse:
        return HttpResponseRedirect(self.get_next_url())


class ProjectArchiveActionView(SingleObjectMixin, ActionView):
    model = Project

    def get_queryset(self) -> QuerySet[Project]:
        return Project.objects.all()

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        self.object = self.get_object()
        return super().post(request, *args, **kwargs)

    def form_valid(self, form: Form) -> HttpResponse:
        # Toggle the active state of the project
        self.object.active = not self.object.active
        self.object.save()
        status = _("activated") if self.object.active else _("archived")
        messages.add_message(
            self.request,
            messages.SUCCESS,
            _(f"The project is {status}"),
        )
        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse("staff:projects-list")

    def form_invalid(self, form: Form) -> HttpResponse:
        return HttpResponseRedirect(self.get_success_url())


class OrderPrioritizedAdminView(StaffMixin, SafeRedirectMixin, ActionView):
    def get_fallback_url(self) -> str:
        return reverse("staff:dashboard")

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        pk = kwargs.get("pk")
        order = Order.objects.get(pk=pk)
        order.toggle_prioritized()

        return redirect(self.get_next_url())


# ExtractionPlate Views


class ExtractionPlateListView(
    CursorPaginatedTableMixin, StaffMixin, SingleTableMixin, FilterView
):
    model = ExtractionPlate
    table_class = ExtractionPlateTable
    filterset_class = ExtractionPlateFilter
    context_object_name = "extraction_plates"

    order_field_map: dict[str, tuple[str, ...]] = {
        "id": ("id",),
        "qiagen_id": ("qiagen_id",),
        "created_at": ("created_at",),
        "year": ("positions__sample_raw__year",),
    }
    default_order_by = ("-created_at",)

    def get_queryset(self) -> QuerySet[ExtractionPlate]:
        # Deliberately unannotated: this queryset is what `ExtractionPlateFilter`
        # filters against. Each `positions__sample_raw__*` field is applied by
        # django-filter as its own separate `.filter()` call, so each adds its
        # own JOIN on the `positions`/`sample_raw` relation. See
        # `get_table_data()` for why annotations must not be attached here.
        return ExtractionPlate.objects.select_related()

    def get_table_data(self) -> QuerySet[ExtractionPlate]:
        """Annotate only the already-filtered plates, not the filterable queryset.

        `with_sample_species()` and `with_position_counts()` both force a
        `GROUP BY plate.id` (via `ArrayAgg`/`Count`/`Subquery`). If those
        annotations shared the `positions`/`sample_raw` relation with the
        filterset's per-field `.filter()` calls (as they did when attached in
        `get_queryset()`), combining two or more `positions__sample_raw__*`
        filters multiplied matching rows before the `GROUP BY` - inflating
        counts for fan-out-prone annotations and, even once a given
        annotation is fan-out-safe, still slowing the query down enough to
        time out at real data volumes (multiple joins stacked on top of each
        other). Resolving the matching plate PKs first via `self.object_list`
        (populated by `FilterView` from the plain queryset above) and
        re-querying from a clean `ExtractionPlate` queryset guarantees the
        annotation joins never combine with filter joins, regardless of how
        many filter fields are active at once.

        Kept for `SingleTableMixin`'s own contract (and any other code path
        that may call it directly); the cursor-paginated flow itself goes
        through `get_pagination_queryset()`/`get_page_data()` below so these
        expensive annotations only run for the rows on the current page
        instead of every matching plate.
        """
        matching_ids = self.object_list.values("pk")
        return (
            ExtractionPlate.objects.filter(pk__in=matching_ids)
            .select_related()
            .with_sample_species()
            .with_position_counts()
        )

    def get_pagination_queryset(self) -> QuerySet[ExtractionPlate]:
        """Lean queryset for ordering/seeking only.

        No joins/`GROUP BY`, so ordering and seeking stays cheap regardless
        of total plate/position/sample volume. The expensive
        `with_sample_species()`/`with_position_counts()` annotations are
        deferred to `get_page_data()`, run only for the current page's rows.
        """
        matching_ids = self.object_list.values("pk")
        return ExtractionPlate.objects.filter(pk__in=matching_ids).only(
            "id", "created_at", "qiagen_id"
        )

    def get_page_data(self, rows: list[ExtractionPlate]) -> list[ExtractionPlate]:
        pks = [row.pk for row in rows]
        annotated = {
            obj.pk: obj
            for obj in ExtractionPlate.objects.filter(pk__in=pks)
            .select_related()
            .with_sample_species()
            .with_position_counts()
        }
        return [annotated[pk] for pk in pks if pk in annotated]


class ExtractionPlateDetailView(StaffMixin, DetailView):
    model = ExtractionPlate
    context_object_name = "plate"

    def get_queryset(self) -> QuerySet[ExtractionPlate]:
        return ExtractionPlate.objects.prefetch_related(
            "positions__sample_raw__species",
            "positions__sample_raw__type",
            "positions__sample_raw__location",
        )


class ExtractionPlateCreateView(StaffMixin, FormsetCreateView):
    model = ExtractionPlate
    form_class = ExtractionPlateForm

    def get_success_url(self) -> str:
        messages.success(
            self.request,
            f"Extraction plate #{self.object.qiagen_id} created successfully.",  # type: ignore[union-attr]
        )
        return reverse("staff:extraction-plates-detail", kwargs={"pk": self.object.pk})  # type: ignore[union-attr]


class ExtractionPlateUpdateView(StaffMixin, FormsetUpdateView):
    model = ExtractionPlate
    form_class = ExtractionPlateForm
    context_object_name = "plate"

    def get_success_url(self) -> str:
        messages.success(
            self.request,
            f"Extraction plate #{self.object.qiagen_id} updated successfully.",
        )
        return reverse("staff:extraction-plates-detail", kwargs={"pk": self.object.pk})


# AnalysisPlate Views


class AnalysisPlateListView(StaffMixin, SingleTableMixin, FilterView):
    model = AnalysisPlate
    table_class = AnalysisPlateTable
    filterset_class = AnalysisPlateFilter
    context_object_name = "analysis_plates"
    paginate_by = 25

    def get_queryset(self) -> QuerySet[AnalysisPlate]:
        return (
            AnalysisPlate.objects.select_related()
            .prefetch_related("positions__sample_marker")
            .order_by("-created_at")
        )


class AnalysisPlateDetailView(StaffMixin, DetailView):
    model = AnalysisPlate
    context_object_name = "plate"

    def get_queryset(self) -> QuerySet[AnalysisPlate]:
        return AnalysisPlate.objects.prefetch_related(
            "positions__sample_marker__sample__species",
            "positions__sample_marker__sample__type",
            "positions__sample_marker__marker",
            "positions__sample_marker__marker__analysis_type",
            "positions__sample_marker__order",
        )


class AnalysisPlateCreateView(StaffMixin, FormsetCreateView):
    model = AnalysisPlate
    form_class = AnalysisPlateForm

    def get_success_url(self) -> str:
        messages.success(
            self.request,
            "Analysis plate created successfully.",
        )
        return reverse("staff:analysis-plates-detail", kwargs={"pk": self.object.pk})  # type: ignore[union-attr]

    def get_context_data(self, **kwargs) -> dict[str, Any]:
        ctx = super().get_context_data(**kwargs)
        ctx["formset"] = True
        return ctx


class AnalysisPlateUpdateView(StaffMixin, FormsetUpdateView):
    model = AnalysisPlate
    form_class = AnalysisPlateForm
    context_object_name = "plate"

    def get_context_data(self, **kwargs) -> dict[str, Any]:
        ctx = super().get_context_data(**kwargs)
        ctx["formset"] = True
        return ctx

    def get_success_url(self) -> str:
        messages.success(
            self.request,
            "Analysis plate updated successfully.",
        )
        return reverse("staff:analysis-plates-detail", kwargs={"pk": self.object.pk})


class AnalysisPlateUploadView(StaffMixin, UpdateView):
    model = AnalysisPlate
    form_class = AnalysisPlateResultForm
    context_object_name = "plate"

    def get_context_data(self, **kwargs) -> dict[str, Any]:
        ctx = super().get_context_data(**kwargs)
        ctx["formset"] = False
        return ctx

    def get_success_url(self) -> str:
        messages.success(
            self.request,
            "Analysis plate updated successfully.",
        )
        return reverse("staff:analysis-plates-detail", kwargs={"pk": self.object.pk})


class AnalysisPlateInstrumentFileView(StaffMixin, View):
    def post(self, request: HttpRequest, pk: str) -> HttpResponse:
        plate = get_object_or_404(AnalysisPlate, pk=pk)
        detail_url = reverse("staff:analysis-plates-detail", kwargs={"pk": plate.pk})
        try:
            plate.generate_instrument_file()
        except InstrumentFileGenerationError as error:
            messages.error(request, str(error))
        except Exception:
            logging.getLogger(__name__).exception(
                "Could not generate instrument file for analysis plate %s", plate.pk
            )
            messages.error(
                request,
                "Instrument file could not be saved; the previous file was kept.",
            )
        else:
            messages.success(request, "Instrument file generated successfully.")
        return redirect(detail_url)


class PlatePositionsView(StaffMixin, DetailView):
    template_name = "staff/plate_positions_frontend.html"

    plate_type = "extraction"  # default, overridden by subclasses

    def get_plate_label(self) -> str:
        return str(self.object.pk)

    def get_context_data(self, **kwargs) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        context["frontend_args"] = {
            "plate_id": str(self.object.pk),
            "plate_type": self.plate_type,
            "plate_label": self.get_plate_label(),
            "csrf": get_token(self.request),
        }
        return context


class ExtractionPlatePositionsView(PlatePositionsView):
    model = ExtractionPlate
    plate_type = "extraction"

    def get_plate_label(self) -> str:
        return str(self.object.qiagen_id)


class AnalysisPlatePositionsView(PlatePositionsView):
    model = AnalysisPlate
    plate_type = "analysis"

    def get_plate_label(self) -> str:
        return self.object.name or str(self.object.pk)


class SampleMarkersView(StaffMixin, TemplateView):
    """Staff view for browsing all sample markers (React frontend)."""

    template_name = "staff/sample_markers.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        frontend_args = {
            "csrf": get_token(self.request),
        }
        # Support pre-setting the order filter via query string
        order_id = self.request.GET.get("order")
        if order_id:
            try:
                order = AnalysisOrder.objects.get(pk=order_id)
                frontend_args["order_id"] = order.pk
                frontend_args["order_label"] = str(order)
                frontend_args["order_status"] = order.status
                frontend_args["order_status_label"] = order.get_status_display()
            except AnalysisOrder.DoesNotExist:
                pass
        context["frontend_args"] = frontend_args
        return context


class ExtractionPlateIsolateActionView(SingleObjectMixin, ActionView):
    model = ExtractionPlate

    def get_queryset(self) -> QuerySet[Order]:
        return super().get_queryset()

    def post(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        self.object: Order = self.get_object()
        return super().post(request, *args, **kwargs)

    def form_valid(self, form: Form) -> HttpResponse:
        from genlab_bestilling.tasks import isolate_all_samples  # noqa: PLC0415

        try:
            isolate_all_samples.enqueue(plate_id=str(self.object.pk))
            messages.add_message(
                self.request,
                messages.SUCCESS,
                _(
                    "The plate is set as isolated, and all the samples in this "
                    "plate will be updated."
                    " This operation is run in queue and it might take time."
                ),
            )
        except Exception as e:
            report_errors(e)
            messages.add_message(
                self.request,
                messages.ERROR,
                f"Error: {str(e)}",
            )

        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse_lazy(
            "staff:extraction-plates-detail", kwargs={"pk": self.object.pk}
        )

    def form_invalid(self, form: Form) -> HttpResponse:
        return HttpResponseRedirect(self.get_success_url())
