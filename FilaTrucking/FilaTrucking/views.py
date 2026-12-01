import logging
from datetime import date
from calendar import month_name, monthrange

from decimal import Decimal

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import Max, Sum
from django.shortcuts import get_object_or_404, render

from celery.schedules import crontab

from django.views.decorators.http import require_POST
from shipments.models import Expense, ExpenseCategory, FinancialStatement, Invoice, InvoiceStatus, Shipment, ShipmentStatus
from vehicles.models import Maintenance, Vehicle
from shipments.tasks import generate_monthly_statement
from vehicles.tasks import sync_gomotive_data
from django.shortcuts import redirect
from django.contrib import messages
from django.utils import timezone

from .params import int_param

logger = logging.getLogger(__name__)


@login_required
def protected_media(request, path):
    """Serve an uploaded file (driver licences, receipts, vehicle photos) to logged-in users only.

    nginx used to serve /media/ straight from disk with no authentication, so anyone who knew or guessed a
    file name could download a driver's licence (QA-023). The path is resolved with safe_join (no ../ escapes).
    """
    from django.http import FileResponse, Http404
    from django.utils._os import safe_join
    from django.core.exceptions import SuspiciousFileOperation
    import mimetypes
    import os

    try:
        full_path = safe_join(settings.MEDIA_ROOT, path)
    except (SuspiciousFileOperation, ValueError):
        raise Http404("Not found")
    if not os.path.isfile(full_path):
        raise Http404("Not found")

    content_type, _ = mimetypes.guess_type(full_path)
    inline_ok = content_type in ("application/pdf", "image/png", "image/jpeg", "image/webp")
    response = FileResponse(open(full_path, "rb"), content_type=content_type or "application/octet-stream",
                            as_attachment=not inline_ok)
    response["Cache-Control"] = "private, max-age=3600"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def format_crontab(schedule):
    """Format a crontab schedule into a human-readable string."""
    if not isinstance(schedule, crontab):
        return str(schedule)

    crontab_str = str(schedule)

    month_names = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

    parts = []

    import re
    match = re.match(r"<crontab: (\d+) (\d+) (\d+|\*) (\d+|\*) (\d+|\*)", crontab_str)
    if match:
        minute, hour, dom, moy, dow = match.groups()
        parts.append(f"{int(hour):02d}:{int(minute):02d}")
        if dom != "*":
            parts.append(f"day {dom}")
        if moy != "*":
            try:
                m = int(moy)
                if 1 <= m <= 12:
                    parts.append(month_names[m])
            except ValueError:
                pass

    return " ".join(parts) if parts else "Daily"


