from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from FilaTrucking.mixins import ConfirmDeleteMixin, ProtectedDeleteMixin
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.views.generic import (
    CreateView,
    DeleteView,
    DetailView,
    ListView,
    UpdateView,
)

from .models import IFTAMileage, Vehicle, VehicleDocument, Maintenance
from shipments.models import IFTARate
from .forms import VehicleDocumentFormSet, VehicleForm, IFTAMilesLogForm, IFTAGallonsLogForm, MaintenanceForm


class VehicleListView(LoginRequiredMixin, ListView):
    model = Vehicle
    template_name = "vehicles/vehicle_list.html"
    context_object_name = "vehicles"
    paginate_by = 50

    def get_queryset(self):
        return super().get_queryset().select_related("driver")


class VehicleDetailView(LoginRequiredMixin, DetailView):
    model = Vehicle
    template_name = "vehicles/vehicle_detail.html"
    context_object_name = "vehicle"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['ifta_logs'] = IFTAMileage.objects.filter(vehicle=self.object).order_by('-year', '-month')[:5]
        context['maintenance_logs'] = Maintenance.objects.filter(vehicle=self.object).order_by('-id')[:5]
        return context


class VehicleDocumentsMixin:
    """Edit a truck together with its named documents in one request (same pattern as the driver form) (QA-051)."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if "document_formset" not in context:
            if self.request.method == "POST":
                context["document_formset"] = VehicleDocumentFormSet(
                    self.request.POST, self.request.FILES, instance=self.object
                )
            else:
                context["document_formset"] = VehicleDocumentFormSet(instance=self.object)
        return context

    def form_valid(self, form):
        document_formset = VehicleDocumentFormSet(self.request.POST, self.request.FILES, instance=form.instance)
        if not document_formset.is_valid():
            return self.render_to_response(self.get_context_data(form=form, document_formset=document_formset))
        with transaction.atomic():
            self.object = form.save()
            document_formset.instance = self.object
            document_formset.save()
        return redirect(self.get_success_url())


class VehicleCreateView(VehicleDocumentsMixin, LoginRequiredMixin, CreateView):
    model = Vehicle
    template_name = "vehicles/vehicle_form.html"
    form_class = VehicleForm
    success_url = reverse_lazy("vehicle_list")

    def get_initial(self):
        initial = super().get_initial()
        if self.request.GET.get("gomotive_id"):
            initial["gomotive_id"] = self.request.GET.get("gomotive_id")
        if self.request.GET.get("name"):
            initial["name"] = self.request.GET.get("name")
        if self.request.GET.get("vin"):
            initial["registration_number"] = self.request.GET.get("vin")
            initial["chassis_number"] = self.request.GET.get("vin")
        if self.request.GET.get("make"):
            initial["Manufacturer"] = self.request.GET.get("make")
        if self.request.GET.get("model"):
            initial["model"] = self.request.GET.get("model")
        return initial


class VehicleUpdateView(VehicleDocumentsMixin, LoginRequiredMixin, UpdateView):
    model = Vehicle
    template_name = "vehicles/vehicle_form.html"
    form_class = VehicleForm
    success_url = reverse_lazy("vehicle_list")


class VehicleDocumentDeleteView(ConfirmDeleteMixin, LoginRequiredMixin, DeleteView):
    delete_label = "document"
    model = VehicleDocument

    def get_cancel_url(self):
        return reverse_lazy("vehicle_detail", kwargs={"pk": self.object.vehicle_id})

    def get_success_url(self):
        return reverse_lazy("vehicle_detail", kwargs={"pk": self.object.vehicle_id})


class VehicleDeleteView(ProtectedDeleteMixin, ConfirmDeleteMixin, LoginRequiredMixin, DeleteView):
    delete_label = "truck"
    protected_message = "This truck has IFTA, maintenance, expense or shipment history and cannot be deleted. Set its status to Retired instead."
    protected_redirect = "vehicle_detail"
    model = Vehicle
    success_url = reverse_lazy("vehicle_list")

    def get_cancel_url(self):
        return reverse_lazy("vehicle_detail", kwargs={"pk": self.object.pk})


class IFTAMilesCreateView(LoginRequiredMixin, CreateView):
    model = IFTAMileage
    template_name = "vehicles/ifta_log_form.html"
    form_class = IFTAMilesLogForm
    success_url = reverse_lazy("ifta_log_list")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["log_type"] = "Miles Driven"
        return context

    def form_valid(self, form):
        existing = IFTAMileage.objects.filter(
            vehicle=form.cleaned_data["vehicle"],
            state_code=form.cleaned_data["state_code"],
            month=form.cleaned_data["month"],
            year=form.cleaned_data["year"],
        ).first()

        if existing:
            existing.miles = form.cleaned_data["miles"]
            existing.save()
            msg = "IFTA miles entry updated."
        else:
            IFTAMileage.objects.create(
                vehicle=form.cleaned_data["vehicle"],
                state_code=form.cleaned_data["state_code"],
                month=form.cleaned_data["month"],
                year=form.cleaned_data["year"],
                miles=form.cleaned_data["miles"],
            )
            msg = "IFTA miles entry created."
        messages.success(self.request, msg)
        return redirect(self.success_url)

class IFTAGallonsCreateView(LoginRequiredMixin, CreateView):
    model = IFTAMileage
    template_name = "vehicles/ifta_log_form.html"
    form_class = IFTAGallonsLogForm
    success_url = reverse_lazy("ifta_log_list")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["log_type"] = "Gallons Consumed"
        return context

    def form_valid(self, form):
        existing = IFTAMileage.objects.filter(
            vehicle=form.cleaned_data["vehicle"],
            state_code=form.cleaned_data["state_code"],
            month=form.cleaned_data["month"],
            year=form.cleaned_data["year"],
        ).first()

        if existing:
            existing.gallons = form.cleaned_data["gallons"]
            existing.save()
            msg = "IFTA gallons entry updated."
        else:
            IFTAMileage.objects.create(
                vehicle=form.cleaned_data["vehicle"],
                state_code=form.cleaned_data["state_code"],
                month=form.cleaned_data["month"],
                year=form.cleaned_data["year"],
                gallons=form.cleaned_data["gallons"],
            )
            msg = "IFTA gallons entry created."
        messages.success(self.request, msg)
        return redirect(self.success_url)


class IFTALogListView(LoginRequiredMixin, ListView):
    model = IFTAMileage
    template_name = "vehicles/ifta_log_list.html"
    context_object_name = "logs"
    paginate_by = 50


def ifta_report(request):
    """IFTA report view: filter by year and month and calculate taxes."""
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.get_full_path())

    year = request.GET.get("year")
    month = request.GET.get("month")
    context = {"year": year, "month": month, "summary": []}

    if year and month:
        try:
            year_int = int(year)
            m = int(month)
            if 1 <= m <= 12:
                entries = (
                    IFTAMileage.objects.filter(year=year_int, month=m)
                    .values("vehicle__id", "vehicle__registration_number", "state_code")
                    .annotate(
                        total_miles=Sum("miles"),
                        total_gallons=Sum("gallons"),
                    )
                    .order_by("vehicle__registration_number", "state_code")
                )

                summary = []
                for row in entries:
                    # TODO: IFTARate currently maps to quarter. We might need to map month->quarter if tax is quarterly.
                    q = (m - 1) // 3 + 1
                    rate_obj = IFTARate.objects.filter(
                        state_code=row["state_code"],
                        year=year_int,
                        quarter=q,
                    ).first()
                    rate = rate_obj.rate if rate_obj else None
                    summary.append(
                        {
                            **row,
                            "rate": rate,
                        }
                    )

                context["summary"] = summary
                
                months = {1:"January", 2:"February", 3:"March", 4:"April", 5:"May", 6:"June", 7:"July", 8:"August", 9:"September", 10:"October", 11:"November", 12:"December"}
                context["month_label"] = months.get(m, f"Month {m}")
                context["year"] = year_int
        except (ValueError, TypeError):
            pass

    return render(request, "vehicles/ifta_report.html", context)


class MaintenanceListView(LoginRequiredMixin, ListView):
    model = Maintenance
    template_name = "vehicles/maintenance_list.html"
    context_object_name = "logs"
    paginate_by = 50

    def get_queryset(self):
        # We process search/filter here if needed, then sort in python
        qs = super().get_queryset().select_related("vehicle")  # status/sorting read the vehicle of every row
        
        # Sort by HTTP GET params as well if provided
        sort_param = self.request.GET.get('sort', 'status')
        if sort_param == 'date':
            return sorted(qs, key=lambda x: str(x.date), reverse=True)
        elif sort_param == 'vehicle':
            return sorted(qs, key=lambda x: x.vehicle.chassis_number)
            
        # Default sort by status group then descending ID
        return sorted(qs, key=lambda x: (x.status_group[0], -x.id))


class MaintenanceCreateView(LoginRequiredMixin, CreateView):
    model = Maintenance
    form_class = MaintenanceForm
    template_name = "vehicles/maintenance_form.html"
    success_url = reverse_lazy("maintenance_list")


class MaintenanceUpdateView(LoginRequiredMixin, UpdateView):
    model = Maintenance
    form_class = MaintenanceForm
    template_name = "vehicles/maintenance_form.html"
    success_url = reverse_lazy("maintenance_list")


class MaintenanceDeleteView(ConfirmDeleteMixin, LoginRequiredMixin, DeleteView):
    delete_label = "maintenance log"
    model = Maintenance
    success_url = reverse_lazy("maintenance_list")

    def get_cancel_url(self):
        return reverse_lazy("maintenance_list")

    def get_object_label(self):
        return f"{self.object.vehicle} – {self.object.date:%m/%d/%Y}"

    def get_delete_text(self):
        kind = f" ({self.object.type})" if self.object.type else ""
        return f"Are you sure you want to permanently delete this maintenance record for {self.object.vehicle}{kind}?"


class IFTADeleteView(ConfirmDeleteMixin, LoginRequiredMixin, DeleteView):
    """Remove a wrong miles/gallons entry (QA-055). The monthly report is recalculated from the remaining rows."""

    delete_label = "IFTA entry"
    model = IFTAMileage
    success_url = reverse_lazy("ifta_log_list")

    def get_cancel_url(self):
        return reverse_lazy("ifta_log_list")


from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required
from .gomotive_client import get_client
from django.db import transaction

@login_required
def gomotive_vehicles_view(request):
    try:
        client = get_client()
        if not client.api_key:
            messages.warning(request, "GoMotive API key is not configured. Please add it in System Settings.")
            vehicles = []
        else:
            vehicles_response = client._get("vehicles")
            vehicles = vehicles_response.get("vehicles", []) if vehicles_response else []
    except Exception as e:
        messages.error(request, f"Failed to fetch vehicles from GoMotive: {str(e)}")
        vehicles = []

    return render(request, "vehicles/gomotive_vehicles.html", {"vehicles": vehicles})

@login_required
@require_POST
def sync_vehicle_gomotive(request, pk):
    vehicle = get_object_or_404(Vehicle, pk=pk)
    
    if not vehicle.gomotive_id:
        messages.error(request, f"Truck {vehicle.registration_number} has no GoMotive ID set. Add it on the truck's edit page first.")
        return redirect("vehicle_detail", pk=pk)

    try:
        client = get_client()
        odometer = client.fetch_odometer_reading(vehicle.gomotive_id)
        alerts = client.fetch_maintenance_alerts(vehicle.gomotive_id)

        with transaction.atomic():
            if odometer is not None:
                vehicle.current_odometer = odometer.odometer
                vehicle.save(update_fields=["current_odometer"])

            created_alerts = 0
            for alert in alerts:
                if alert.alert_id:
                    _, created = Maintenance.objects.update_or_create(
                        gomotive_alert_id=alert.alert_id,
                        defaults={
                            'vehicle': vehicle,
                            'cost': 0,
                            'service_provider': "GoMotive",
                            'type': alert.service_type,
                            'description': alert.description,
                            'mileage_at_service': alert.mileage_at_service or (vehicle.current_odometer or 0),
                            'next_service_mileage': alert.next_service_mileage,
                        }
                    )
                    if created:
                        created_alerts += 1
                else:
                    Maintenance.objects.create(
                        vehicle=vehicle,
                        cost=0,
                        service_provider="GoMotive",
                        type=alert.service_type,
                        description=alert.description,
                        mileage_at_service=alert.mileage_at_service or (vehicle.current_odometer or 0),
                        next_service_mileage=alert.next_service_mileage,
                    )
                    created_alerts += 1
            
            messages.success(request, f"Successfully synced data from GoMotive. Odometer updated. {created_alerts} new alerts added.")
            
    except Exception as e:
        messages.error(request, f"Failed to sync with GoMotive: {str(e)}")

    return redirect("vehicle_detail", pk=pk)
