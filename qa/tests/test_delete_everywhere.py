"""QA-055: every module can delete its records from the UI, with one confirm page, and history stays protected."""
import json
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from customers.models import Customer
from drivers.models import Driver, DriverDocument
from shipments.api import WHATSAPP_SECRET
from shipments.models import (
    Expense, FinancialStatement, Invoice, InvoiceLineItem, InvoiceStatus, Shipment, ShipmentStatus,
    WhatsAppLog, WhatsAppMessage,
)
from vehicles.models import IFTAMileage, Maintenance, Vehicle, VehicleDocument

from .base import QABase

BEARER = {"HTTP_AUTHORIZATION": f"Bearer {WHATSAPP_SECRET}"}


class DeleteBase(QABase):
    def shipment(self, booking="B1", status=ShipmentStatus.CONFIRMED, **kw):
        return Shipment.objects.create(customer=self.customer, date=date(2026, 1, 5), booking=booking, container="C1",
                                       seal="S1", amount=Decimal("400"), status=status, **kw)

    def invoice_for(self, shipment, status=InvoiceStatus.DRAFT):
        inv = Invoice.objects.create(customer=self.customer, invoice_date=date(2026, 1, 10), status=status)
        InvoiceLineItem.objects.create(invoice=inv, shipment=shipment, date_incurred=shipment.date, description="d",
                                       location="CHI", amount=Decimal("400"))
        return inv


class SimpleDeletes(DeleteBase):
    """Modules whose records can always be deleted: (url, factory, model)."""

    def cases(self):
        vehicle = Vehicle.objects.create(registration_number="T-202", model="579", chassis_number="1XKYD49X0LJ000002")
        driver = Driver.objects.create(name="Doc Driver", phone_number="+13125550177", license_number="LIC-077")
        return [
            ("expense", f"/expenses/{Expense.objects.create(date=date(2026, 1, 5), amount=Decimal('5')).pk}/delete/", Expense, "/expenses/"),
            ("maintenance", f"/vehicles/maintenance/{Maintenance.objects.create(vehicle=vehicle, cost=1, service_provider='x', description='d').pk}/delete/",
             Maintenance, "/vehicles/maintenance/"),
            ("ifta entry", f"/vehicles/ifta/logs/{IFTAMileage.objects.create(vehicle=vehicle, state_code='IL', month=1, year=2026, miles=Decimal('10')).pk}/delete/",
             IFTAMileage, "/vehicles/ifta/logs/"),
            ("driver document", f"/drivers/documents/{DriverDocument.objects.create(driver=driver, name='lic', document=SimpleUploadedFile('a.pdf', b'%PDF')).pk}/delete/",
             DriverDocument, f"/drivers/{driver.pk}/"),
            ("vehicle document", f"/vehicles/documents/{VehicleDocument.objects.create(vehicle=vehicle, name='reg', document=SimpleUploadedFile('b.pdf', b'%PDF')).pk}/delete/",
             VehicleDocument, f"/vehicles/{vehicle.pk}/"),
            ("shipment", f"/shipments/{self.shipment('B-free').pk}/delete/", Shipment, "/shipments/"),
            ("customer", f"/customers/{Customer.objects.create(name='Empty Co', abbreviation='EC', phone_number='+13125550188', email='e@e.example').pk}/delete/",
             Customer, "/customers/"),
            ("driver", f"/drivers/{Driver.objects.create(name='Idle Driver', phone_number='+13125550166', license_number='LIC-066').pk}/delete/",
             Driver, "/drivers/"),
            ("vehicle", f"/vehicles/{Vehicle.objects.create(registration_number='T-303', model='579', chassis_number='1XKYD49X0LJ000003').pk}/delete/",
             Vehicle, "/vehicles/"),
        ]

    def test_anonymous_users_can_neither_see_nor_delete(self):
        for label, url, model, _ in self.cases():
            with self.subTest(label):
                before = model.objects.count()
                self.assertEqual(self.client.get(url).status_code, 302)
                self.assertEqual(self.client.post(url).status_code, 302)
                self.assertEqual(model.objects.count(), before)

    def test_get_shows_the_shared_confirm_page_and_deletes_nothing(self):
        self.login()
        for label, url, model, _ in self.cases():
            with self.subTest(label):
                before = model.objects.count()
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200)
                self.assertTemplateUsed(r, "confirm_delete.html")
                self.assertContains(r, "Confirm Delete")
                self.assertEqual(model.objects.count(), before)

    def test_post_deletes_and_flashes_a_message(self):
        self.login()
        for label, url, model, _ in self.cases():
            with self.subTest(label):
                before = model.objects.count()
                r = self.client.post(url, follow=True)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(model.objects.count(), before - 1)
                self.assertTrue(any("deleted" in str(m) for m in r.context["messages"]))

    def test_posting_needs_the_csrf_token(self):
        self.login()
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        label, url, model, _ = self.cases()[0]
        before = model.objects.count()
        self.assertEqual(strict.post(url).status_code, 403)
        self.assertEqual(model.objects.count(), before)


