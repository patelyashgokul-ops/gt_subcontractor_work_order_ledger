from unittest.mock import patch

from lxml import etree

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from . import test_billing
from .common import LedgerCase, MODULE


@tagged("post_install", "-at_install")
class TestReporting(LedgerCase):
    def test_evidence_metadata_generated_after_form_validation(self):
        for view, metadata in (("certificate_form", ("digest",)), ("claim_form", ("name", "digest"))):
            arch = etree.fromstring(self.env.ref(MODULE + view).arch_db.encode())
            evidence, = arch.xpath("//field[@name='evidence_ids']/list")
            for field in metadata:
                node, = evidence.xpath("field[@name=$field]", field=field)
                self.assertEqual(node.get("required"), "0", (view, field))
            document, = evidence.xpath("field[@name='document']")
            self.assertNotEqual(document.get("required"), "0")

    for method in ("draft", "approve", "review", "attach", "claim", "reserve", "submit", "upload", "release", "move"):
        locals()[method] = getattr(test_billing.TestBilling, method)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.country_id = cls.env.ref("base.us")
        cls.env["account.chart.template"].try_loading("generic_coa", cls.company)
        cls.company.currency_id = cls.inr
        cls.service.company_id = cls.company

    def setUp(self):
        super().setUp()
        for role in ("engineer", "manager", "admin", "accountant", "reviewer"):
            setattr(self, role, self.user(role, True))
        self.c = self.contract()
        self.o = self.order(self.c)
        self.p = self.package(self.o)
        self.c.action_prepare()
        self.Cert = self.env["gt.swol.certificate"]
        self.Claims = self.allowed(self.env["gt.swol.claim"], self.accountant)
        self.b = self.approve(self.draft("A", 5000))
        self.first = self.reserve(self.claim("RA-001", 3000)).with_env(self.env)
        self.file = self.env["gt.swol.billing.evidence"].create(dict(
            contract_id=self.c.id, document=dict(filename="supplier.txt", content="c2l0ZQ==")))
        self.filters = dict(company=self.company.id, currency=self.inr.id, contract=self.c.id)

    def test_billing_count_and_ledger_reads(self):
        def check(expected):
            for scope in (self.c, self.o, self.p):
                self.assertEqual(scope.awaiting_billing, expected, scope._name)

        check(0)
        self.c.action_activate()
        with patch.object(type(self.first), "_ready", side_effect=AssertionError("Unexpected preflight")):
            for scope in (self.c, self.o, self.p):
                self.assertEqual(scope.net_billed, 0)
        check(1)
        self.c.action_hold()
        check(0)
        self.c.action_resume()
        check(1)
        self.first.action_create_bill()
        check(0)
        self.first.action_cancel_bill("Reissue required", self.file.id)
        check(0)

    def test_position(self):
        center = self.c.control_center
        self.assertEqual(center(self.filters)["prepared"], 1)
        self.assertFalse(center(self.filters)["totals"]["contracted"])
        self.c.action_activate()
        self.assertEqual(center(self.filters)["queues"]["ready"]["count"], 1)
        self.assertIn(self.first, self.Claims.search([("ready_to_bill", "=", True)]))
        self.c.action_hold()
        self.assertFalse(center(self.filters)["totals"]["ready"])
        self.assertFalse(self.Claims.search([("ready_to_bill", "=", True)]))
        self.c.action_resume()
        bill = self.move(self.first.action_create_bill())
        self.assertEqual(center(self.filters)["totals"]["draft"], 360000)
        bill.action_post()
        for qty in (500, 2500):
            self.move(self.first.action_credit("CR" + str(qty), "Review", self.file.id,
                                               bill.invoice_line_ids.id, qty)).action_post()
            if qty == 500:
                issue = self.submit(self.claim("EXCESS", 2500))
                with self.assertRaises(ValidationError):
                    issue.action_approve()
                data = center(self.filters)
                self.assertEqual(data["issues"][0]["exposure"], 60000)
                self.assertEqual(data["project"][0]["completion"], 50)
                self.assertEqual(data["vendor"][0]["net"], 300000)
                for key, amount in dict(contracted=1200000, certified=600000, protected=360000, available=240000,
                                        gross=360000, credits=60000, net=300000, gap=60000, certified_gap=300000,
                                        active=1, issues=1).items():
                    self.assertEqual(data["totals"][key], amount, key)
                for key, records in (("packages", self.p), ("claims", issue), ("ledger", self.c),
                                     ("issues", issue.exception_ids), ("net", self.first.attempt_ids.move_ids)):
                    action = center(self.filters, key)
                    self.assertEqual(set(self.env[action["res_model"]].search(action["domain"]).ids), set(records.ids))
        self.move(self.first.action_replace_bill("INV2", "Review", self.file.id)).action_post()
        totals = center(self.filters)["totals"]
        self.assertEqual([totals[k] for k in ("gross", "credits", "net", "protected")],
                         [720000, 360000, 360000, 360000])
        self.assertFalse(self.p.discrepancy)
        self.assertEqual(self.p.available_claim_qty, 2000)
        self.assertEqual(self.p.export_data(["net_billed"])["datas"][0][0], 360000)

    def test_access_and_reports(self):
        self.c.action_activate()
        self.b.active = False
        self.assertEqual(self.c.control_center(self.filters)["totals"]["certified"], 600000)
        for bad in ({"company": -1}, {"company": True}, {"project": -1}, {"vendor": -1}, {"currency": -1},
                    {"contract": -1}, {"state": "unknown"}, {"domain": []}, []):
            self.denied(self.c.control_center, bad)
        self.denied(self.c.control_center, self.filters, "ready", -1)
        self.denied(self.allowed(self.c, self.user("")).control_center)
        officer = self.allowed(self.c, self.user("officer"))
        self.assertFalse(officer.control_center()["native"])
        self.denied(officer.control_center, {}, "net")
        for name, doc in (("certificate", self.b), ("claim", self.first), ("contract", self.c)):
            report = self.env["report." + MODULE + name + "_pdf"]
            self.denied(self.allowed(report, self.admin, self.other)._get_report_values, doc.ids)
            self.denied(report._get_report_values, doc.ids + [-1])
            self.assertEqual(report._get_report_values(doc.ids)["docs"], doc)
            html, _ = self.env["ir.actions.report"]._render_qweb_html(MODULE + name + "_pdf", doc.ids)
            self.assertIn(doc.name.encode(), html)
        self.assertIsNone(officer.env["report." + MODULE + "claim_pdf"]._get_report_values(
            self.first.ids)["history"][self.first.id])

    def test_events_and_release(self):
        self.c.action_activate()
        draft = self.draft("B", 4800, self.b)
        with self.assertRaises(ValidationError):
            self.env["report." + MODULE + "certificate_pdf"]._get_report_values(draft.ids)
        self.approve(draft)
        self.release(self.first)
        self.assertEqual(self.first.allocation_ids.protected_qty, 0)
        self.assertEqual(self.first.allocation_ids.released_amount, 360000)
        self.assertEqual(self.first.approved_amount, 360000)
        rows = self.env["report." + MODULE + "contract_pdf"]._get_report_values(self.c.ids)["history"][self.c.id]
        self.assertEqual(rows["events"].mapped("certified_delta_qty"), [5000, -200])
        self.assertEqual(self.c.control_center(self.filters)["totals"]["available"], 576000)

    def test_units_currency_and_export(self):
        self.c.action_activate()
        unit = self.env.ref("uom.product_uom_unit")
        usd = self.env.ref("base.USD")
        usd.active = True
        for currency in (self.inr, usd):
            product = self.env["product.product"].create(dict(
                name="Inspection", type="service", company_id=self.company.id,
                uom_id=unit.id, purchase_method="purchase"))
            po = self.env["purchase.order"].create(dict(
                company_id=self.company.id, partner_id=self.vendor.id, currency_id=currency.id))
            line = self.env["purchase.order.line"].create(dict(
                order_id=po.id, product_id=product.id, product_qty=10,
                price_unit=30000, uom_id=unit.id, tax_ids=[Command.clear()]))
            po.button_confirm()
            contract = self.contract(purchase_order_id=po.id)
            package = self.package(self.order(contract), purchase_line_id=line.id, name="=1+1")
            contract.action_prepare()
            contract.action_activate()
            self.assertEqual(package.export_data(["name"])["datas"][0][0], "'=1+1")
        result = self.c.control_center(dict(project=self.project.id, currency=self.inr.id))
        self.assertEqual(result["project"][0]["completion"], 40)
        self.assertEqual(result["vendor"][0]["contracted"], 1500000)
        self.assertFalse(any("qty" in key for key in result["totals"]))
        self.assertEqual(self.c.control_center(dict(currency=usd.id))["totals"]["contracted"], 300000)
        self.denied(self.c.control_center, dict(currency=usd.id, contract=self.c.id))

    def test_cancelled_draft_and_discrepancy(self):
        self.c.action_activate()
        self.first.action_create_bill()
        self.first.action_cancel_bill("Supplier correction", self.file.id)
        data = self.c.control_center(self.filters)
        for key in ("draft", "gross", "net", "ready"):
            self.assertEqual(data["totals"][key], 0)
        # Simulate a bad commercial total only in the nonstored compute cache.
        # No event, accounting document or commercial snapshot is changed.
        def inconsistent(records):
            for record in records:
                record.amount_untaxed = 1

        with patch.object(type(self.p), "_amount", inconsistent):
            self.p.invalidate_recordset(["amount_untaxed", "discrepancy"])
            self.assertTrue(self.p.discrepancy)
            self.assertEqual(self.p.certified_amount_untaxed, 600000)