@login_required
def dashboard(request):
    """Central dashboard with financial stats, shipment status, and maintenance alerts."""
    today = timezone.localdate()
    year = today.year
    month = today.month

    # Current month date range
    _, last_day = monthrange(year, month)
    start_date = date(year, month, 1)
    end_date = date(year, month, last_day)

    # Revenue for current month (sum of invoiced totals in range)
    invoices = _paid_invoices_in_range(start_date, end_date)
    revenue = invoices.aggregate(total=Sum("total_amount"))["total"] or Decimal("0")

    # Shipment stats
    active_shipments_count = Shipment.objects.filter(
        status=ShipmentStatus.CONFIRMED
    ).count()
    pending_review_count = Shipment.objects.filter(
        status=ShipmentStatus.PENDING_REVIEW
    ).count()

    # Pending invoices: drafts + sent
    open_invoices_count = Invoice.objects.filter(
        status__in=[InvoiceStatus.DRAFT, InvoiceStatus.SENT]
    ).count()

    # Maintenance alerts: vehicles within 500 miles of next service
    maintenance_alerts = []
    alert_threshold = 500

    # For each vehicle, look at the latest maintenance record with next_service_mileage
    latest_maintenance = (
        Maintenance.objects.filter(next_service_mileage__isnull=False)
        .values("vehicle_id")
        .annotate(latest_id=Max("id"))
    )
    latest_ids = [row["latest_id"] for row in latest_maintenance]
    maintenance_qs = (
        Maintenance.objects.filter(id__in=latest_ids)
        .select_related("vehicle")
        .order_by("vehicle__registration_number")
    )

    for entry in maintenance_qs:
        vehicle = entry.vehicle
        if vehicle.current_odometer is None or entry.next_service_mileage is None:
            continue
        miles_to_service = entry.next_service_mileage - vehicle.current_odometer
        if miles_to_service <= alert_threshold:
            maintenance_alerts.append(
                {
                    "vehicle": vehicle,
                    "miles_to_service": miles_to_service,
                    "overdue": miles_to_service < 0,   # shown as "15,000 miles overdue", not "-15000 miles remaining" (QA-047)
                    "miles_abs": abs(miles_to_service),
                    "next_service_mileage": entry.next_service_mileage,
                    "last_service_mileage": entry.mileage_at_service,
                }
            )

    # Schedule overview from Celery beat schedule
    beat_schedule = getattr(settings, "CELERY_BEAT_SCHEDULE", {}) or {}
    schedule_rows = []
    label_map = {
        "monthly-financial-statement": "Monthly statement",
        "yearly-financial-statement": "Yearly statement",
        "recurring-invoices": "Recurring invoices",
        "ifta-deadline-reminders": "IFTA reminders",
        "gomotive-nightly-sync": "GoMotive nightly sync",
        "prune-whatsapp-data": "WhatsApp data cleanup",
    }
    for key, value in beat_schedule.items():
        schedule_rows.append(
            {
                "key": key,
                "label": label_map.get(key, key.replace("-", " ").title()),
                "task": value.get("task"),
                "schedule": format_crontab(value.get("schedule")),
            }
        )

    context = {
        "revenue_this_month": revenue,
        "active_shipments_count": active_shipments_count,
        "pending_review_count": pending_review_count,
        "open_invoices_count": open_invoices_count,
        "maintenance_alerts": maintenance_alerts,
        "schedule_rows": schedule_rows,
    }
    return render(request, "dashboard.html", context)


def _queue_task(request, task, ok_message, **task_kwargs):
    """Queue a Celery task without hanging or crashing the web worker when the broker is down (QA-008)."""
    try:
        task.apply_async(kwargs=task_kwargs or None, retry=True, retry_policy={"max_retries": 1, "interval_start": 0, "interval_max": 0.5})
        messages.success(request, ok_message)
    except Exception:  # kombu.OperationalError, redis ConnectionError, ...
        logger.exception("Could not queue %s", getattr(task, "name", task))
        messages.error(request, "The background worker is not reachable, so the job was not started. "
                                "Check that the celery-worker and redis containers are running.")
    return redirect('dashboard')


@login_required
def test_report(request):
    """Trigger the monthly report task manually."""
    today = timezone.localdate()  # the scheduled run reports last month; the manual button reports the current one
    return _queue_task(request, generate_monthly_statement, "Monthly statement generation triggered.",
                       year=today.year, month=today.month)


@login_required
def test_sync_schedule(request):
    """Trigger the GoMotive sync task manually."""
    return _queue_task(request, sync_gomotive_data, "GoMotive sync triggered.")


# ── CSV-style statement columns ──
# (ExpenseCategory value, snake_case_key, display_label). Columns are grouped by the expense's real category field (QA-037):
# they used to be found by searching the free-text notes for "Imported: <label>", so expenses typed in through the
# app (or imported through the web form) never showed up in any column.
CSV_CATEGORIES = [
    (ExpenseCategory.IRP, "irp", "IRP"),
    (ExpenseCategory.PARKING, "parking", "Parking"),
    (ExpenseCategory.MAINTENANCE, "on_site", "On Site"),
    (ExpenseCategory.TRUCK, "truck", "Truck"),
    (ExpenseCategory.CHECK_CHARGE, "check_charge", "Check Charge"),
    (ExpenseCategory.INSURANCE, "insurance", "Insurance"),
    (ExpenseCategory.TOLL, "toll", "Toll"),
    (ExpenseCategory.FUEL, "fuel", "Fuel"),
    (ExpenseCategory.OTHER, "other_exp", "Other"),
    (ExpenseCategory.CHASSIS, "chassis", "Chassis"),
]


