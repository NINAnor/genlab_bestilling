import uuid
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any, Self

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models, transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django_lifecycle import (
    AFTER_CREATE,
    AFTER_UPDATE,
    LifecycleModelMixin,
    hook,
)
from django_lifecycle.conditions import (
    WhenFieldHasChanged,
    WhenFieldValueChangesTo,
)
from polymorphic.models import PolymorphicModel
from rest_framework.exceptions import ValidationError
from sequencefield.constraints import IntSequenceConstraint
from sequencefield.fields import IntegerSequenceField
from taggit.managers import TaggableManager

from shared.db import assert_is_in_atomic_block
from shared.mixins import AdminUrlsMixin

from . import managers
from .instrumentation import (
    GeneratedFile,
    InstrumentFileGenerationError,
    InstrumentFileGenerator,
    resolve_generator,
    save_instrument_file,
)
from .libs.bird_id import bird_id
from .libs.miljodna_id import miljodna_id

an = "genlab_bestilling"  # Short alias for app name.


class Organization(AdminUrlsMixin, models.Model):
    # TODO: unique name
    name = models.CharField(max_length=255)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Area(AdminUrlsMixin, models.Model):
    name = models.CharField(max_length=255)
    location_mandatory = models.BooleanField(default=False)
    is_hidden = models.BooleanField(
        default=False,
        help_text="Hidden areas are excluded from forms and filters.",
        null=True,
    )

    all_objects = models.Manager()
    objects = managers.VisibleManager()

    class Meta:
        ordering = ["name"]
        base_manager_name = "all_objects"

    # TODO: unique name
    def __str__(self) -> str:
        return self.name


class PositiveControl(AdminUrlsMixin, models.Model):
    """Positive control types used for reserved positions on analysis plates."""

    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Marker(AdminUrlsMixin, models.Model):
    class QXManagerChannel(models.TextChoices):
        FAM = "FAM", "FAM"
        HEX = "HEX", "HEX"
        VIC = "VIC", "VIC"
        NED = "NED", "NED"
        PET = "PET", "PET"
        SYBR = "SYBR", "SYBR"

    name = models.CharField(primary_key=True)
    analysis_type = models.ForeignKey(f"{an}.AnalysisType", on_delete=models.DO_NOTHING)
    qx_manager_channel = models.CharField(
        max_length=4,
        choices=QXManagerChannel.choices,
        blank=True,
        default="",
        help_text="Fluorophore used by the QX Manager instrument file generator.",
    )

    # PCR / Protocol fields
    primer_pair_name = models.CharField(max_length=255, null=True, blank=True)
    probe_name = models.CharField(max_length=255, null=True, blank=True)
    primer_sequences = models.TextField(null=True, blank=True)
    sop = models.TextField(
        null=True, blank=True, verbose_name="SOP (Standard Operating Procedure)"
    )
    primer_concentration_um = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name="Primer concentration (µM)",
    )
    probe_concentration_um = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name="Probe concentration (µM)",
    )
    master_mix = models.CharField(max_length=255, null=True, blank=True)
    pcr_program = models.TextField(null=True, blank=True, verbose_name="PCR program")
    total_volume_ul = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Total volume (µL)",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.analysis_type})"


class Species(AdminUrlsMixin, models.Model):
    name = models.CharField(max_length=255)
    area = models.ForeignKey(f"{an}.Area", on_delete=models.CASCADE)
    markers = models.ManyToManyField(f"{an}.Marker", related_name="species")
    location_type = models.ForeignKey(
        f"{an}.LocationType",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="species",
    )
    code = models.CharField(null=True, blank=True)
    is_hidden = models.BooleanField(
        default=False,
        help_text="Hidden species are excluded from forms and filters.",
        null=True,
    )

    all_objects = models.Manager()
    objects = managers.VisibleManager()

    class Meta:
        verbose_name_plural = "Species"
        ordering = ["name"]
        base_manager_name = "all_objects"
        constraints = [
            models.UniqueConstraint(name="unique species code", fields=["code"])
        ]

    def __str__(self) -> str:
        return self.name


