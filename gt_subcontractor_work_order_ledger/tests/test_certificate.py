from odoo import Command
from odoo.exceptions import AccessError, ValidationError

from .common import LedgerCase


class TestCertificate(LedgerCase):
    def setUp(self):
        super().setUp()
        self.engineer = self.user("engineer", True)
        self.manager = self.user("manager", True)
        self.admin = self.user("admin", True)
        self.c = self.contract()
        self.o = self.order(self.c)
        self.p = self.package(self.o)
        self.allowed(self.c, self.manager).action_prepare()
        self.Cert = self.env["gt.swol.certificate"]

    def draft(self, ref, qty, source=None, evidence=True, book=None):
        owner = self.admin if source else self.engineer
        c = self.allowed(self.Cert, owner).create(dict(
            contract_id=self.c.id, work_order_id=self.o.id, external_reference=ref,
            corrected_certificate_id=source.id if source else False,
            correction_reason="Survey" if source else False, reviewer_id=self.manager.id))
        c.write({"line_ids": [Command.create(dict(work_package_id=self.p.id,
            measurement_reference=book if book is not None else "MB-" + ref, cumulative_measured_qty=qty))]})
        if evidence:
            self.attach(c.line_ids)
        return c

    def attach(self, line):
        return line.env["gt.swol.evidence"].create(dict(
            line_id=line.id, document=dict(filename="site.txt", content="c2l0ZQ==")))

    def review(self, c):
        c.action_submit()
        return self.allowed(c, self.manager)

    def approve(self, c):
        r = self.review(c)
        r.action_certify()
        return r

    def test_flooring_events(self):
        a = self.approve(self.draft("001", 3000))
        self.money(a.certificate_amount_untaxed, 360000)
        self.quantity(self.p.remaining_work_qty, 7000)
        b = self.approve(self.draft("002", 5000))
        self.money(b.certificate_amount_untaxed, 240000)
        self.quantity(b.line_ids.certified_delta_qty, 2000)
        self.money(self.c.certified_amount_untaxed, 600000)
        self.assertEqual(self.o.completion_percentage, 50)
        with self.assertRaises(ValidationError):
            self.draft("003", 6000, book=" mb-002 ")
        for qty in (5000, 11000, -1, 4900):
            with self.assertRaises(ValidationError):
                self.draft(str(qty), qty).action_submit()
        f = self.approve(self.draft("006", 4800, b))
        self.quantity(f.line_ids.certified_delta_qty, -200)
        self.money(f.certificate_amount_untaxed, -24000)
        self.money(self.p.certified_amount_untaxed, 576000)
        self.quantity(self.p.remaining_work_qty, 5200)
        self.assertEqual(self.c.completion_percentage, 48)
        self.assertEqual(b.line_ids.approved_cumulative_qty, 5000)
        g = self.approve(self.draft("007", 6000))
        self.quantity(g.line_ids.baseline_qty, 4800)
        self.quantity(g.line_ids.certified_delta_qty, 1200)
        self.money(g.certificate_amount_untaxed, 144000)
        g.active = False
        self.money(self.p.certified_amount_untaxed, 720000)
        self.quantity(self.p.remaining_work_qty, 4000)
        self.assertEqual(self.c.completion_percentage, 60)
        self.assertEqual(self.p.certification_version, 4)
        with self.assertRaises(ValidationError):
            self.c.action_unprepare()

    def test_scope(self):
        self.denied(self.allowed(self.c, self.engineer).action_unprepare)
        for rec, vals in [(self.p, dict(contracted_qty=10)), (self.p, dict(agreed_rate=4)),
                          (self.p, dict(package_code="B")), (self.c, dict(state="active")),
                          (self.line, dict(price_unit=2)), (self.po, dict(state="cancel"))]:
            with self.assertRaises(ValidationError):
                rec.write(vals)
        self.c.action_unprepare()
        self.line.price_unit = 2
        with self.assertRaises(ValidationError):
            self.c.action_prepare()

    def test_partial(self):
        self.approve(self.draft("1", 3000))
        r = self.review(self.draft("2", 5000))
        r.line_ids.approved_cumulative_qty = 4800
        with self.assertRaises(ValidationError):
            r.action_certify()
        r.line_ids.reviewer_notes = "Incomplete perimeter"
        r.action_certify()
        self.quantity(r.line_ids.incremental_measured_qty, 2000)
        self.quantity(r.line_ids.certified_delta_qty, 1800)
        self.quantity(self.p.effective_certified_qty, 4800)

    def test_stale(self):
        c = self.draft("A", 400)
        r = self.review(c)
        self.approve(self.draft("B", 200))
        with self.assertRaisesRegex(ValidationError, "Stale"):
            r.action_certify()
        self.assertEqual(r.state, "submitted")
        c.action_withdraw()
        self.approve(c)
        self.quantity(self.p.effective_certified_qty, 400)