def _sum_by_category(expenses_qs, category) -> Decimal:
    """Sum the expenses of one category."""
    return (
        expenses_qs.filter(category=category)
        .aggregate(t=Sum("amount"))["t"]
        or Decimal("0")
    )


def _build_category_totals(expenses_qs) -> list[tuple[str, str, Decimal]]:
    """Return [(display_label, snake_key, value), ...] for each CSV category."""
    return [
        (display, key, _sum_by_category(expenses_qs, category))
        for category, key, display in CSV_CATEGORIES
    ]


def _category_dict(expenses_qs) -> dict[str, Decimal]:
    """Return {snake_key: value} for template row merging."""
    return {
        key: _sum_by_category(expenses_qs, category)
        for category, key, _ in CSV_CATEGORIES
    }


def _paid_invoices_in_range(start_date, end_date):
    return Invoice.objects.filter(
        status=InvoiceStatus.PAID,
        paid_at__range=(start_date, end_date),
    )


@login_required
def saved_statements(request):
    """Stored statement snapshots written by the scheduled tasks, with a Delete button each (QA-055)."""
    return render(request, "reports/saved_statements.html", {"statements": FinancialStatement.objects.all()})


@login_required
@require_POST
def saved_statement_delete(request, pk):
    statement = get_object_or_404(FinancialStatement, pk=pk)
    label = str(statement)
    statement.delete()
    messages.success(request, f"{label} deleted. The scheduler recreates it on its next run for that period.")
    return redirect("saved_statements")


@login_required
def monthly_statement(request):
    """Monthly financial statement matching the CSV layout."""
    today = timezone.localdate()
    year = int_param(request, "year", today.year, 2000, 2100)
    month = int_param(request, "month", today.month, 1, 12)

    _, last_day = monthrange(year, month)
    start_date = date(year, month, 1)
    end_date = date(year, month, last_day)

    # Revenue from invoices (deposits)
    invoices = _paid_invoices_in_range(start_date, end_date)
    revenue = invoices.aggregate(total=Sum("total_amount"))["total"] or Decimal("0")

    # Expenses
    expenses = Expense.objects.filter(date__range=(start_date, end_date))
    total_expenses = expenses.aggregate(total=Sum("amount"))["total"] or Decimal("0")

    # Granular category breakdown (CSV columns)
    category_totals = _build_category_totals(expenses)

    net_profit = revenue - total_expenses

    # Driver pay from confirmed shipments
    driver_pay_breakdown = (
        Expense.objects.filter(
            date__range=(start_date, end_date),
            category=ExpenseCategory.DRIVER,
        )
        .values("driver__name")
        .annotate(total=Sum("amount"))
        .order_by("driver__name")
    )
    driver_pay = sum(row["total"] or Decimal("0") for row in driver_pay_breakdown)

    # Transaction log: daily rows
    all_dates = sorted(
        set(expenses.values_list("date", flat=True))
        | set(invoices.values_list("paid_at", flat=True))
    )
    transaction_rows = []
    for d in all_dates:
        day_invoices = invoices.filter(paid_at=d)
        deposit_total = day_invoices.aggregate(t=Sum("total_amount"))["t"] or Decimal("0")
        deposit_from = ", ".join(
            day_invoices.values_list("customer__name", flat=True).distinct()
        ) or "-"

        day_expenses = expenses.filter(date=d)
        row = {"date": d, "deposit": deposit_total, "deposit_from": deposit_from}
        for category, key, _ in CSV_CATEGORIES:
            row[key] = _sum_by_category(day_expenses, category)
        row["pay"] = Decimal("0")
        row["pay_to"] = "-"
        transaction_rows.append(row)

    month_choices = [(m, month_name[m]) for m in range(1, 13)]

    context = {
        "year": year,
        "month": month,
        "start_date": start_date,
        "end_date": end_date,
        "revenue": revenue,
        "total_expenses": total_expenses,
        "net_profit": net_profit,
        "category_totals": category_totals,
        "driver_pay": driver_pay,
        "driver_pay_breakdown": driver_pay_breakdown,
        "transaction_rows": transaction_rows,
        "month_choices": month_choices,
    }
    return render(request, "reports/monthly_statement.html", context)


