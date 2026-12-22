from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form

from . import test_certificate
from .common import LedgerCase, MODULE


class TestClaim(LedgerCase):
    draft = test_certificate.TestCertificate.draft
    approve = test_certificate.TestCertificate.approve
    review = test_certificate.TestCertificate.review
    attach = test_certificate.TestCertificate.attach

    def setUp(self):
        super().setUp()
        for role in ("engineer", "manager", "admin", "accountant", "reviewer"):
            setattr(self, role, self.user(role, True))
        self.c = self.contract()
        self.o = self.order(self.c)
        self.p = self.package(self.o)
        self.allowed(self.c, self.manager).action_prepare()
        self.Cert = self.env["gt.swol.certificate"]
        self.Claims = self.allowed(self.env["gt.swol.claim"], self.accountant)

    def claim(self, ref, qty, rate=120, evidence=True):
        c = self.Claims.create(dict(contract_id=self.c.id, claim_reference=ref, reviewer_id=self.reviewer.id))
        c.write(dict(line_ids=[Command.create(dict(work_package_id=self.p.id, requested_qty=qty, requested_rate=rate))]))
        if evidence:
            self.upload(c)
        return c

    def upload(self, c):
        return c.env["gt.swol.claim.evidence"].create(dict(
            claim_id=c.id, document=dict(filename="claim.txt", content="c2l0ZQ==")))

    def submit(self, c):
        c.action_submit()
        return self.allowed(c, self.reviewer)

    def reserve(self, c):
        r = self.submit(c)
        r.action_approve()
        return r

    def release(self, c):
        a = self.allowed(c, self.admin)
        a.cancellation_reason = "Supplier withdrew"
        a.action_release_reservation()
        return a

    def test_acceptance(self):
        self.money(self.c.contract_amount_untaxed, 1200000)
        a = self.approve(self.draft("A", 3000))
        b = self.approve(self.draft("B", 5000))
        self.money(a.certificate_amount_untaxed, 360000)
        self.money(b.certificate_amount_untaxed, 240000)
        self.money(self.c.certified_amount_untaxed, 600000)
        a.active = False
        first = self.reserve(self.claim("RA-001", 3000))
        self.assertEqual(first.allocation_ids.certificate_id, a)
        self.money(first.reserved_amount, 360000)
        self.money(self.p.available_certified_amount, 240000)
        second = self.claim("RA-002", 2500)
        r = self.submit(second)
        self.quantity(self.p.available_claim_qty, 2000)
        self.quantity(r.line_ids.excess_qty, 500)
        self.money(r.exception_ids.exposure_amount, 60000)
        with self.assertRaises(ValidationError):
            r.action_approve()
        self.assertFalse(r.allocation_ids)
        with self.assertRaises(ValidationError):
            r.action_reject()
        r.rejection_reason = "Only 2000 free"
        r.action_reject()
        second.action_reset_rejected_to_draft()
        second.line_ids.requested_qty = 2000
        self.reserve(second)
        self.assertEqual(second.exception_ids.state, "resolved")
        self.assertEqual(len(second.submission_history.splitlines()), 2)
        self.assertEqual(second.allocation_ids.certificate_id, b)
        self.money(self.c.protected_reserved_amount, 600000)
        self.quantity(self.p.protected_allocated_qty, 5000)
        with self.assertRaises(ValidationError):
            self.claim(" ra-002 ", 1)
        third = self.submit(self.claim("RA-003", 100))
        with self.assertRaises(ValidationError):
            third.action_approve()
        self.assertFalse(third.allocation_ids)
        correction = self.draft("C", 4800, b)
        with self.assertRaises(ValidationError):
            correction.action_submit()
        released = self.release(second)
        self.money(released.released_amount, 240000)
        self.money(released.approved_amount, 240000)
        self.quantity(released.allocation_ids.released_qty, 2000)
        self.quantity(self.p.available_claim_qty, 2000)
        with self.assertRaises(ValidationError):
            released.action_release_reservation()
        self.approve(correction)
        self.assertEqual(correction.line_ids.reduction_ids.source_id, b.line_ids)
        self.money(correction.line_ids.reduction_ids.reduced_amount, 24000)
        self.money(self.p.certified_amount_untaxed, 576000)
        self.quantity(self.p.available_claim_qty, 1800)
        self.money(self.p.available_certified_amount, 216000)
        last = self.reserve(self.claim("RA-004", 1800))
        self.assertEqual(last.allocation_ids.certificate_id, b)
        self.quantity(self.p.protected_allocated_qty, 4800)
        self.money(self.o.protected_reserved_amount, 576000)
        self.money(self.p.available_certified_amount, 0)
        self.assertEqual([a.line_ids.available_source_qty, b.line_ids.available_source_qty], [0, 0])
        self.assertFalse(self.po.invoice_ids)

    def test_fifo_stale(self):
        a = self.approve(self.draft("a", 10))
        b = self.approve(self.draft("b", 30))
        c = self.claim("1", 5)
        self.quantity(self.p.protected_allocated_qty, 0)
        r = self.submit(c)
        self.quantity(self.p.protected_allocated_qty, 0)
        self.reserve(self.claim("2", 5))
        with self.assertRaisesRegex(ValidationError, "Stale reservation"):
            r.action_approve()
        r.action_validate()
        self.assertEqual(r.exception_ids.exception_type, "Stale reservation")
        c.action_withdraw()
        r = self.submit(c)
        self.approve(self.draft("c", 32, b))
        with self.assertRaisesRegex(ValidationError, "Stale certification"):
            r.action_approve()
        c.action_withdraw()
        self.reserve(c)
        self.release(c)
        both = self.reserve(self.claim("3", 20))
        self.assertEqual(both.allocation_ids.sorted("id").mapped("allocated_qty"), [5, 15])
        self.assertEqual(both.allocation_ids.certificate_id, a | b)
        self.money(sum(both.allocation_ids.mapped("allocated_amount")), both.approved_amount)
        self.quantity(self.p.available_claim_qty, 7)
        self.approve(self.draft("d", 26, a))
        self.quantity(a.line_ids.consumed_qty, 10)
        self.quantity(self.p.available_claim_qty, 1)

    def test_exposure(self):
        self.approve(self.draft("A", 2000))
        for rate in (135, 110):
            c = self.claim(str(rate), 2500, rate)
            r = self.submit(c)
            r.action_validate()
            self.assertEqual(len(r.exception_ids), 2)
            self.money(sum(r.exception_ids.mapped("exposure_amount")), 60000 + max(rate-120, 0)*2500)
            self.denied(r.exception_ids.write, {"state": "resolved"})
            with self.assertRaises(ValidationError):
                r.action_approve()
            c.action_withdraw()
            c.line_ids.write(dict(requested_qty=2000, requested_rate=120))
            c.action_validate()
            self.assertFalse(c.exception_count)
            self.assertIn(str(rate), c.submission_history)

    def test_security(self):
        auditor = self.user("auditor")
        self.approve(self.draft("A", 100))
        c = self.claim("RA   1", 10, evidence=False)
        with self.assertRaises(ValidationError):
            c.action_submit()
        e = self.upload(c)
        self.denied(c.with_context(force=True).write, {"state": "approved"})
        self.denied(c.line_ids.write, {"agreed_rate": 7})
        r = self.submit(c)
        self.denied(r.line_ids.write, {"requested_qty": 7})
        self.denied(c.action_approve)
        self.accountant.group_ids = [Command.link(self.env.ref(MODULE + "group_reviewer").id)]
        self.denied(c.action_approve)
        self.denied(self.allowed(c, auditor).create, {})
        self.denied(self.allowed(c, auditor).action_approve)
        r.action_approve()
        self.denied(r.action_release_reservation)
        self.denied(r.unlink)
        with self.assertRaises((ValidationError, AccessError)):
            r.write({"notes": "change"})
        with self.assertRaises(ValidationError):
            r.action_approve()
        with self.assertRaises(ValidationError):
            c.copy()
        self.allowed(c, self.admin).active = False
        self.quantity(self.p.protected_allocated_qty, 10)
        with self.assertRaises(ValidationError):
            self.claim(" ra 1 ", 1)
        self.denied(r.allocation_ids.create, {})
        self.denied(r.allocation_ids.write, {"allocated_qty": 0})
        self.denied(e.write, {"document": False})
        doc = self.env["ir.attachment"].search([("res_model", "=", e._name), ("res_id", "=", e.id), ("res_field", "=", "document")])
        self.assertEqual(len(doc), 1)
        self.denied(doc.write, {"public": True})
        self.denied(doc.write, {"raw": b"tampered"})
        self.denied(doc.unlink)
        self.denied(self.allowed(self.p, auditor, self.other).action_allocations)
        for rec in (c, c.line_ids, r.allocation_ids, doc, e):
            hidden = self.allowed(rec, auditor, self.other)
            self.denied(hidden.read, ["create_date"])
            self.assertFalse(hidden.search_count([("id", "=", rec.id)]))
        self.release(c)
        with self.assertRaises(ValidationError):
            self.claim("RA 1", 3)

    def test_input(self):
        self.c.action_unprepare()
        with self.assertRaises(ValidationError):
            self.Claims.create(dict(contract_id=self.c.id, claim_reference="Unprepared"))
        self.c.action_prepare()
        form = Form(self.Claims)
        form.contract_id = self.c
        form.claim_reference = "RA"
        with form.line_ids.new() as l:
            l.work_package_id = self.p
            l.requested_qty = 5
            l.requested_rate = 120
        c = form.save()
        with self.assertRaises(ValidationError):
            c.line_ids.create(dict(claim_id=c.id, work_package_id=self.p.id, requested_qty=5, requested_rate=120))
        for value in (0, -1, float("inf"), float("nan")):
            for key in ("requested_rate", "requested_qty"):
                with self.assertRaises(ValidationError):
                    c.line_ids.write({key: value})
        for key in ("company_id", "currency_id", "purchase_line_id"):
            self.denied(c.line_ids.write, {key: 1})
        with self.assertRaises(ValidationError):
            self.c.action_unprepare()
        self.upload(c)
        c.reviewer_id = self.reviewer
        self.draft("unapproved", 5)
        with self.assertRaises(ValidationError):
            self.submit(c).action_approve()

    def test_rounding(self):
        self.c.action_unprepare()
        self.line.write(dict(price_unit=1.01, product_qty=1))
        self.p.action_refresh()
        self.c.action_prepare()
        self.approve(self.draft("A", 0.25))
        self.approve(self.draft("B", 1))
        first = self.reserve(self.claim("1", 0.5, 1.01))
        self.money(first.approved_amount, 0.51)
        self.money(sum(first.allocation_ids.mapped("allocated_amount")), 0.51)
        r = self.submit(self.claim("2", 0.5, 1.01))
        with self.assertRaisesRegex(ValidationError, "Rounding"):
            r.action_approve()
        self.release(first)
        self.money(self.p.available_certified_amount, 1.01)
        self.reserve(self.claim("3", 1, 1.01))
        self.money(self.p.available_certified_amount, 0)

    def test_multiple(self):
        self.c.action_unprepare()
        second = self.order(self.c)
        p = self.package(second, purchase_line_id=self.make_line(self.po).id, package_code="B")
        self.c.action_prepare()
        self.approve(self.draft("A", 100))
        c = self.claim("RA", 1)
        self.p, self.o = p, second
        self.approve(self.draft("B", 200))
        c.line_ids.create(dict(claim_id=c.id, work_package_id=p.id, requested_qty=10, requested_rate=120))
        r = self.submit(c)
        with patch.object(type(r), "_change", side_effect=ValidationError("late")):
            with self.assertRaisesRegex(ValidationError, "late"):
                r.action_approve()
        self.assertFalse(r.allocation_ids)
        self.money(self.c.protected_reserved_amount, 0)
        r.action_approve()
        self.money(self.c.protected_reserved_amount, 1320)
        other = self.make_po()
        agreement = self.contract(purchase_order_id=other.id, contract_reference="Second")
        order = self.order(agreement)
        package = self.package(order, purchase_line_id=other.order_line.id)
        agreement.action_prepare()
        d = self.claim("RA2", 1)
        with self.assertRaises(ValidationError):
            d.line_ids.create(dict(claim_id=d.id, work_package_id=package.id, requested_qty=10, requested_rate=120))
        self.p, self.c, self.o = package, agreement, order
        self.approve(self.draft("C", 5))
        repeat = self.submit(self.claim("RA", 1))
        self.assertEqual(repeat.exception_ids.severity, "warning")
        repeat.action_approve()