class DeleteButtonsAreVisible(DeleteBase):
    def test_every_module_page_links_to_its_delete(self):
        self.login()
        shipment = self.shipment()
        expense = Expense.objects.create(date=date(2026, 1, 5), amount=Decimal("5"))
        log = Maintenance.objects.create(vehicle=self.vehicle, cost=1, service_provider="x", description="d")
        ifta = IFTAMileage.objects.create(vehicle=self.vehicle, state_code="IL", month=1, year=2026, miles=Decimal("1"))
        doc = DriverDocument.objects.create(driver=self.driver, name="lic", document=SimpleUploadedFile("a.pdf", b"%PDF"))
        stmt = FinancialStatement.objects.create(period_type="yearly", year=2025, month=0, start_date=date(2025, 1, 1),
                                                 end_date=date(2025, 12, 31))
        pages = {
            "/customers/": f"/customers/{self.customer.pk}/delete/",
            f"/customers/{self.customer.pk}/": f"/customers/{self.customer.pk}/delete/",
            "/shipments/": f"/shipments/{shipment.pk}/delete/",
            f"/shipments/{shipment.pk}/": f"/shipments/{shipment.pk}/delete/",
            "/drivers/": f"/drivers/{self.driver.pk}/delete/",
            f"/drivers/{self.driver.pk}/": f"/drivers/documents/{doc.pk}/delete/",
            "/vehicles/": f"/vehicles/{self.vehicle.pk}/delete/",
            f"/vehicles/{self.vehicle.pk}/": f"/vehicles/{self.vehicle.pk}/delete/",
            "/expenses/": f"/expenses/{expense.pk}/delete/",
            "/vehicles/maintenance/": f"/vehicles/maintenance/{log.pk}/delete/",
            "/vehicles/ifta/logs/": f"/vehicles/ifta/logs/{ifta.pk}/delete/",
            "/reports/financial/saved/": f"/reports/financial/saved/{stmt.pk}/delete/",
        }
        for page, link in pages.items():
            with self.subTest(page=page):
                self.assertContains(self.client.get(page), f'"{link}"')
        self.assertContains(self.client.get(f"/drivers/{self.driver.pk}/"), f"/drivers/{self.driver.pk}/delete/")


class History(DeleteBase):
    def setUp(self):
        super().setUp()
        self.login()

    def assert_refused(self, url, model, pk, redirect_to, words):
        r = self.client.post(url, follow=True)
        self.assertTrue(model.objects.filter(pk=pk).exists())
        self.assertEqual(r.redirect_chain[-1][0], redirect_to)
        text = " ".join(str(m) for m in r.context["messages"])
        for word in words:
            self.assertIn(word, text)

    def test_customer_with_shipments_or_invoices_is_kept_and_explained(self):
        self.shipment()
        self.assert_refused(f"/customers/{self.customer.pk}/delete/", Customer, self.customer.pk,
                            f"/customers/{self.customer.pk}/", ["cannot be deleted", "shipments"])

    def test_driver_with_shipments_is_kept(self):
        self.shipment(driver=self.driver)
        self.assert_refused(f"/drivers/{self.driver.pk}/delete/", Driver, self.driver.pk, f"/drivers/{self.driver.pk}/", ["Inactive"])

    def test_vehicle_with_history_is_kept(self):
        Maintenance.objects.create(vehicle=self.vehicle, cost=1, service_provider="x", description="d")
        self.assert_refused(f"/vehicles/{self.vehicle.pk}/delete/", Vehicle, self.vehicle.pk, f"/vehicles/{self.vehicle.pk}/", ["Retired"])

    def test_shipment_on_an_invoice_is_kept_until_removed_from_it(self):
        s = self.shipment(status=ShipmentStatus.INVOICED)
        inv = self.invoice_for(s)
        self.assert_refused(f"/shipments/{s.pk}/delete/", Shipment, s.pk, f"/shipments/{s.pk}/", [f"invoice #{inv.pk}"])
        self.assertEqual(InvoiceLineItem.objects.filter(invoice=inv, shipment=s).count(), 1)

    def test_only_draft_invoices_can_be_deleted_and_shipments_are_restored(self):
        s = self.shipment(status=ShipmentStatus.INVOICED)
        sent = self.invoice_for(s, status=InvoiceStatus.SENT)
        self.client.post(f"/invoices/{sent.pk}/delete/")
        self.assertTrue(Invoice.objects.filter(pk=sent.pk).exists())
        sent.status = InvoiceStatus.DRAFT
        sent.save()
        self.client.post(f"/invoices/{sent.pk}/delete/")
        self.assertFalse(Invoice.objects.filter(pk=sent.pk).exists())
        s.refresh_from_db()
        self.assertEqual(s.status, ShipmentStatus.CONFIRMED)