@login_required
def yearly_statement(request):
    """Yearly financial statement – per-month per-category grid matching the CSV."""
    today = timezone.localdate()
    year = int_param(request, "year", today.year, 2000, 2100)

    start_date = date(year, 1, 1)
    end_date = date(year, 12, 31)

    invoices = _paid_invoices_in_range(start_date, end_date)
    total_revenue = invoices.aggregate(total=Sum("total_amount"))["total"] or Decimal("0")

    expenses = Expense.objects.filter(date__range=(start_date, end_date))
    total_expenses = expenses.aggregate(total=Sum("amount"))["total"] or Decimal("0")

    net_profit = total_revenue - total_expenses

    monthly_rows = []
    col_totals = {key: Decimal("0") for _, key, _ in CSV_CATEGORIES}
    col_totals["pay"] = Decimal("0")
    col_totals["deposit"] = Decimal("0")

    for m in range(1, 13):
        _, ld = monthrange(year, m)
        ms = date(year, m, 1)
        me = date(year, m, ld)
        m_exp = expenses.filter(date__range=(ms, me))
        m_inv = invoices.filter(paid_at__range=(ms, me))

        deposit = m_inv.aggregate(t=Sum("total_amount"))["t"] or Decimal("0")
        pay = (
            expenses.filter(category=ExpenseCategory.IRP)
            .aggregate(t=Sum("amount"))["t"]
            or Decimal("0")
        )
        cats = _category_dict(m_exp)

        m_total_exp = m_exp.aggregate(t=Sum("amount"))["t"] or Decimal("0")

        row = {
            "month": m,
            "label": month_name[m],
            "deposit": deposit,
            "pay": pay,
            "total_expenses": m_total_exp,
            "profit": deposit - m_total_exp,
        }
        row.update(cats)
        monthly_rows.append(row)

        for _, key, _ in CSV_CATEGORIES:
            col_totals[key] += cats[key]
        col_totals["pay"] += pay
        col_totals["deposit"] += deposit

    context = {
        "year": year,
        "start_date": start_date,
        "end_date": end_date,
        "total_revenue": total_revenue,
        "total_expenses": total_expenses,
        "net_profit": net_profit,
        "monthly_rows": monthly_rows,
        "col_totals": col_totals,
        "csv_categories": CSV_CATEGORIES,
    }
    return render(request, "reports/yearly_statement.html", context)


try:
    from weasyprint import HTML
except (ImportError, OSError):
    HTML = None