class SampleType(AdminUrlsMixin, models.Model):
    name = models.CharField(max_length=255, null=True, blank=True)
    areas = models.ManyToManyField(f"{an}.Area", blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name or ""

    @property
    def konciv_id(self) -> str:
        return f"ST_{self.id}"

    @property
    def konciv_type(self) -> str:
        return "SAMPLE_TYPE"


class AnalysisType(AdminUrlsMixin, models.Model):
    name = models.CharField(max_length=255, null=True, blank=True)
    instrument_file_generator = models.CharField(
        max_length=100,
        blank=True,
        default="",
        validators=[
            RegexValidator(
                regex=r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$",
                message="Enter a relative dotted module path.",
            )
        ],
        help_text=(
            "Source-controlled generator module relative to "
            "genlab_bestilling.instrumentation."
        ),
    )

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name or ""

    def get_instrument_file_generator(self) -> InstrumentFileGenerator:
        if not self.instrument_file_generator:
            msg = f"No instrument file generator is configured for {self.name!r}."
            raise InstrumentFileGenerationError(msg)
        return resolve_generator(self.instrument_file_generator)

    @property
    def konciv_id(self) -> str:
        return f"AT_{self.id}"

    @property
    def konciv_type(self) -> str:
        return "ANALYSIS_TYPE"


class LocationType(AdminUrlsMixin, models.Model):
    name = models.CharField(max_length=250)

    def __str__(self) -> str:
        return self.name


class Location(AdminUrlsMixin, models.Model):
    name = models.CharField(max_length=250)
    external_id = models.CharField(
        max_length=250,
        null=True,
        blank=True,
        unique=True,
    )
    types = models.ManyToManyField(
        f"{an}.LocationType",
        blank=True,
    )
    river_id = models.CharField(
        max_length=250,
        null=True,
        blank=True,
        unique=True,
        help_text="Unique river ID. If the id is taken, a dotted suffix can be utilised. This could be useful for sub locations within the main river. For example, if the main river ID is '1234', a sub location can be '1234.2'.",  # noqa: E501
    )
    code = models.CharField(max_length=20, null=True, blank=True)
    fylke = models.CharField(null=True, blank=True)
    comment = models.TextField(
        null=False,
        blank=True,
        default="",
        help_text="This field can be used to store additional information about the location, such as the species in focus or other relevant details.",  # noqa: E501
    )

    def __str__(self):
        if self.river_id:
            return f"{self.river_id} {self.name}"

        return self.name


class Genrequest(AdminUrlsMixin, models.Model):  # type: ignore[django-manager-missing]
    """
    A GenLab genrequest, multiple GenLab requests can have the same NINA project number
    """

    name = models.CharField(
        max_length=255, null=True, blank=True, verbose_name="Description"
    )
    project = models.ForeignKey(
        "nina.Project",
        on_delete=models.PROTECT,
        verbose_name="UBW Project Name",
        help_text="Choose the UBW NINA Project for billing",
    )
    samples_owner = models.ForeignKey(
        f"{an}.Organization",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
    )
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="genrequests_created",
    )
    area = models.ForeignKey(f"{an}.Area", on_delete=models.PROTECT)
    expected_samples_delivery_date = models.DateField(
        help_text="When you plan to start delivering the samples"
    )
    expected_analysis_delivery_date = models.DateField(
        help_text="When you need to get the results"
    )
    expected_total_samples = models.IntegerField(
        null=True,
        blank=True,
        help_text="This helps the Lab estimating the workload, "
        "provide how many samples you're going to deliver",
    )
    species = models.ManyToManyField(
        f"{an}.Species", blank=True, related_name="genrequests"
    )
    sample_types = models.ManyToManyField(
        f"{an}.SampleType",
        blank=True,
        help_text="samples you plan to deliver, you can choose more than one. "
        "ONLY sample types selected here will be available later",
    )
    responsible_staff = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name="responsible_genrequest",
        verbose_name="Responsible staff",
        help_text="Staff members responsible for this order",
        blank=True,
    )
    markers = models.ManyToManyField(f"{an}.Marker", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_modified_at = models.DateTimeField(auto_now=True)
    is_archived = models.BooleanField(
        default=False,
        help_text="Archive the genetic project to hide it from the default list view",
    )

    objects = managers.GenrequestQuerySet.as_manager()
    tags = TaggableManager(blank=True)

    class Meta:
        verbose_name = "Genetic Project"

    def __str__(self):
        return f"#GEN_{self.id} ({self.project})"

    def get_absolute_url(self) -> str:
        return reverse(
            "genrequest-detail",
            kwargs={"pk": self.pk},
        )

    def get_admin_orders_url(self) -> str:
        return f"{Order.get_admin_changelist_url()}?genrequest={self.id}"

    def display_id(self) -> str:
        return f"#GEN_{self.id}"

    def get_type(self) -> str:
        return "genrequest"

    @property
    def short_timeframe(self) -> bool:
        return (
            self.expected_analysis_delivery_date - self.expected_samples_delivery_date
        ) < timedelta(days=30)

    def toggle_archived(self) -> None:
        """Toggle the archived status of the genetic project."""
        self.is_archived = not self.is_archived
        self.save(update_fields=["is_archived"])


class Order(AdminUrlsMixin, LifecycleModelMixin, PolymorphicModel):
    class CannotConfirm(ValidationError):
        pass

    class OrderStatus(models.TextChoices):
        # DRAFT: External researcher has created the order, and is currently working on it before having it delivered for processing.  # noqa: E501
        DRAFT = "draft", _("Draft")
        # DELIVERED: Order has been delivered from researcher to the NINA staff.
        # NOTE: # The old value `confirmed` was preserved during a name change to avoid migration issues. The primary goal is to have a more descriptive name for staff users in the GUI.  # noqa: E501
        DELIVERED = "confirmed", _("Delivered")
        # PROCESSING: NINA staff has begun processing the order.
        PROCESSING = "processing", _("Processing")
        # COMPLETED: Order has been completed, and results are available.
        COMPLETED = "completed", _("Completed")

    class OrderPriority:
        URGENT = 3
        PRIORITIZED = 2
        NORMAL = 1

    STATUS_ORDER = (
        OrderStatus.DRAFT,
        OrderStatus.DELIVERED,
        OrderStatus.PROCESSING,
        OrderStatus.COMPLETED,
    )

    name = models.CharField(null=True, blank=True)
    genrequest = models.ForeignKey(
        f"{an}.Genrequest",
        on_delete=models.CASCADE,
        related_name="orders",
        verbose_name="Genetic Project",
    )
    notes = models.TextField(blank=True, null=True)
    status = models.CharField(default=OrderStatus.DRAFT, choices=OrderStatus)
    created_at = models.DateTimeField(auto_now_add=True)
    last_modified_at = models.DateTimeField(auto_now=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    is_urgent = models.BooleanField(
        default=False, help_text="Check this box if the order is urgent"
    )
    contact_person = models.CharField(
        null=True,
        blank=False,
    )
    contact_email = models.EmailField(
        null=True,
        blank=False,
    )
    responsible_staff = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name="responsible_orders",
        verbose_name="Responsible staff",
        help_text="Staff members responsible for this order",
        blank=True,
    )
    is_seen = models.BooleanField(
        default=False, help_text="If an order has been seen by a staff"
    )
    is_prioritized = models.BooleanField(
        default=False, help_text="If an order should be prioritized internally"
    )

    tags = TaggableManager(blank=True)
    objects = managers.OrderManager()

    def confirm_order(self) -> None:
        self.status = Order.OrderStatus.DELIVERED
        self.confirmed_at = timezone.now()
        if self.is_urgent:
            self.is_seen = True
        self.save()

    def clone(self) -> None:
        self.id = None
        self.pk = None
        self.status = self.OrderStatus.DRAFT
        self.confirmed_at = None
        self.save()

    def to_draft(self) -> None:
        self.status = Order.OrderStatus.DRAFT
        self.is_seen = False
        self.confirmed_at = None
        self.save()

    def to_processing(self) -> None:
        self.status = Order.OrderStatus.PROCESSING
        if not self.is_seen:
            self.is_seen = True
        self.save()

    def to_completed(self) -> None:
        self.status = Order.OrderStatus.COMPLETED
        if not self.is_seen:
            self.is_seen = True
        self.save()

    def toggle_seen(self) -> None:
        self.is_seen = not self.is_seen
        self.save()

    def toggle_prioritized(self) -> None:
        self.is_prioritized = not self.is_prioritized
        self.save()

    def get_type(self) -> str:
        return "order"

    def update_status(self) -> None:
        """
        AnalysisOrder and ExtractionOrder should implement this method
        """
        msg = "Subclasses must implement update_status()"
        raise NotImplementedError(msg)

    @property
    def filled_genlab_count(self) -> int:
        return self.samples.filter(genlab_id__isnull=False).count()

    @property
    def isolated_count(self) -> int:
        return self.samples.filter(is_isolated=True).count()

    @property
    def next_status(self) -> OrderStatus | None:
        current_index = self.STATUS_ORDER.index(self.status)
        if current_index + 1 < len(self.STATUS_ORDER):
            return self.STATUS_ORDER[current_index + 1]
        return None

    def to_next_status(self) -> None:
        if status := self.next_status:
            self.status = status
            self.save()

    def __str__(self):
        return f"#ORD_{self.id}"

    @hook(
        AFTER_UPDATE, condition=WhenFieldValueChangesTo("status", OrderStatus.COMPLETED)
    )
    def notify_order_completed(self) -> None:
        o = self.get_real_instance()
        context = {
            "title": f"Order {o} is completed",
            "object": o,
            "object_type": o.__class__.__name__,
        }
        html_message = render_to_string(
            "genlab_bestilling/mail/order_complete.html", context=context
        )

        from nina.tasks import send_email_async  # noqa: PLC0415

        send_email_async.enqueue(
            subject=f"{o} - completed",
            message="the order is completed",
            from_email=None,
            recipient_list=[self.contact_email],
            html_message=html_message,
        )


class EquipmentType(models.Model):
    name = models.CharField(max_length=255, null=True, blank=True)
    unit = models.CharField(max_length=50)

    def __str__(self) -> str:
        return f"{self.name} ({self.unit})" if self.unit else f"{self.name}"


class EquipmentBuffer(models.Model):
    name = models.CharField(max_length=255, null=True, blank=True)
    unit = models.CharField(max_length=50)

    def __str__(self) -> str:
        return f"{self.name} ({self.unit or 'uL'})"


class EquimentOrderQuantity(models.Model):
    equipment = models.ForeignKey(
        f"{an}.EquipmentType",
        on_delete=models.CASCADE,
        related_name="orders",
        null=True,
        blank=True,
    )
    order = models.ForeignKey(
        f"{an}.EquipmentOrder",
        on_delete=models.CASCADE,
        related_name="equipments",
    )
    buffer = models.ForeignKey(
        f"{an}.EquipmentBuffer",
        on_delete=models.CASCADE,
        related_name="order_quantities",
        null=True,
        blank=True,
    )
    buffer_quantity = models.DecimalField(
        decimal_places=4,
        max_digits=14,
        null=True,
        blank=True,
        help_text="How much buffer do you need? the value should be in uL",
        verbose_name="Buffer volume",
    )
    quantity = models.DecimalField(decimal_places=4, max_digits=14, default=1)

    objects = managers.EquipmentOrderQuantityQuerySet.as_manager()

    class Meta:
        verbose_name_plural = "Equipment order quantities"

    def __str__(self) -> str:
        return f"{self.quantity}"


class EquipmentOrder(Order):
    needs_guid = models.BooleanField()  # TODO: default?
    sample_types = models.ManyToManyField(f"{an}.SampleType", blank=True)

    def __str__(self) -> str:
        return f"#EQP_{self.id}"

    def get_absolute_url(self) -> str:
        return reverse(
            "genrequest-equipment-detail",
            kwargs={"pk": self.pk, "genrequest_id": self.genrequest_id},
        )

    def get_absolute_staff_url(self) -> str:
        return reverse("staff:order-equipment-detail", kwargs={"pk": self.pk})

    def confirm_order(self) -> Any:
        if not EquimentOrderQuantity.objects.filter(order=self).exists():
            raise Order.CannotConfirm(_("No equipments found"))
        return super().confirm_order()

    def update_status(self) -> None:
        pass

    def get_type(self) -> str:
        return "equipment"

    def clone(self) -> None:
        sample_types = self.sample_types.all()
        super().clone()
        self.sample_types.add(*sample_types)


class ExtractionOrder(Order):
    class Status(models.TextChoices):
        TO_CHECK = "needs_check", _("Needs check")
        CHECKED = "checked", _("Checked")

    internal_status = models.CharField(default=Status.TO_CHECK, choices=Status)
    species = models.ManyToManyField(f"{an}.Species")
    sample_types = models.ManyToManyField(f"{an}.SampleType")
    needs_guid = models.BooleanField(default=False)  # TODO: default?
    return_samples = models.BooleanField()  # TODO: default?
    pre_isolated = models.BooleanField(verbose_name="Are samples already isolated?")

    def __str__(self) -> str:
        return f"#EXT_{self.id}"

    def get_type(self) -> str:
        return "extraction"

    def get_absolute_url(self) -> str:
        return reverse(
            "genrequest-extraction-detail",
            kwargs={"pk": self.pk, "genrequest_id": self.genrequest_id},
        )

    def get_absolute_staff_url(self) -> str:
        return reverse("staff:order-extraction-detail", kwargs={"pk": self.pk})

    def get_admin_samples_url(self) -> str:
        return f"{Sample.get_admin_changelist_url()}?order__order_ptr__exact={self.id}"

    def clone(self) -> None:
        """
        Generates a clone of the model, with a different ID
        """
        species = self.species.all()
        sample_types = self.sample_types.all()

        super().clone()

        self.species.add(*species)
        self.sample_types.add(*sample_types)

    def confirm_order(self, persist: bool = True) -> None:
        with transaction.atomic():
            if not self.samples.all().exists():
                raise ValidationError(_("No samples found"))

            invalid = 0
            for sample in self.samples.all():
                try:
                    sample.has_error  # noqa: B018
                except ValidationError:
                    invalid += 1

            if invalid > 0:
                msg = f"Found {invalid} invalid or incompleted samples"
                raise Order.CannotConfirm(msg)

            if persist:
                super().confirm_order()

    def update_status(self) -> None:
        if (
            self.status == Order.OrderStatus.PROCESSING
            and not self.samples.exclude(is_invalid=True)
            .filter(is_isolated=False)
            .exists()
        ):
            super().to_completed()
            return
        if (
            self.status == Order.OrderStatus.COMPLETED
            and self.samples.exclude(is_invalid=True).filter(is_isolated=False).exists()
        ):
            super().to_processing()
            return
        if (
            self.status == Order.OrderStatus.DELIVERED
            and not self.samples.filter(genlab_id__isnull=True).exists()
        ):
            super().to_processing()
            return

    @transaction.atomic
    def order_selected_checked(
        self,
        selected_samples: Sequence[int | str] | None = None,
    ) -> None:
        """
        Partially set the order as checked by the lab staff,
        generate a genlab id for the samples selected
        """
        self.internal_status = self.Status.CHECKED
        self.status = self.OrderStatus.PROCESSING
        self.save(update_fields=["internal_status", "status"])

        if not selected_samples:
            return

        Sample.objects.generate_genlab_ids(
            order_id=self.id,  # type: ignore[arg-type] # `self` has been saved first, so id is known to exists.
            selected_samples=selected_samples,
        )


class AnalysisOrderResultsCommunication(AdminUrlsMixin, models.Model):
    analysis_order = models.ForeignKey(
        f"{an}.AnalysisOrder",
        on_delete=models.CASCADE,
        related_name="results_contacts",
    )
    contact_email_results = models.EmailField(
        null=True,
        blank=False,
        help_text="Email to send analysis results",
    )

    def __str__(self):
        return f"{str(self.analysis_order)} {str(self.contact_email_results)}"


def UPLOAD_ANALYSIS_META(instance: "AnalysisOrder", filename: str) -> str:
    ext = Path(filename).suffix
    return f"analysis_orders/metadata/{instance.id}{ext}"


class AnalysisOrder(Order):
    samples = models.ManyToManyField(
        f"{an}.Sample", blank=True, through="SampleMarkerAnalysis"
    )
    markers = models.ManyToManyField(f"{an}.Marker", blank=True)
    from_order = models.ForeignKey(
        f"{an}.ExtractionOrder",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="analysis_orders",
        verbose_name="Use samples extracted in the following order",
    )
    expected_delivery_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Requested analysis result deadline",
        help_text="When you need to get the results",
    )
    metadata_file = models.FileField(
        upload_to=UPLOAD_ANALYSIS_META,
        null=True,
        blank=True,
        verbose_name="Metadata file",
        help_text="Upload a metadata file for this analysis order",
        max_length=500,
    )
    external_samples = models.BooleanField(default=False)

    @property
    def short_timeframe(self) -> bool:
        if not self.expected_delivery_date:
            return False
        return (self.expected_delivery_date - self.created_at.date()) < timedelta(
            days=30
        )

    def __str__(self) -> str:
        return f"#ANL_{self.id}"

    def get_absolute_url(self) -> str:
        return reverse(
            "genrequest-analysis-detail",
            kwargs={"pk": self.pk, "genrequest_id": self.genrequest_id},
        )

    def get_admin_samples_url(self) -> str:
        url = SampleMarkerAnalysis.get_admin_changelist_url()
        return f"{url}?order__order_ptr__exact={self.id}"

    def get_absolute_staff_url(self) -> str:
        return reverse("staff:order-analysis-detail", kwargs={"pk": self.pk})

    def get_type(self) -> str:
        return "analysis"

    def confirm_order(self, persist: bool = True) -> None:
        with transaction.atomic():
            if not self.external_samples and not self.samples.all().exists():
                raise ValidationError(_("No samples found"))

            if persist:
                super().confirm_order()

    def update_status(self) -> None:
        pass

    def populate_from_order(self) -> None:
        """
        Create the list of markers per sample to analyze
        based on a previous extraction order
        """
        if not self.from_order_id:
            return

        with transaction.atomic():
            transaction_code = uuid.uuid4()

            for marker in self.markers.all():
                for sample in self.from_order.samples.filter(
                    species__in=marker.species.all()
                ):
                    SampleMarkerAnalysis.objects.update_or_create(
                        sample=sample,
                        order=self,
                        marker=marker,
                        defaults={"transaction": transaction_code},
                    )

            # delete samples that are not generated in this transaction
            self.sample_markers.exclude(transaction=transaction_code).delete()


