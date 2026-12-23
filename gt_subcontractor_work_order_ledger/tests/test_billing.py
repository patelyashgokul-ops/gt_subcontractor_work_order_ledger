from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from ..models import enrollment
from . import test_claim
from .common import LedgerCase


@tagged("post_install", "-at_install")
class TestBilling(LedgerCase):
    for method in ("draft", "approve", "review", "attach", "claim", "reserve", "submit", "upload", "release"):
        locals()[method] = getattr(test_claim.TestClaim, method)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.country_id = cls.env.ref("base.us")
        cls.env["account.chart.template"].try_loading("generic_coa", cls.company)
        cls.company.currency_id = cls.inr
        cls.service.company_id = cls.company
        cls.tax = cls.env["account.tax"].create(dict(name="Fixture 18", amount=18, type_tax_use="purchase",
                                                     company_id=cls.company.id))
        cls.line.tax_ids = [Command.set(cls.tax.ids)]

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
        self.approve(self.draft("A", 3000))
        self.b = self.approve(self.draft("B", 5000))
        self.first = self.reserve(self.claim("RA-001", 3000)).with_env(self.env)
        self.file = self.env["gt.swol.billing.evidence"].create(dict(
            contract_id=self.c.id, document=dict(filename="supplier.txt", content="c2l0ZQ==")))
        gate = patch.object(enrollment, "PRODUCTION_VERIFIED", True)
        gate.start()
        self.addCleanup(gate.stop)

    def move(self, action):
        return self.env["account.move"].browse(action["res_id"])

    def test_financial(self):
        self.c.action_activate()
        claim = self.first
        original = claim.allocation_ids
        bill = self.move(claim.action_create_bill())
        self.assertEqual(bill, self.move(claim.action_create_bill()))
        self.assertEqual(len(claim.attempt_ids), 1)
        self.assertEqual(bill.state, "draft")
        line = bill.invoice_line_ids
        self.assertEqual(line.swol_claim_line_id.allocation_ids, original)
        self.assertEqual(line.purchase_line_id, self.line)
        self.assertEqual((line.quantity, line.price_unit, bill.amount_untaxed, bill.amount_tax, bill.amount_total),
                         (3000, 120, 360000, 64800, 424800))
        for vals in (dict(quantity=3500), dict(price_unit=135), dict(product_id=False), dict(purchase_line_id=False)):
            with self.assertRaises(ValidationError):
                line.write(vals)
        with self.assertRaises(ValidationError):
            self.po.action_create_invoice()
        with self.assertRaises(ValidationError):
            self.env["account.move"].create(dict(move_type="in_invoice", partner_id=self.vendor.id,
                invoice_line_ids=[Command.create(dict(product_id=self.service.id, quantity=1, price_unit=120))]))
        with self.assertRaises(ValidationError):
            self.release(claim)
        bill.action_post()
        self.assertEqual(bill.state, "posted")
        for fn in (bill.button_draft, bill.button_cancel, bill.unlink, bill.copy):
            with self.assertRaises(ValidationError):
                fn()
        def credit(ref, qty):
            m = self.move(claim.action_credit(ref, "Correction", self.file.id, line.id, qty))
            self.assertEqual(m.invoice_line_ids.swol_source_line_id, line)
            self.assertEqual(m.reversed_entry_id, bill)
            m.action_post()
            self.assertEqual(m.state, "posted")
            self.money(m.amount_untaxed, qty * 120)
        credit("CR1", 500)
        self.money(claim.net_billed, 300000)
        self.quantity(self.p.available_claim_qty, 2000)
        def replace():
            return self.move(claim.action_create_bill("INV2", "New invoice", self.file.id, True))
        with self.assertRaises(ValidationError):
            replace()
        with self.assertRaises(ValidationError):
            credit("CR2", 2600)
        credit("CR3", 2500)
        self.money(claim.net_billed, 0)
        self.quantity(self.p.protected_allocated_qty, 3000)
        new = replace()
        with self.assertRaises(ValidationError):
            replace()
        new.action_post()
        self.assertEqual(claim.allocation_ids, original)
        self.assertEqual((claim.gross_billed, claim.posted_credits, claim.net_billed), (720000, 360000, 360000))
        self.assertEqual(new.swol_attempt_id.previous_id, bill.swol_attempt_id)
        second = self.reserve(self.claim("RA-002", 2000)).with_env(self.env)
        other = self.move(second.action_create_bill())
        other.action_post()
        self.quantity(self.line.qty_invoiced, 5000)
        with self.assertRaises(ValidationError):
            self.approve(self.draft("C", 4800, self.b))
        payment = self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=other.ids).create(dict(payment_date=fields.Date.today()))
        payment.action_create_payments()
        self.money(other.amount_residual, 0)
        self.quantity(self.p.available_claim_qty, 0)
        self.money(self.c.protected_reserved_amount, 600000)
        self.money(self.c.net_billed, 600000)

    def test_controls(self):
        self.denied(self.allowed(self.c, self.manager).action_activate)
        self.c.action_activate()
        self.denied(self.allowed(self.first, self.accountant).action_create_bill)
        self.denied(self.allowed(self.first, self.reviewer).action_create_bill)
        self.denied(self.c.enrollment_ids.unlink)
        with self.assertRaises(ValidationError):
            self.service.product_tmpl_id.type = "consu"
        self.c.action_hold()
        with self.assertRaises(ValidationError):
            self.first.action_create_bill()
        self.c.action_resume()
        bill = self.move(self.first.action_create_bill())
        with self.assertRaises(AccessError):
            bill.with_context(_swol_operation=True).write(dict(swol_attempt_id=False))
        for vals in (dict(state="posted"), dict(partner_id=False), dict(auto_post="at_date"),
                     dict(invoice_line_ids=[Command.clear()])):
            with self.assertRaises(ValidationError):
                bill.write(vals)
        with self.assertRaises(ValidationError):
            self.first.action_cancel_bill("", self.file.id)
        self.first.action_cancel_bill("Incorrect", self.file.id)
        self.assertEqual(bill.state, "cancel")
        self.money(self.first.reserved_amount, 360000)
        self.release(self.first)
        self.money(self.first.reserved_amount, 0)