@login_required
def monthly_statement_pdf(request):
    """PDF export for the monthly statement."""
    if HTML is None:
        return render(
            request,
            "reports/monthly_statement_pdf.html",
            {"error": "WeasyPrint not installed. Cannot generate PDF."},
        )

    today = timezone.localdate()
    year = int_param(request, "year", today.year, 2000, 2100)
    month = int_param(request, "month", today.month, 1, 12)

    _, last_day = monthrange(year, month)
    start_date = date(year, month, 1)
    end_date = date(year, month, last_day)

    invoices = _paid_invoices_in_range(start_date, end_date)
    revenue = invoices.aggregate(total=Sum("total_amount"))["total"] or Decimal("0")

    expenses = Expense.objects.filter(date__range=(start_date, end_date))
    total_expenses = expenses.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    net_profit = revenue - total_expenses
    category_totals = _build_category_totals(expenses)

    driver_pay_breakdown = (
        Expense.objects.filter(
            date__range=(start_date, end_date),
            category=ExpenseCategory.DRIVER,
        )
        .values("driver__name")
        .annotate(total=Sum("amount"))
        .order_by("driver__name")
    )
    driver_pay = sum(row["total"] or Decimal("0") for row in driver_pay_breakdown)

    context = {
        "year": year,
        "month": month,
        "start_date": start_date,
        "end_date": end_date,
        "revenue": revenue,
        "total_expenses": total_expenses,
        "net_profit": net_profit,
        "category_totals": category_totals,
        "driver_pay": driver_pay,
        "driver_pay_breakdown": driver_pay_breakdown,
    }

    html_string = render(request, "reports/monthly_statement_pdf.html", context).content.decode(
        "utf-8"
    )
    html = HTML(string=html_string, base_url=request.build_absolute_uri("/"))
    pdf = html.write_pdf()

    from django.http import HttpResponse

    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="Monthly_Statement_{year}_{month:02d}.pdf"'
    )
    return response


@login_required
def yearly_statement_pdf(request):
    """PDF export for the yearly statement."""
    if HTML is None:
        return render(
            request,
            "reports/yearly_statement_pdf.html",
            {"error": "WeasyPrint not installed. Cannot generate PDF."},
        )

    today = timezone.localdate()
    year = int_param(request, "year", today.year, 2000, 2100)

    start_date = date(year, 1, 1)
    end_date = date(year, 12, 31)

    invoices = _paid_invoices_in_range(start_date, end_date)
    total_revenue = invoices.aggregate(total=Sum("total_amount"))["total"] or Decimal("0")

    expenses = Expense.objects.filter(date__range=(start_date, end_date))
    total_expenses = expenses.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    net_profit = total_revenue - total_expenses

    monthly_rows = []
    col_totals = {key: Decimal("0") for _, key, _ in CSV_CATEGORIES}
    col_totals["pay"] = Decimal("0")
    col_totals["deposit"] = Decimal("0")

    for m in range(1, 13):
        _, ld = monthrange(year, m)
        ms = date(year, m, 1)
        me = date(year, m, ld)
        m_exp = expenses.filter(date__range=(ms, me))
        m_inv = invoices.filter(paid_at__range=(ms, me))

        deposit = m_inv.aggregate(t=Sum("total_amount"))["t"] or Decimal("0")
        pay = (
            expenses.filter(category=ExpenseCategory.IRP)
            .aggregate(t=Sum("amount"))["t"]
            or Decimal("0")
        )
        cats = _category_dict(m_exp)
        m_total_exp = m_exp.aggregate(t=Sum("amount"))["t"] or Decimal("0")

        row = {
            "month": m,
            "label": month_name[m],
            "deposit": deposit,
            "pay": pay,
            "total_expenses": m_total_exp,
            "profit": deposit - m_total_exp,
        }
        row.update(cats)
        monthly_rows.append(row)

        for _, key, _ in CSV_CATEGORIES:
            col_totals[key] += cats[key]
        col_totals["pay"] += pay
        col_totals["deposit"] += deposit

    context = {
        "year": year,
        "start_date": start_date,
        "end_date": end_date,
        "total_revenue": total_revenue,
        "total_expenses": total_expenses,
        "net_profit": net_profit,
        "monthly_rows": monthly_rows,
        "col_totals": col_totals,
        "csv_categories": CSV_CATEGORIES,
    }

    html_string = render(request, "reports/yearly_statement_pdf.html", context).content.decode(
        "utf-8"
    )
    html = HTML(string=html_string, base_url=request.build_absolute_uri("/"))
    pdf = html.write_pdf()

    from django.http import HttpResponse

    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="Yearly_Statement_{year}.pdf"'
    return response