class SampleMarkerAnalysis(AdminUrlsMixin, models.Model):
    sample = models.ForeignKey(f"{an}.Sample", on_delete=models.CASCADE)
    order = models.ForeignKey(
        f"{an}.AnalysisOrder",
        on_delete=models.CASCADE,
        related_name="sample_markers",
    )
    marker = models.ForeignKey(f"{an}.Marker", on_delete=models.PROTECT)
    transaction = models.UUIDField(blank=True, null=True)

    # Fields for status tracking
    # NOTE: a better idea here, would be to use a bitmask
    # https://github.com/disqus/django-bitfield
    has_pcr = models.BooleanField(default=False)
    is_analysed = models.BooleanField(default=False)
    is_outputted = models.BooleanField(default=False)
    is_invalid = models.BooleanField(default=False)

    objects = managers.SampleAnalysisMarkerQuerySet.as_manager()

    class Meta:
        verbose_name_plural = "Sample marker analyses"
        constraints = [
            models.UniqueConstraint(
                fields=["sample", "order", "marker"],
                name="unique_sample_per_analysis",
            )
        ]

    def __str__(self):
        return f"{str(self.sample)} {str(self.marker)} @ {str(self.order)}"


class Sample(AdminUrlsMixin, models.Model):
    order = models.ForeignKey(
        f"{an}.ExtractionOrder",
        on_delete=models.CASCADE,
        related_name="samples",
        null=True,
        blank=True,
    )
    guid = models.CharField(max_length=200, null=True, blank=True)
    name = models.CharField(null=True, blank=True)
    type = models.ForeignKey(
        f"{an}.SampleType", on_delete=models.PROTECT, null=True, blank=True
    )
    species = models.ForeignKey(f"{an}.Species", on_delete=models.PROTECT)
    year = models.IntegerField()
    notes = models.TextField(null=True, blank=True)

    is_marked = models.BooleanField(default=False)
    is_plucked = models.BooleanField(default=False)
    is_isolated = models.BooleanField(default=False)
    isolated_at = models.DateTimeField(null=True, blank=True, editable=False)
    is_invalid = models.BooleanField(default=False)

    # "Merknad" in the Excel sheet.
    internal_note = models.TextField(null=True, blank=True)
    pop_id = models.CharField(max_length=150, null=True, blank=True)
    location = models.ForeignKey(
        f"{an}.Location", on_delete=models.PROTECT, null=True, blank=True
    )
    volume = models.FloatField(null=True, blank=True)
    genlab_id = models.CharField(null=True, blank=True)

    parent = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True)

    isolation_method = models.ManyToManyField(
        f"{an}.IsolationMethod",
        related_name="samples",
        through=f"{an}.SampleIsolationMethod",
        blank=True,
        help_text="The isolation method used for this sample",
    )

    markers = models.ManyToManyField(
        f"{an}.Marker",
        through="SampleMarkerAnalysis",
        related_name="samples",
        blank=True,
        help_text="Markers that are relevant for this sample",
    )

    is_prioritised = models.BooleanField(
        default=False,
        help_text="Check this box if the sample is prioritised for processing",
    )
    external_id = models.CharField(null=True, blank=True)
    objects = managers.SampleQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["genlab_id"], name="unique_genlab_id")
        ]

    def __str__(self) -> str:
        return self.genlab_id or f"#SMP_{self.id}"

    def get_absolute_url(self) -> str:
        return reverse("staff:samples-detail", kwargs={"pk": self.pk})

    def get_admin_change_url(self) -> str:
        return reverse(
            "admin:genlab_bestilling_sample_change", kwargs={"object_id": self.pk}
        )

    @staticmethod
    def get_admin_changelist_url() -> str:
        return reverse("admin:genlab_bestilling_sample_changelist")

    @property
    def fish_id(self) -> str | None:
        """
        Generate a unique fish ID for the sample.

        NOTE:
        Only relevant for aquatic projects.
        This function does not check if the sample is connected to an aquatic project
        to prevent unnecessary database queries.
        It is the responsibility of the caller to ensure that this is the case.
        """
        if not (self.location and self.location.code and self.name and self.year):
            return None
        format_year = str(self.year)[-2:]  # Get the last two digits.
        format_name = str(self.name).zfill(4)  # Fill from left with zeros.
        return f"{self.location.code}_{format_year}_{format_name}"

    @property
    def bird_id(self) -> str | None:
        """
        Generate a bird ID based on the species code and last three digits
        of the running number from the genlab_id.

        Format: {species.code}{last_three_digits}
        Example: if genlab_id is 'G24ABC00123', returns 'ABC123'
        Example: if genlab_id is 'G24ABC00123-12', returns 'ABC123-12'
        """
        if not self.genlab_id:
            return None

        return bird_id(self.genlab_id)

    @property
    def miljodna_id(self) -> str | None:
        """
        Generate a miljoDNA ID synonym for the sample.

        NOTE:
        Only relevant for MiljøDNA-area samples.
        This function does not check if the sample belongs to the MiljøDNA
        area to prevent unnecessary database queries.
        It is the responsibility of the caller to ensure that this is the case.

        Format: {pop_id_segment}_{year_segment}_{genlab_id_segment}
        Example: if pop_id is 'MELFJ' and genlab_id strips down to '01413'
        with year '26', returns 'MELFJ_26_01413'
        """
        return miljodna_id(self.pop_id, self.genlab_id)

    @property
    def status(self) -> str:
        """
        Returns a string representation of the sample's status based on its attributes.
        """
        if self.is_invalid:
            return "Invalid"
        if not (self.is_isolated and self.is_plucked) and self.is_marked:
            return "Marked"
        if self.is_plucked and not self.is_isolated:
            return "Plucked"
        if self.is_isolated:
            return "Isolated"
        return "Waiting"

    @property
    def has_error(self) -> bool:
        """
        Check if all the fields are filled correctly depending on several factors.

        NOTE:
        This cannot be done inside a clean_ method because each sample is always
        a valid row in the database, but in certain contexts it might be invalid.
        """
        if not all(
            [
                self.name,
                self.type,
                self.guid,
                self.species,
                self.year,
            ]
        ):
            msg = "GUID, Sample Name, Sample Type, Species and Year are required"
            raise ValidationError(msg)

        if self.order.genrequest.area.location_mandatory:  # type: ignore[union-attr] # FIXME: Order can be None.
            if not self.location_id:
                msg = "Location is required"
                raise ValidationError(msg)
            # ensure that location is correct for the selected species
            if (
                self.species.location_type
                and self.species.location_type_id
                not in self.location.types.values_list("id", flat=True)  # type: ignore[union-attr] # FIXME: Order can be None.
            ):
                msg = "Invalid location for the selected species"
                raise ValidationError(msg)
        elif self.species.location_type_id and self.location:
            # if the location is optional, but it's provided,
            # check it is compatible with the species
            if self.species.location_type_id not in self.location.types.values_list(
                "id", flat=True
            ):
                msg = "Selected location not compatible with the selected species"
                raise ValidationError(msg)

        return False

    class MissingOrder(Exception):
        """
        Exception raised when trying to generate a genlab_id without an ExtractionOrder.
        """

    def generate_genlab_id(self, commit: bool = True) -> str:
        assert_is_in_atomic_block()

        if self.genlab_id:
            return self.genlab_id
        species = self.species

        if not self.order:
            raise self.MissingOrder

        year = self.order.confirmed_at.year

        sequence = GIDSequence.objects.get_sequence_for_species_year(
            year=year, species=species, lock=True
        )
        self.genlab_id = sequence.next_value()

        if commit:
            self.save(update_fields=["genlab_id"])

        return self.genlab_id

    def replicate(self, count: int, commit: bool = True) -> None:
        assert_is_in_atomic_block()

        sequence = GIDSequence.objects.get_sequence_for_replication(
            sample=self, lock=True
        )

        analysis_markers = list(
            SampleMarkerAnalysis.objects.select_related("order").filter(
                sample=self,
                order__status__in=[
                    Order.OrderStatus.DELIVERED,
                    Order.OrderStatus.DRAFT,
                    Order.OrderStatus.PROCESSING,
                ],
            )
        )

        for _ in range(count):  # noqa: F402
            s = Sample.objects.get(pk=self.pk)
            s.pk = None
            s.genlab_id = sequence.next_value()
            s.parent = self
            s.is_isolated = False
            s.isolated_at = None
            s.is_marked = False
            s.is_plucked = False
            s.internal_note = ""
            s.save()
            s.isolation_method.clear()

            for am in analysis_markers:
                am.pk = None
                am.sample = s
                am.has_pcr = False
                am.is_analysed = False
                am.is_outputted = False
                am.is_invalid = False
                am.save()