class SavedStatements(DeleteBase):
    def make(self):
        return FinancialStatement.objects.create(period_type="monthly", year=2026, month=1, start_date=date(2026, 1, 1),
                                                 end_date=date(2026, 1, 31), revenue=Decimal("100"))

    def test_page_lists_statements_and_needs_login(self):
        stmt = self.make()
        self.assertEqual(self.client.get("/reports/financial/saved/").status_code, 302)
        self.login()
        self.assertContains(self.client.get("/reports/financial/saved/"), "Monthly statement 2026-01")
        self.assertContains(self.client.get("/"), "/reports/financial/saved/")  # sidebar link
        self.assertTrue(FinancialStatement.objects.filter(pk=stmt.pk).exists())

    def test_delete_is_post_only_and_removes_the_row(self):
        stmt = self.make()
        url = f"/reports/financial/saved/{stmt.pk}/delete/"
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertTrue(FinancialStatement.objects.filter(pk=stmt.pk).exists())  # anonymous: login redirect, nothing deleted
        self.login()
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertTrue(FinancialStatement.objects.filter(pk=stmt.pk).exists())
        r = self.client.post(url, follow=True)
        self.assertFalse(FinancialStatement.objects.filter(pk=stmt.pk).exists())
        self.assertTrue(any("deleted" in str(m) for m in r.context["messages"]))


class WhatsAppPurge(DeleteBase):
    URL = "/shipments/api/whatsapp/purge/"

    def post(self, payload, client=None, **extra):
        body = payload if isinstance(payload, str) else json.dumps(payload)
        return (client or self.client).post(self.URL, data=body, content_type="application/json", **extra)

    def setUp(self):
        super().setUp()
        WhatsAppLog.objects.create(level="info", message="a")
        WhatsAppLog.objects.create(level="error", message="b")
        self.shipment_obj = self.shipment()
        WhatsAppMessage.objects.create(raw_text="one", dedupe_key="k1", shipment=self.shipment_obj)
        WhatsAppMessage.objects.create(raw_text="two", dedupe_key="k2")

    def test_refused_without_login_or_the_secret(self):
        self.assertEqual(self.post({"target": "logs"}).status_code, 401)
        self.assertEqual(self.post({"target": "logs"}, HTTP_AUTHORIZATION="Bearer wrong").status_code, 401)
        self.assertEqual(WhatsAppLog.objects.count(), 2)
        self.assertEqual(WhatsAppMessage.objects.count(), 2)

    def test_csrf_is_enforced_for_a_browser_session(self):
        strict = Client(enforce_csrf_checks=True, raise_request_exception=False)
        strict.force_login(self.user)
        self.assertEqual(self.post({"target": "logs"}, client=strict).status_code, 401)  # same answer as every API view
        self.assertEqual(WhatsAppLog.objects.count(), 2)
        strict.get("/auth/login/")
        token = strict.cookies["csrftoken"].value
        self.assertEqual(self.post({"target": "logs"}, client=strict, HTTP_X_CSRFTOKEN=token).status_code, 200)

    def test_only_the_two_known_targets_are_accepted(self):
        self.login()
        for bad in ({"target": "shipments"}, {"target": None}, {}, [], "nope", {"target": ["logs"]}):
            with self.subTest(bad=bad):
                self.assertEqual(self.post(bad).status_code, 400)
        self.assertEqual(WhatsAppLog.objects.count(), 2)
        self.assertEqual(WhatsAppMessage.objects.count(), 2)
        self.assertEqual(Shipment.objects.count(), 1)

    def test_clearing_the_log_leaves_one_note_and_the_messages(self):
        self.login()
        r = self.post({"target": "logs"})
        self.assertEqual((r.status_code, r.json()["deleted"]), (200, 2))
        self.assertEqual(list(WhatsAppLog.objects.values_list("message", flat=True)), ["Activity log cleared (2 entries)"])
        self.assertEqual(WhatsAppMessage.objects.count(), 2)

    def test_deleting_messages_keeps_the_shipments_made_from_them(self):
        self.login()
        r = self.post({"target": "messages"}, **BEARER)
        self.assertEqual((r.status_code, r.json()["deleted"]), (200, 2))
        self.assertEqual(WhatsAppMessage.objects.count(), 0)
        self.assertTrue(Shipment.objects.filter(pk=self.shipment_obj.pk).exists())

    def test_settings_page_has_both_buttons(self):
        self.login()
        r = self.client.get("/shipments/settings/whatsapp/")
        self.assertContains(r, 'data-purge="logs"')
        self.assertContains(r, 'data-purge="messages"')
