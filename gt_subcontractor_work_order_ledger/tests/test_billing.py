from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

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
        self.money(self.c.gross_billed, 960000)
        self.money(self.c.posted_credits, 360000)
        self.money(self.c.certified_amount_untaxed, 600000)
        self.money(self.c.contract_amount_untaxed, 1200000)
        self.quantity(self.p.contracted_qty, 10000)
        self.quantity(self.p.effective_certified_qty, 5000)
        self.quantity(self.p.protected_allocated_qty, 5000)
        self.quantity(self.p.net_qty, 5000)
        self.quantity(self.p.gross_qty, 8000)
        self.quantity(self.p.credited_qty, 3000)

    def test_protected_imports(self):
        self.c.action_activate()
        bill = self.move(self.first.action_create_bill())
        for record, field, value in (
            (self.c, "contract_reference", "Changed"),
            (self.o, "title", "Changed"),
            (self.p, "agreed_rate", "135"),
            (self.line, "product_qty", "20000"),
            (self.b.line_ids, "cumulative_measured_qty", "6000"),
            (self.first.line_ids, "requested_qty", "4000"),
            (self.first.allocation_ids, "allocated_qty", "1"),
            (bill, "ref", "Changed"),
            (bill.invoice_line_ids, "price_unit", "1"),
            (self.file, "name", "Changed"),
        ):
            with self.subTest(model=record._name, field=field):
                before = record[field]
                result = record.browse().with_context(import_file=True).load(
                    [".id", field], [[str(record.id), value]])
                self.assertFalse(result["ids"])
                self.assertTrue(any(m["type"] == "error" for m in result["messages"]))
                record.invalidate_recordset()
                self.assertEqual(record[field], before)

    def test_identifiable_manual_bill(self):
        self.c.action_activate()
        moves = self.env["account.move"]
        for vals in (dict(ref="  ra-001 "), dict(invoice_origin=self.first.name),
                     dict(invoice_origin="Other, " + self.po.name)):
            with self.subTest(vals=vals), self.assertRaises(ValidationError):
                moves.create(dict(move_type="in_invoice", partner_id=self.vendor.id, **vals))
        draft = moves.create(dict(move_type="in_invoice", partner_id=self.vendor.id, ref="Independent"))
        with self.assertRaises(ValidationError):
            draft.write({"ref": "RA-001"})
        self.assertEqual(draft.ref, "Independent")

    def test_correction_floor_across_generations(self):
        self.c.action_activate()
        claim = self.first
        self.reserve(self.claim("RA-002", 1500))
        def check_floor(stage):
            with self.subTest(stage=stage), self.assertRaisesRegex(ValidationError, "protected claim"):
                self.draft(stage, 4300, self.b).action_submit()
            self.quantity(self.p.protected_allocated_qty, 4500)
            self.quantity(self.p.effective_certified_qty, 5000)

        check_floor("approved")
        bill = self.move(claim.action_create_bill())
        check_floor("draft")
        bill.action_post()
        check_floor("posted")
        for ref, qty in (("partial", 500), ("full", 2500)):
            self.move(claim.action_credit(ref, "Survey", self.file.id, bill.invoice_line_ids.id, qty)).action_post()
            check_floor(ref)
        self.move(claim.action_replace_bill("NEW", "Reissue", self.file.id)).action_post()
        check_floor("replacement")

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

    def test_history(self):
        self.po.action_create_invoice()
        old = self.po.invoice_ids
        old.invoice_date = fields.Date.today()
        for operation in (None, old.action_post, old.button_draft, old.button_cancel):
            if operation:
                operation()
            with self.assertRaisesRegex(ValidationError, "Existing billing"):
                self.c.action_activate()
            self.assertFalse(self.c.enrollment_ids)
            self.assertEqual(self.c.state, "draft")
        self.assertFalse(self.first.attempt_ids)

    def test_authority(self):
        native = self.env.ref("account.group_account_invoice")
        self.accountant.group_ids = [Command.link(native.id)]
        self.admin.group_ids = [Command.link(native.id)]
        auditor = self.user("auditor", True)
        auditor.group_ids = [Command.link(native.id)]
        self.allowed(self.c, self.admin).action_activate()
        c = self.allowed(self.first, self.accountant)
        self.denied(self.allowed(c, auditor).action_create_bill)
        self.denied(self.allowed(c, self.accountant, self.other).action_create_bill)
        self.denied(self.allowed(self.c.enrollment_ids, auditor).write, {"contract_id": False})
        self.denied(self.env["account.move"].with_context(default_swol_attempt_id=1).create,
                    dict(move_type="in_invoice"))
        with patch.object(type(self.env["account.move"]), "_validate_swol", side_effect=ValidationError("late")):
            with self.assertRaisesRegex(ValidationError, "late"):
                c.action_create_bill()
        self.assertFalse(c.attempt_ids)
        bill = self.move(c.action_create_bill())
        self.denied(self.allowed(bill, auditor).action_post)
        self.denied(bill.write, dict(swol_attempt_id=False))
        with self.assertRaises(ValidationError):
            self.env["account.move.line"].create(dict(move_id=bill.id, product_id=self.service.id,
                                                      quantity=1, price_unit=10))
        with self.assertRaises(ValidationError):
            (self.po | self.env["purchase.order"].create(dict(partner_id=self.vendor.id))).action_create_invoice()
        self.c.action_hold()
        with self.assertRaises(ValidationError):
            bill._post(soft=False)
        self.c.action_resume()
        self.allowed(bill, self.accountant).action_post()
        self.assertEqual(bill.state, "posted")
        with self.assertRaises(ValidationError):
            self.release(c)
        with self.assertRaises(ValidationError):
            self.c.action_close()
        self.c.action_close("Remaining work withdrawn by customer")
        self.assertEqual(self.c.state, "closed")
        with self.assertRaises(ValidationError):
            self.po.action_create_invoice()

    def test_revalidation(self):
        self.c.action_activate()
        c = self.first
        bill = self.move(c.action_create_bill())
        self.tax.amount = 15
        with self.assertRaises(ValidationError):
            bill._post()
        c.action_recheck_billing()
        self.assertTrue(c.exception_ids.filtered(lambda e: e.state == "open"))
        self.assertEqual(bill.state, "draft")
        self.money(c.reserved_amount, 360000)
        self.tax.amount = 18
        c.action_recheck_billing()
        self.assertFalse(c.exception_ids.filtered(lambda e: e.state == "open"))
        bill.action_post()
        self.assertEqual(bill.state, "posted")
        for q in (0, -1, 3001):
            with self.assertRaises(ValidationError):
                c.action_credit("CR", "Error", self.file.id, bill.invoice_line_ids.id, q)
        with self.assertRaises(ValidationError):
            c.action_credit("CR", "Error", False, bill.invoice_line_ids.id, 1)
        with self.assertRaises(ValidationError):
            c.action_create_bill("REP", "Error", self.file.id, True)

    def test_foreign_multiple(self):
        usd = self.env.ref("base.USD")
        usd.active = True
        self.env["res.currency.rate"].create(dict(company_id=self.company.id, currency_id=usd.id,
            name=fields.Date.today(), rate=0.0125))
        product = self.make_service()
        product.company_id = self.company
        po = self.env["purchase.order"].create(dict(company_id=self.company.id, partner_id=self.vendor.id,
                                                    currency_id=usd.id))
        plan, _other = self.env["account.analytic.plan"]._get_all_plans()
        account = self.env["account.analytic.account"].create(dict(plan_id=plan.id, name="Flooring",
                                                                  company_id=self.company.id))
        for i in range(2):
            self.env["purchase.order.line"].create(dict(order_id=po.id, product_id=product.id,
                product_qty=10, price_unit=120, uom_id=self.unit.id, tax_ids=[Command.clear()],
                analytic_distribution={str(account.id): 100.0}))
        po.button_confirm()
        self.c = self.contract(purchase_order_id=po.id)
        self.o = self.order(self.c)
        self.p = self.package(self.o, purchase_line_id=po.order_line[0].id)
        with self.assertRaises(ValidationError):
            self.c.action_prepare()
        other = self.package(self.o, purchase_line_id=po.order_line[1].id, package_code="A4")
        self.c.action_prepare()
        self.approve(self.draft("X", 4))
        claim = self.claim("FX", 1.25)
        self.p = other
        self.approve(self.draft("Y", 5))
        claim.line_ids.create(dict(claim_id=claim.id, work_package_id=other.id, requested_qty=2, requested_rate=120))
        claim = self.reserve(claim).with_env(self.env)
        self.c.action_activate()
        m = self.move(claim.action_create_bill())
        self.assertEqual(len(m.invoice_line_ids), 2)
        self.assertEqual(m.currency_id, usd)
        self.assertEqual(m.invoice_line_ids.swol_claim_line_id, claim.line_ids)
        m.action_post()
        self.assertEqual(m.state, "posted")
        self.assertEqual(m.amount_untaxed, 390)
        self.assertEqual(sum(m.invoice_line_ids.mapped("balance")), usd._convert(390, self.inr, self.company, m.date))
        for line in m.invoice_line_ids:
            self.assertEqual(line.analytic_distribution, line.purchase_line_id.analytic_distribution)
        self.assertEqual(self.c.net_billed, 390)

    def test_preflight_and_links(self):
        with self.assertRaises(ValidationError):
            self.first.action_create_bill()
        with self.assertRaises(AccessError):
            self.c.with_context(allowed_company_ids=[self.other.id]).action_activate()
        with patch.object(type(self.first), "_verify_reservations", side_effect=ValidationError("missing")):
            with self.assertRaisesRegex(ValidationError, "missing"):
                self.c.action_activate()
        self.assertFalse(self.c.enrollment_ids)
        self.service.purchase_ok = False
        with self.assertRaises(ValidationError):
            self.c.action_activate()
        self.service.purchase_ok = True
        self.c.action_activate()
        for record, vals in ((self.line, dict(product_qty=22)), (self.line, dict(price_unit=125)),
                             (self.service, dict(active=False)), (self.service, dict(company_id=False)),
                             (self.po, dict(partner_id=self.make_vendor().id))):
            with self.assertRaises(ValidationError):
                record.write(vals)
        with self.assertRaises(ValidationError):
            self.line.unlink()
        with self.assertRaises(ValidationError):
            self.make_line(self.po)
        c = self.claim("U", 2).with_env(self.env)
        with self.assertRaises(ValidationError):
            c.action_create_bill()
        for vals in (dict(purchase_line_id=self.line.id), dict(product_id=self.service.id)):
            with self.assertRaises(ValidationError):
                self.env["account.move"].with_context(_swol_operation=True).create(dict(
                    move_type="in_invoice", partner_id=self.vendor.id, invoice_line_ids=[Command.create(
                        dict(quantity=1, price_unit=120, **vals))]))
        self.denied(self.env["account.move"].create, dict(move_type="in_invoice", swol_claim_id=self.first.id))
        self.denied(self.file.write, dict(name="Other"))
        self.denied(self.file.unlink)
        with self.assertRaises(ValidationError):
            self.first.action_create_bill("new", "Error", self.file.id, True)
        self.release(self.first)
        with self.assertRaises(ValidationError):
            self.first.action_create_bill()

    def test_ordinary_refund(self):
        self.c.action_activate()
        invoice = self.env["account.move"].create(dict(move_type="in_invoice", partner_id=self.vendor.id,
            invoice_date=fields.Date.today(), invoice_line_ids=[Command.create(dict(
                product_id=self.make_service().id, quantity=3, price_unit=120))]))
        invoice.action_post()
        refund = invoice._reverse_moves([dict(invoice_date=fields.Date.today())])
        refund.action_post()
        self.assertEqual(refund.state, "posted")
        self.assertEqual(refund.move_type, "in_refund")
        self.assertFalse(refund.swol_attempt_id)


    def test_posting_boundary(self):
        # Simulate inconsistent drafts from another trusted server extension.
        # Every mutation rolls back before the next check.
        from ..models.accounting import controlled
        self.c.action_activate()
        c = self.first
        m = self.move(c.action_create_bill())
        line = m.invoice_line_ids
        with self.assertRaises(ValidationError):
            controlled(line).write(dict(price_subtotal=360001))
            m._post(soft=False)
        for record, change in ((line, dict(quantity=3001)), (line, dict(price_unit=125)),
                               (line, dict(purchase_line_id=False)), (line, dict(swol_claim_line_id=False)),
                               (m, dict(partner_id=self.make_vendor().id)), (m, dict(currency_id=self.env.ref("base.USD").id)),
                               (m, dict(ref="Changed"))):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                controlled(record).write(change)
                m._post(soft=False)
            self.assertEqual(m.state, "draft")
        with patch.object(type(c), "_verify_reservations", side_effect=ValidationError("missing allocation")):
            with self.assertRaisesRegex(ValidationError, "missing allocation"):
                m.action_post()
        self.money(c.reserved_amount, 360000)
        self.company.purchase_lock_date = fields.Date.today()
        m.action_post()
        self.assertGreater(m.date, self.company.purchase_lock_date)
        with self.assertRaises(ValidationError):
            m._post(soft=False)
        self.money(c.net_billed, 360000)

    def test_credit_authority(self):
        from ..models.accounting import controlled
        self.c.action_activate()
        c = self.first
        m = self.move(c.action_create_bill())
        m.action_post()
        src = m.invoice_line_ids
        auditor = self.user("auditor", True)
        auditor.group_ids = [Command.link(self.env.ref("account.group_account_invoice").id)]
        params = ("CR-1", "Defect", self.file.id, src.id, 100)
        self.denied(self.allowed(c, auditor).action_credit, *params)
        self.denied(c.with_context(allowed_company_ids=self.other.ids).action_credit, *params)
        self.denied(self.allowed(c, auditor).action_cancel_bill, "No", self.file.id)
        for vals in (("CR", "Defect", self.file.id, -1, 1), ("CR", "", self.file.id, src.id, 1)):
            with self.assertRaises(ValidationError):
                c.action_credit(*vals)
        cr = self.move(c.action_credit(*params))
        self.denied(self.allowed(cr, auditor).action_post)
        with self.assertRaises(ValidationError):
            c.action_credit("Second", "Defect", self.file.id, src.id, 200)
        for record, vals in ((cr.invoice_line_ids, dict(price_unit=121)), (cr.invoice_line_ids, dict(quantity=3500)),
                             (cr.invoice_line_ids, dict(swol_source_line_id=False)), (cr, dict(reversed_entry_id=False)),
                             (cr, dict(currency_id=self.env.ref("base.USD").id))):
            with self.subTest(vals=vals), self.assertRaises(ValidationError):
                controlled(record).write(vals)
                cr._post(soft=False)
            self.assertEqual(cr.state, "draft")
            self.money(c.net_billed, 360000)
        self.c.action_hold()
        cr.action_post()
        self.money(c.net_billed, 348000)
        self.c.action_resume()
        with self.assertRaises(ValidationError):
            c.action_credit(" cr-1 ", "Defect", self.file.id, src.id, 1)
        self.allowed(c, self.admin).active = False
        self.money(self.p.net_billed, 348000)
        self.money(self.p.protected_reserved_amount, 360000)
        self.quantity(self.p.available_claim_qty, 2000)

    def test_new_generation(self):
        self.c.action_activate()
        c = self.first
        wizard = self.env["gt.swol.billing.request"].create(dict(operation="bill", claim_id=c.id,
            reference="Invoice  A", document=dict(filename="Invoice.txt", content="c2l0ZQ==")))
        wizard.invalidate_recordset()
        self.assertEqual(wizard.document.filename, "Invoice.txt")
        m = self.move(wizard.action_apply())
        self.assertEqual(m.swol_evidence_id.name, "Invoice.txt")
        self.assertEqual(m.swol_reference, "invoice a")
        self.assertEqual(m.ref, "Invoice  A")
        self.assertEqual(c.claim_reference, "RA-001")
        c.action_cancel_bill("Supplier correction", self.file.id)
        self.assertEqual(m.swol_cancel_user_id, self.env.user)
        for vals in (("invoice a", "Replacement", self.file.id), ("Next", "", self.file.id),
                     ("Next", "Correction", False)):
            with self.assertRaises(ValidationError):
                c.action_replace_bill(*vals)
        new = self.move(c.action_replace_bill("Next", "Correction", self.file.id))
        self.assertEqual(new.swol_attempt_id.previous_id.bill_id, m)
        self.assertEqual(m.state, "cancel")
        self.assertEqual(new.state, "draft")
        self.money(c.reserved_amount, 360000)
        self.money(self.p.draft_billed, 360000)

    def test_archived_registry(self):
        service = self.make_service()
        service.company_id = self.company
        po = self.env["purchase.order"].create(dict(partner_id=self.vendor.id, currency_id=self.inr.id))
        line = self.env["purchase.order.line"].create(dict(order_id=po.id, product_id=service.id, uom_id=self.unit.id,
            product_qty=10, price_unit=120, tax_ids=[Command.clear()]))
        po.button_confirm()
        contract = self.contract(purchase_order_id=po.id)
        self.package(self.order(contract), purchase_line_id=line.id)
        contract.action_prepare()
        self.env["gt.swol.billing.request"].create(dict(operation="evidence", agreement_id=contract.id,
            document=dict(filename="decision.txt", content="c2l0ZQ=="))).action_apply()
        contract.billing_file_ids._verify()
        contract.action_activate()
        contract.action_cancel_unused()
        contract.active = False
        with self.assertRaises(ValidationError):
            po.action_create_invoice()
        with self.assertRaises(ValidationError):
            service.active = False
        with self.assertRaises(ValidationError):
            self.env["purchase.order.line"].create(dict(order_id=self.env["purchase.order"].create(
                dict(partner_id=self.vendor.id)).id, product_id=service.id, product_qty=1, uom_id=self.unit.id))
        self.c.action_activate()
        with self.assertRaises(ValidationError):
            self.c.action_cancel_unused()
        self.assertEqual(self.c.state, "active")

    def test_prior_credit_and_company(self):
        with self.assertRaises(ValidationError):
            with self.env.cr.savepoint():
                self.env["account.move"].create(dict(move_type="in_refund", partner_id=self.vendor.id,
                    invoice_line_ids=[Command.create(dict(product_id=self.service.id, quantity=1, price_unit=120))]))
                self.c.action_activate()
        self.assertFalse(self.c.enrollment_ids)
        self.c.action_activate()
        m = self.move(self.first.action_create_bill())
        self.denied(self.allowed(self.first, self.accountant, self.other).action_billing_dialog)
        self.denied(self.allowed(m, self.user("officer")).read, ["amount_residual"])
        self.denied(self.allowed(self.first, self.engineer).action_billing_dialog)
        self.denied(self.allowed(self.file, self.engineer).read, ["document"])
        self.denied(self.allowed(self.c.enrollment_ids, self.admin, self.other).read, ["product_id"])
        self.denied(self.allowed(self.first.attempt_ids, self.accountant, self.other).read, ["reference"])
        self.denied(self.env["gt.swol.enrollment"].create, dict(contract_id=self.c.id, product_id=self.service.id))
        with self.assertRaises(ValidationError):
            self.env["account.move"].create(dict(move_type="in_invoice", partner_id=self.vendor.id,
                invoice_origin=self.po.name))
        with self.assertRaises(ValidationError):
            self.env["account.move"].create(dict(move_type="in_invoice", partner_id=self.vendor.id,
                invoice_line_ids=[Command.create(dict(product_id=self.service.id, quantity=1, price_unit=120))]))


    def test_rounded_credit(self):
        service = self.make_service()
        service.company_id = self.company
        po = self.env["purchase.order"].create(dict(partner_id=self.vendor.id, currency_id=self.inr.id))
        line = self.env["purchase.order.line"].create(dict(order_id=po.id, product_id=service.id, uom_id=self.unit.id,
            product_qty=1, price_unit=1.01, tax_ids=[Command.clear()]))
        self.other.country_id = self.env.ref("base.us")
        self.env["account.chart.template"].try_loading("generic_coa", self.other)
        wrong = self.env["account.tax"].with_company(self.other).create(dict(
            name="Other company", amount=5, type_tax_use="purchase", company_id=self.other.id))
        line.tax_ids = [Command.set(wrong.ids)]
        po.button_confirm()
        self.c = self.contract(purchase_order_id=po.id)
        self.o = self.order(self.c)
        self.p = self.package(self.o, purchase_line_id=line.id)
        self.c.action_prepare()
        self.assertEqual(line.tax_ids, wrong)
        with self.assertRaisesRegex(ValidationError, "purchase taxes"):
            self.c.action_activate()
        self.c.action_unprepare()
        line.tax_ids = [Command.clear()]
        self.c.action_prepare()
        self.approve(self.draft("Fraction", 1))
        c = self.reserve(self.claim("Small", 1, 1.01)).with_env(self.env)
        self.c.action_activate()
        m = self.move(c.action_create_bill())
        m.action_post()
        file = self.env["gt.swol.billing.evidence"].create(dict(
            contract_id=self.c.id, document=dict(filename="supplier.txt", content="c2l0ZQ==")))
        def credit(ref):
            return self.move(c.action_credit(ref, "Partial", file.id, m.invoice_line_ids.id, 0.5))
        credit("First").action_post()
        self.money(c.posted_credits, 0.51)
        with self.assertRaisesRegex(ValidationError, "Credit exceeds"):
            credit("Second")
        self.money(c.net_billed, 0.50)
        self.money(c.reserved_amount, 1.01)

    def test_native_error(self):
        from odoo.exceptions import UserError
        from ..models.accounting import controlled
        self.c.action_activate()
        m = self.move(self.first.action_create_bill())
        journal = self.env["account.journal"].create(dict(name="Dormant", type="purchase", code="DORM",
                                                          company_id=self.company.id))
        journal.active = False
        with self.assertRaisesRegex(UserError, "archived journal"):
            controlled(m).journal_id = journal
            m._post(soft=False)
        self.assertEqual(m.state, "draft")
        self.assertFalse(m.swol_post_date)
        self.money(self.first.reserved_amount, 360000)