class SampleIsolationMethod(AdminUrlsMixin, models.Model):
    sample = models.ForeignKey(
        f"{an}.Sample",
        on_delete=models.CASCADE,
        related_name="isolation_methods",
    )
    isolation_method = models.ForeignKey(
        f"{an}.IsolationMethod",
        on_delete=models.CASCADE,
        related_name="sample_isolation_methods",
    )

    class Meta:
        unique_together = ("sample", "isolation_method")

    def __str__(self) -> str:
        return f"{self.sample} - {self.isolation_method}"


class IsolationMethod(AdminUrlsMixin, models.Model):
    name = models.CharField(max_length=255)
    sample_types = models.ManyToManyField(
        f"{an}.SampleType",
        related_name="isolation_methods",
        verbose_name="Sample types",
        blank=True,
        help_text="Sample types that this isolation method can be used for",
    )

    def __str__(self) -> str:
        return self.name


class GIDSequence(AdminUrlsMixin, models.Model):
    """
    Represents a sequence of IDs
    This table provides a way to atomically update
    the counter of each combination of (species, year)

    NOTE: this replaces the usage of postgres sequences,
        while probably slower, this table can be atomically updated
    """

    id = models.CharField(primary_key=True)
    last_value = models.IntegerField(default=0)
    year = models.IntegerField()
    species = models.ForeignKey(
        f"{an}.Species", on_delete=models.PROTECT, db_constraint=False
    )
    sample = models.OneToOneField(
        f"{an}.Sample",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="replica_sequence",
    )

    objects = managers.GIDSequenceQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                name="unique_id_year_species",
                fields=["year", "species"],
                condition=Q(sample=None),
            ),
            models.UniqueConstraint(
                name="unique_id_year_species_sample",
                fields=["year", "species", "sample"],
            ),
        ]

    def __str__(self):
        return f"{self.id}@{self.last_value}"

    def next_value(self) -> str:
        """
        Update the last_value transactionally and return the corresponding genlab_id
        """
        assert_is_in_atomic_block()
        self.last_value += 1
        self.save(update_fields=["last_value"])
        if self.sample:
            return f"{self.id}{self.last_value:02d}"
        return f"{self.id}{self.last_value:05d}"


class Plate(LifecycleModelMixin, PolymorphicModel):
    id = models.UUIDField(default=uuid.uuid4, primary_key=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_modified_at = models.DateTimeField(auto_now=True)
    notes = models.TextField(null=True, blank=True)

    ROWS = "ABCDEFGH"  # 8 rows
    COLUMNS = 12  # 12 columns

    def __str__(self) -> str:
        return f"{self.id}"

    @hook(AFTER_CREATE, on_commit=True)
    def populate_positions(self) -> None:
        PlatePosition.objects.bulk_create(
            [
                PlatePosition(
                    position=i,
                    plate=self,
                )
                for i in range(96)
            ],
            ignore_conflicts=True,
        )

    class NotEnoughPositions(Exception):
        """
        Exception raised when there are not enough positions available in the plate
        to accommodate the items being populated.
        """

    class InvalidRow(ValueError):
        """Exception raised when an invalid row letter is provided."""

    class InvalidColumn(ValueError):
        """Exception raised when an invalid column number is provided."""

    @transaction.atomic
    def empty_row(self, row: str) -> int:
        """Empty all positions in a row.

        Args:
            row: Row letter (A-H)

        Returns:
            Number of positions emptied

        Raises:
            InvalidRow: If row is not a valid row letter
        """
        row = row.upper()
        if row not in self.ROWS:
            msg = f"Invalid row '{row}'. Must be one of {self.ROWS}"
            raise self.InvalidRow(msg)

        row_index = self.ROWS.index(row)
        # Positions in a row: col * 8 + row_index for col in 0..11
        position_indices = [
            col * len(self.ROWS) + row_index for col in range(self.COLUMNS)
        ]

        return self._empty_positions(position_indices)

    @transaction.atomic
    def empty_column(self, column: int) -> int:
        """Empty all positions in a column.

        Args:
            column: Column number (1-12)

        Returns:
            Number of positions emptied

        Raises:
            InvalidColumn: If column is not in range 1-12
        """
        if not 1 <= column <= self.COLUMNS:
            msg = f"Invalid column {column}. Must be between 1 and {self.COLUMNS}"
            raise self.InvalidColumn(msg)

        col_index = column - 1  # Convert to 0-based
        # Positions in a column: 8 consecutive positions starting from col_index * 8
        start = col_index * len(self.ROWS)
        position_indices = list(range(start, start + len(self.ROWS)))

        return self._empty_positions(position_indices)

    def _empty_positions(self: Self, position_indices: list[int]) -> int:
        """Empty positions at the given indices.

        Args:
            position_indices: List of position indices to empty

        Returns:
            Number of positions that were actually emptied (had content)
        """
        positions = self.positions.select_for_update().filter(
            position__in=position_indices,
            is_full=True,
        )

        return positions.update(
            sample_raw=None,
            sample_marker=None,
            is_reserved=False,
            positive_control=None,
        )

    @transaction.atomic
    def reserve_row(self, row: str) -> int:
        """Reserve all empty positions in a row.

        Args:
            row: Row letter (A-H)

        Returns:
            Number of positions reserved

        Raises:
            InvalidRow: If row is not a valid row letter
        """
        row = row.upper()
        if row not in self.ROWS:
            msg = f"Invalid row '{row}'. Must be one of {self.ROWS}"
            raise self.InvalidRow(msg)

        row_index = self.ROWS.index(row)
        # Positions in a row: col * 8 + row_index for col in 0..11
        position_indices = [
            col * len(self.ROWS) + row_index for col in range(self.COLUMNS)
        ]

        return self._reserve_positions(position_indices)

    @transaction.atomic
    def reserve_column(self, column: int) -> int:
        """Reserve all empty positions in a column.

        Args:
            column: Column number (1-12)

        Returns:
            Number of positions reserved

        Raises:
            InvalidColumn: If column is not in range 1-12
        """
        if not 1 <= column <= self.COLUMNS:
            msg = f"Invalid column {column}. Must be between 1 and {self.COLUMNS}"
            raise self.InvalidColumn(msg)

        col_index = column - 1  # Convert to 0-based
        # Positions in a column: 8 consecutive positions starting from col_index * 8
        start = col_index * len(self.ROWS)
        position_indices = list(range(start, start + len(self.ROWS)))

        return self._reserve_positions(position_indices)

    def _reserve_positions(self, position_indices: list[int]) -> int:
        """Reserve positions at the given indices.

        Only reserves positions that are currently empty (not full).

        Args:
            position_indices: List of position indices to reserve

        Returns:
            Number of positions that were actually reserved
        """
        return (
            self.positions.select_for_update()
            .filter(
                position__in=position_indices,
                is_full=False,
            )
            .update(is_reserved=True)
        )

    @transaction.atomic
    def populate(self, items: list, field_name: str) -> None:
        if field_name not in ["sample_raw", "sample_marker_analysis"]:
            msg = "item_type must be either 'sample' or 'sample_marker_analysis'"
            raise ValueError(msg)

        # Get available positions (not occupied and not reserved)
        available_positions = self.positions.filter(is_full=False).order_by("position")

        # Check if we have enough positions
        if len(items) > available_positions.count():
            available_count = available_positions.count()
            msg = (
                f"Not enough available positions. Need {len(items)}, "
                f"but only {available_count} available"
            )
            raise self.NotEnoughPositions(msg)

        available_positions = (
            self.positions.filter(is_full=False)
            .order_by("position")
            .select_for_update()[: len(items)]
        )

        for i, position in enumerate(available_positions):
            setattr(position, field_name, items[i])
            position.save(update_fields=[field_name])

    def get_grid(self) -> list[list[dict]]:
        positions = self.positions.all()

        # Create a grid of 8 rows x 12 columns
        grid = []
        pos_dict = {p.position: p for p in positions}

        for row in range(len(self.ROWS)):  # 8 rows A-H
            grid_row = []
            for col in range(self.COLUMNS):  # 12 columns 1-12
                position = col * len(self.ROWS) + row  # Fill by columns instead of rows
                grid_row.append(
                    {
                        "index": position,
                        "coordinate": f"{Plate.ROWS[row]}{col + 1}",
                        "position": pos_dict.get(position),
                    }
                )
            grid.append(grid_row)

        return grid


class ExtractionPlate(Plate):
    qiagen_id = IntegerSequenceField(primary_key=False)
    freezer_id = models.CharField(null=True, blank=True)
    shelf_id = models.CharField(null=True, blank=True)
    species = models.ManyToManyField(f"{an}.Species", blank=True)
    sample_types = models.ManyToManyField(f"{an}.SampleType", blank=True)
    isolated_at = models.DateTimeField(null=True, blank=True)

    objects = managers.ExtractionPlateQuerySet.as_manager()

    class SampleNotAllowed(Exception):
        """Raised when a sample does not match the plate's whitelists."""

    def validate_sample(self, sample: "Sample") -> None:
        """Validate that `sample` matches the species and sample_type whitelists.

        Empty whitelist means all values are allowed.
        Raises `SampleNotAllowed` with a descriptive message on failure.
        """
        allowed_species = self.species.all()
        if (
            allowed_species.exists()
            and sample.species_id not in allowed_species.values_list("id", flat=True)
        ):
            allowed = ", ".join(str(s) for s in allowed_species)
            msg = (
                f"Species '{sample.species}' is not allowed for plate {self}. "
                f"Allowed species: {allowed}"
            )
            raise self.SampleNotAllowed(msg)

        allowed_types = self.sample_types.all()
        if allowed_types.exists() and sample.type_id not in allowed_types.values_list(
            "id", flat=True
        ):
            allowed = ", ".join(str(t) for t in allowed_types)
            msg = (
                f"Sample type '{sample.type}' is not allowed for plate {self}. "
                f"Allowed types: {allowed}"
            )
            raise self.SampleNotAllowed(msg)

    def __str__(self):
        return f"#Q{self.qiagen_id}"

    def populate(self, items: list) -> None:
        for sample in items:
            self.validate_sample(sample)
        super().populate(items, "sample_raw")

    def deferred_isolate_all_samples(self) -> None:
        with transaction.atomic():
            isolated_at = timezone.now()
            Sample.objects.filter(position__plate_id=self.pk).select_related(
                "position"
            ).update(is_isolated=True, isolated_at=isolated_at)
            self.isolated_at = isolated_at
            self.save()

            for ext_order in (
                ExtractionOrder.objects.filter(samples__position__plate_id=self.pk)
                .prefetch_related("samples", "samples__position")
                .distinct()
            ):
                ext_order.update_status()

    class Meta:
        constraints = [
            IntSequenceConstraint(
                name="%(app_label)s_%(class)s_qiagen",
                sequence="qiagen",
                drop=True,
                fields=["qiagen_id"],
                start=settings.QIAGEN_START,
            )
        ]


def UPLOAD_ANALYSIS_RESULTS(instance: "AnalysisPlate", filename: str) -> str:
    ext = Path(filename).suffix
    analysis_type_name = (
        instance.analysis_type.name if instance.analysis_type else "unknown"
    )
    return f"analysis_orders/results/type={analysis_type_name}/{instance.id}{ext}"


class AnalysisPlate(Plate):
    name = models.CharField(null=True, blank=True, help_text="Human readable label")
    analysis_number = IntegerSequenceField(primary_key=False)
    analysis_date = models.DateTimeField(null=True, blank=True)
    result_file = models.FileField(
        null=True, blank=True, upload_to=UPLOAD_ANALYSIS_RESULTS, max_length=500
    )
    instrument_file = models.FileField(
        null=True,
        blank=True,
        upload_to="analysis_orders/instrument_files/",
        max_length=500,
    )
    extra = models.JSONField(null=True, blank=True)
    analysis_type = models.ForeignKey(
        f"{an}.AnalysisType", on_delete=models.PROTECT, null=True, blank=True
    )
    markers = models.ManyToManyField(f"{an}.Marker", blank=True)
    billed_at = models.DateTimeField(null=True, blank=True)

    class SampleMarkerNotAllowed(Exception):
        """Raised when a sample marker does not match the plate's marker whitelist."""

    class NotEnoughPositions(Exception):
        """Raised when there aren't enough available positions."""

    class SampleMarkerNotFound(Exception):
        """Raised when a sample marker ID doesn't exist."""

    def validate_sample_marker(self, sample_marker: "SampleMarkerAnalysis") -> None:
        """Validate that `sample_marker` matches the marker whitelist.

        Empty whitelist means all markers are allowed.
        Raises `SampleMarkerNotAllowed` with a descriptive message on failure.
        """
        allowed_markers = self.markers.all()
        if (
            allowed_markers.exists()
            and sample_marker.marker_id
            not in allowed_markers.values_list("pk", flat=True)
        ):
            allowed = ", ".join(str(m) for m in allowed_markers)
            msg = (
                f"Marker '{sample_marker.marker}' is not allowed for plate {self}. "
                f"Allowed markers: {allowed}"
            )
            raise self.SampleMarkerNotAllowed(msg)

    def __str__(self) -> str:
        return f"#A{self.analysis_number}"

    def generate_instrument_file(self) -> GeneratedFile:
        generated_file = save_instrument_file(str(self.pk))
        self.refresh_from_db(fields=["instrument_file"])
        return generated_file

    def set_billed(self, billed_at: Any = None) -> None:
        """Set or clear the billing date of the plate.

        Args:
            billed_at: The billing datetime. Pass None to clear.
                       Pass True to set to current time.
        """
        if billed_at is True:
            self.billed_at = timezone.now()
        else:
            self.billed_at = billed_at
        self.save(update_fields=["billed_at"])

    def populate(self, items: list) -> None:
        for sample_marker in items:
            self.validate_sample_marker(sample_marker)
        super().populate(items, "sample_marker")

    def add_sample_markers(
        self, sample_marker_ids: list[int]
    ) -> list[dict[str, int | str]]:
        """Add sample markers to plate, filling from first available position.

        Args:
            sample_marker_ids: List of SampleMarkerAnalysis IDs to add.

        Returns:
            List of dicts with position, coordinate, and sample_marker_id.

        Raises:
            NotEnoughPositions: If there aren't enough available positions.
            SampleMarkerNotFound: If a sample marker ID doesn't exist.
            SampleMarkerNotAllowed: If a marker doesn't match the whitelist.
        """
        # Get available positions ordered by position number
        available_positions = list(
            self.positions.select_for_update()
            .filter(
                sample_raw__isnull=True,
                sample_marker__isnull=True,
                is_reserved=False,
            )
            .order_by("position")
        )

        if len(available_positions) < len(sample_marker_ids):
            need = len(sample_marker_ids)
            have = len(available_positions)
            msg = f"Not enough positions. Need {need}, have {have}"
            raise self.NotEnoughPositions(msg)

        # Batch fetch sample markers preserving order
        markers_qs = SampleMarkerAnalysis.objects.select_for_update().filter(
            pk__in=sample_marker_ids
        )
        markers_by_id = {sm.id: sm for sm in markers_qs}

        # Check all markers exist and build ordered list
        sample_markers = []
        for marker_id in sample_marker_ids:
            sm = markers_by_id.get(marker_id)
            if sm is None:
                msg = f"Sample marker {marker_id} not found"
                raise self.SampleMarkerNotFound(msg)
            sample_markers.append(sm)

        # Validate all markers against plate whitelist
        for sm in sample_markers:
            self.validate_sample_marker(sm)

        # Add markers to positions
        added = []
        for position, sm in zip(available_positions, sample_markers, strict=False):
            position.sample_marker = sm
            position.save(update_fields=["sample_marker"])
            added.append(
                {
                    "position": position.position,
                    "coordinate": position.position_to_coordinates(),
                    "sample_marker_id": sm.id,
                }
            )

        return added

    class CannotPlaceReplicasHorizontally(Exception):
        """Raised when replicas cannot be placed horizontally."""

    class TooManySamplesForReplicas(Exception):
        """Raised when more than 8 samples are selected for replica placement."""

    def _find_start_slot_for_replicas(
        self,
        all_positions: dict[int, "PlatePosition"],
    ) -> int | None:
        """Find the first available slot.

        Iterates through all positions in order (column by column)
        to find the first empty slot. Returns the position index.
        The caller is responsible for ensuring all required positions are free.

        Args:
            all_positions: Dict mapping position index to PlatePosition.

        Returns:
            The position index of the first empty slot, or None if not found.
        """
        for position_idx in range(len(self.ROWS) * self.COLUMNS):
            pos = all_positions.get(position_idx)
            if (
                pos
                and not pos.sample_raw
                and not pos.sample_marker
                and not pos.is_reserved
            ):
                return position_idx
        return None

    def _build_replica_positions(
        self,
        unique_ids: list[int],
        start_slot: int,
        replicates: int,
        all_positions: dict[int, "PlatePosition"],
    ) -> list[tuple["PlatePosition", int]]:
        """Build target positions grid for horizontal replica placement.

        Starting from start_slot, places each sample in consecutive rows
        with replicas going horizontally across columns.
        """
        target_positions: list[tuple[PlatePosition, int]] = []

        start_col = start_slot // len(self.ROWS)
        start_row = start_slot % len(self.ROWS)

        for sample_idx, marker_id in enumerate(unique_ids):
            row_index = start_row + sample_idx
            for replica_idx in range(replicates):
                col = start_col + replica_idx
                position_idx = col * len(self.ROWS) + row_index
                pos = all_positions.get(position_idx)

                if pos is None:
                    coordinate = f"{self.ROWS[row_index]}{col + 1}"
                    msg = f"Position {coordinate} not found."
                    raise self.CannotPlaceReplicasHorizontally(msg)

                if pos.sample_raw or pos.sample_marker or pos.is_reserved:
                    coordinate = f"{self.ROWS[row_index]}{col + 1}"
                    msg = (
                        f"Position {coordinate} is not empty. "
                        "Cannot place replicas horizontally."
                    )
                    raise self.CannotPlaceReplicasHorizontally(msg)

                target_positions.append((pos, marker_id))

        return target_positions

    def add_sample_markers_with_replicas(
        self: Self, sample_marker_ids: list[int], replicates: int = 1
    ) -> list[dict[str, int | str]]:
        """Add sample markers to plate with horizontal replica placement.

        When replicates > 1:
        - Find the first available slot on the plate
        - Place each unique sample in consecutive rows starting from that slot
        - Replicas of each sample go horizontally across columns
        - Max 8 unique samples allowed (8 rows)
        - Fails if any target position is occupied (caller must ensure space)

        When replicates == 1:
        - Falls back to standard add_sample_markers behavior

        Args:
            sample_marker_ids: List of unique SampleMarkerAnalysis IDs to add.
            replicates: Number of replicates per sample (1-12).

        Returns:
            List of dicts with position, coordinate, and sample_marker_id.

        Raises:
            TooManySamplesForReplicas: If more than 8 unique samples.
            CannotPlaceReplicasHorizontally: If not enough columns or overlap.
            NotEnoughPositions: If not enough positions available.
            SampleMarkerNotFound: If a sample marker ID doesn't exist.
            SampleMarkerNotAllowed: If a marker doesn't match the whitelist.
        """
        if replicates == 1:
            # Fall back to standard sequential filling
            return self.add_sample_markers(sample_marker_ids)

        # Get unique sample marker IDs (preserve order)
        unique_ids = list(dict.fromkeys(sample_marker_ids))
        num_samples = len(unique_ids)

        if num_samples > len(self.ROWS):
            msg = (
                f"Cannot place more than {len(self.ROWS)} samples "
                f"with replicas. Got {num_samples}."
            )
            raise self.TooManySamplesForReplicas(msg)

        if replicates > self.COLUMNS:
            msg = f"Cannot have more than {self.COLUMNS} replicates. Got {replicates}."
            raise self.CannotPlaceReplicasHorizontally(msg)

        # Get all positions indexed by position number
        all_positions = {
            p.position: p for p in self.positions.select_for_update().all()
        }

        # Find the first available slot
        start_slot = self._find_start_slot_for_replicas(all_positions)

        if start_slot is None:
            msg = "No empty position found to start replica placement."
            raise self.CannotPlaceReplicasHorizontally(msg)

        # Build the target positions grid: samples in rows, replicas in cols
        target_positions = self._build_replica_positions(
            unique_ids, start_slot, replicates, all_positions
        )

        # Batch fetch sample markers
        markers_qs = SampleMarkerAnalysis.objects.select_for_update().filter(
            pk__in=unique_ids
        )
        markers_by_id = {sm.id: sm for sm in markers_qs}

        # Check all markers exist
        for marker_id in unique_ids:
            if marker_id not in markers_by_id:
                msg = f"Sample marker {marker_id} not found"
                raise self.SampleMarkerNotFound(msg)

        # Validate all markers against plate whitelist
        for sm in markers_by_id.values():
            self.validate_sample_marker(sm)

        # Place sample markers
        added = []
        for position, marker_id in target_positions:
            sm = markers_by_id[marker_id]
            position.sample_marker = sm
            position.save(update_fields=["sample_marker"])
            added.append(
                {
                    "position": position.position,
                    "coordinate": position.position_to_coordinates(),
                    "sample_marker_id": sm.id,
                }
            )

        return added

    @transaction.atomic
    def clone(self: "AnalysisPlate") -> "AnalysisPlate":
        """Clone plate with same name, markers, and filled positions.

        The new plate will have:
        - Same name (if any)
        - Same analysis_type
        - Same markers
        - Same filled positions (sample_marker, is_reserved, positive_control)
        - NO analysis_date
        - NO result_file

        Returns:
            The newly created AnalysisPlate.
        """
        # Create new plate
        new_plate = AnalysisPlate.objects.create(
            name=self.name,
            analysis_type=self.analysis_type,
        )
        # Copy markers
        new_plate.markers.set(self.markers.all())

        # Create positions if they don't exist yet (the AFTER_CREATE hook uses
        # on_commit=True, so positions may not be available in a transaction).
        # Use ignore_conflicts to handle race condition with the on_commit hook.
        PlatePosition.objects.bulk_create(
            [
                PlatePosition(
                    position=i,
                    plate=new_plate,
                )
                for i in range(96)
            ],
            ignore_conflicts=True,
        )

        # Get source positions that are filled
        source_positions = {p.position: p for p in self.positions.filter(is_full=True)}

        if source_positions:
            # Build mapping of new positions by index
            new_positions = {p.position: p for p in new_plate.positions.all()}

            # Update new plate positions to match source
            positions_to_update = []
            for pos_index, source_pos in source_positions.items():
                new_pos = new_positions[pos_index]
                new_pos.sample_marker = source_pos.sample_marker
                new_pos.is_reserved = source_pos.is_reserved
                new_pos.positive_control = source_pos.positive_control
                new_pos.notes = source_pos.notes
                positions_to_update.append(new_pos)

            PlatePosition.objects.bulk_update(
                positions_to_update,
                fields=["sample_marker", "is_reserved", "positive_control", "notes"],
            )

        return new_plate

    class Meta:
        constraints = [
            IntSequenceConstraint(
                name="%(app_label)s_%(class)s_analysis_number_seq",
                sequence="analysis_number_seq",
                drop=True,
                fields=["analysis_number"],
                start=1,
            )
        ]


class PlatePosition(AdminUrlsMixin, LifecycleModelMixin, models.Model):
    plate = models.ForeignKey(
        f"{an}.Plate",
        on_delete=models.DO_NOTHING,
        related_name="positions",
    )
    position = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    notes = models.CharField(null=True, blank=True)
    is_reserved = models.BooleanField(default=False)
    is_invalid = models.BooleanField(
        default=False, help_text="Mark this position as invalid"
    )
    positive_control = models.ForeignKey(
        f"{an}.PositiveControl",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="positions",
        help_text="Positive control type for reserved positions on analysis plates",
    )
    filled_at = models.DateTimeField(null=True, blank=True)

    sample_raw = models.OneToOneField(
        f"{an}.Sample",
        null=True,
        blank=True,
        related_name="position",
        on_delete=models.PROTECT,
    )
    sample_marker = models.ForeignKey(
        f"{an}.SampleMarkerAnalysis",
        null=True,
        blank=True,
        related_name="positions",
        on_delete=models.PROTECT,
    )
    is_full = models.GeneratedField(
        expression=models.Case(
            models.When(
                condition=(
                    Q(sample_raw__isnull=False)
                    | Q(sample_marker__isnull=False)
                    | Q(is_reserved=True)
                ),
                then=models.Value(True),
            ),
            default=models.Value(False),
        ),
        output_field=models.BooleanField(),
        db_persist=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["plate", "position"], name="unique_positions_in_plate"
            ),
            models.CheckConstraint(
                name="position_contain_marker_xor_raw_xor_reserved",
                condition=(
                    # Exactly one of these conditions must be true:
                    # 1. Has sample_raw only (no positive_control)
                    (
                        Q(sample_raw__isnull=False)
                        & Q(sample_marker__isnull=True)
                        & Q(is_reserved=False)
                        & Q(positive_control__isnull=True)
                    )
                    # 2. Has sample_marker only (no positive_control)
                    | (
                        Q(sample_raw__isnull=True)
                        & Q(sample_marker__isnull=False)
                        & Q(is_reserved=False)
                        & Q(positive_control__isnull=True)
                    )
                    # 3. Is reserved (can optionally have positive_control)
                    | (
                        Q(sample_raw__isnull=True)
                        & Q(sample_marker__isnull=True)
                        & Q(is_reserved=True)
                    )
                    # 4. Is empty (all null/false)
                    | (
                        Q(sample_raw__isnull=True)
                        & Q(sample_marker__isnull=True)
                        & Q(is_reserved=False)
                        & Q(positive_control__isnull=True)
                    )
                ),
            ),
            models.CheckConstraint(
                condition=Q(position__lte=95, position__gte=0),
                name="position_in_plate_value_range",
            ),
        ]

    class NoSampleMarkerToMove(Exception):
        """Raised when trying to move from a position with no sample marker."""

    class TargetPositionNotEmpty(Exception):
        """Raised when target position is not empty."""

    class TargetPositionNotFound(Exception):
        """Raised when target position doesn't exist."""

    def __str__(self) -> str:
        if self.sample_raw:
            plate = (
                self.plate
                if isinstance(self.plate, ExtractionPlate)
                else self.plate.extractionplate
            )
            return f"{plate}@{self.position_to_coordinates()}"
        if self.sample_marker:
            plate = (
                self.plate
                if isinstance(self.plate, AnalysisPlate)
                else self.plate.analysisplate
            )
            return f"{plate}@{self.position_to_coordinates()}"

        return f"{self.plate}@{self.position_to_coordinates()}"

    def position_to_coordinates(self) -> str:
        """
        Return the plate coordinate of this position (e.g., A1, B2, etc.)
        Uses column-wise filling: A1=0, B1=1, C1=2..., H1=7, A2=8, B2=9...
        """
        row_label = Plate.ROWS[
            self.position % len(Plate.ROWS)
        ]  # 8 rows, so position % 8
        column_label = (
            self.position // len(Plate.ROWS)
        ) + 1  # Every 8 positions moves to next column
        return f"{row_label}{column_label}"

    def move_sample_marker_to(self, target_position_index: int) -> "PlatePosition":
        """Move sample marker from this position to target position on same plate.

        Args:
            target_position_index: The position index to move to

        Returns:
            The target PlatePosition after the move

        Raises:
            NoSampleMarkerToMove: If this position has no sample marker
            TargetPositionNotFound: If target position doesn't exist on this plate
            TargetPositionNotEmpty: If target position is occupied or reserved
        """
        if not self.sample_marker:
            msg = "Source position has no sample marker"
            raise self.NoSampleMarkerToMove(msg)

        try:
            target = PlatePosition.objects.select_for_update().get(
                plate=self.plate, position=target_position_index
            )
        except PlatePosition.DoesNotExist as e:
            msg = f"Position {target_position_index} not found on plate {self.plate}"
            raise self.TargetPositionNotFound(msg) from e

        if target.is_full:
            msg = f"Position {target_position_index} is not empty"
            raise self.TargetPositionNotEmpty(msg)

        # Move the sample marker
        target.sample_marker = self.sample_marker
        target.is_reserved = False
        self.sample_marker = None

        target.save(update_fields=["sample_marker", "is_reserved"])
        self.save(update_fields=["sample_marker"])

        return target

    @hook(
        AFTER_UPDATE,
        on_commit=True,
        condition=(
            WhenFieldHasChanged(
                "sample_raw",
            )
            | WhenFieldHasChanged("sample_marker")
        ),
    )
    def set_fill_date(self) -> None:
        if any([self.sample_marker, self.sample_raw]):
            self.filled_at = timezone.now()
        else:
            self.filled_at = None

        self.save(update_fields=["filled_at"])
