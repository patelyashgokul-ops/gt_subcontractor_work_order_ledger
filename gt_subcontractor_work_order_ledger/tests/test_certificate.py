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

    def test_workflow(self):
        c = self.draft("R", 100, evidence=False)
        with self.assertRaises(ValidationError):
            c.action_submit()
        self.attach(c.line_ids)
        self.denied(c.with_context(force=True).write, {"state": "certified"})
        r = self.review(c)
        self.assertTrue(r.review_activity_id)
        self.assertTrue(r.can_review)
        self.assertFalse(c.can_edit or c.can_review)
        self.denied(c.action_certify)
        self.denied(r.line_ids.write, {"cumulative_measured_qty": 50})
        with self.assertRaises(ValidationError):
            r.action_reject()
        r.rejection_reason = "Recheck"
        activity = r.review_activity_id
        r.action_reject()
        self.assertFalse(activity.exists().filtered("active"))
        self.assertFalse(r.review_activity_id)
        c.action_reset_rejected_to_draft()
        c.line_ids.cumulative_measured_qty = 99
        self.approve(c)
        self.quantity(self.p.effective_certified_qty, 99)
        for fn in (r.action_certify, c.action_reset_rejected_to_draft, c.action_cancel, c.copy):
            with self.assertRaises(ValidationError):
                fn()
        self.denied(c.unlink)
        self.denied(c.line_ids.unlink)

    def test_corrections(self):
        draft = self.draft("d", 50)
        with self.assertRaises(ValidationError):
            self.draft("x", 60, draft)
        source = self.approve(draft)
        self.assertEqual(source.action_create_correction()["context"]["default_corrected_certificate_id"], source.id)
        for qty in (-1, 10001, 50):
            with self.assertRaises(ValidationError):
                self.draft(str(qty), qty, source).action_submit()
        c = self.draft("p", 80, source, evidence=False)
        with self.assertRaises(ValidationError):
            c.action_submit()
        self.attach(c.line_ids)
        c.correction_reason = " "
        with self.assertRaises(ValidationError):
            c.action_submit()
        c.correction_reason = "Recount"
        r = self.review(c)
        self.denied(c.action_certify)
        r.action_certify()
        with self.assertRaises(ValidationError):
            r.action_certify()
        self.quantity(self.p.effective_certified_qty, 80)
        self.quantity(source.line_ids.certified_delta_qty, 50)

    def test_identity(self):
        c = self.draft(" A  B ", 40)
        with self.assertRaises(ValidationError):
            c.line_ids.create(dict(certificate_id=c.id, work_package_id=self.p.id,
                                   measurement_reference="Other", cumulative_measured_qty=20))
        c.action_cancel()
        for ref in (" A  B ", "a b"):
            with self.assertRaises(ValidationError):
                self.draft(ref, 70)
        with self.assertRaises(ValidationError):
            self.draft("missing", 10, book="   ")
        for q in (float("nan"), float("inf"), -float("inf")):
            with self.assertRaises(ValidationError):
                self.draft(str(q), q)

    def test_access(self):
        c = self.draft("scope", 90)
        auditor = self.user("auditor")
        auditor.group_ids = [Command.link(self.env.ref("base.group_allow_export").id)]
        a = self.allowed(c, auditor)
        self.denied(a.create, {})
        self.denied(a.write, {"notes": "edit"})
        self.denied(self.allowed(self.p, self.engineer).write, {"agreed_rate": 20})
        self.denied(self.allowed(c, self.engineer, self.other).create, dict(
            contract_id=self.c.id, work_order_id=self.o.id, external_reference="other"))
        self.denied(self.allowed(self.p, auditor, self.other).action_history)
        for rec in (c, c.line_ids, c.line_ids.evidence_ids, c.message_ids[:1]):
            hidden = self.allowed(rec, auditor, self.other)
            self.assertFalse(hidden.search_count([("id", "in", rec.ids)]))
            self.denied(hidden.read, ["create_date"])
        hidden = self.allowed(c, auditor, self.other)
        self.assertFalse(hidden._read_group([("id", "=", c.id)], ["company_id"], ["__count"]))
        self.assertEqual(a.export_data(["name"])["datas"], [[c.name]])
        self.denied(hidden.export_data, ["name"])
        self.assertTrue(a.line_ids.evidence_ids.document.content)
        accountant = self.allowed(c, self.user("accountant"))
        self.denied(accountant.read, ["name"])
        self.approve(c)
        self.assertEqual(accountant.read(["name"])[0]["name"], c.name)

    def test_evidence(self):
        c = self.approve(self.draft("E", 100))
        e = c.line_ids.evidence_ids
        doc = self.env["ir.attachment"].search([
            ("res_model", "=", e._name), ("res_id", "=", e.id), ("res_field", "=", "document")])
        self.assertEqual(len(doc), 1)
        self.assertFalse(doc.public or doc.access_token)
        self.denied(self.allowed(doc, self.manager, self.other).read, ["raw"])
        self.denied(e.write, {"line_id": False})
        self.denied(e.unlink)
        for vals in (dict(raw=b"new"), dict(name="edited"), dict(res_model="res.partner"),
                     dict(public=True), dict(access_token="public"), dict(res_id=100)):
            self.denied(doc.write, vals)
        self.denied(doc.generate_access_token)
        self.denied(doc.unlink)
        self.denied(doc.create, dict(res_model=e._name, res_id=e.id, raw=b"test", name="test"))
        normal = doc.create(dict(name="ordinary", raw=b"abc"))
        self.denied(normal.write, dict(res_model=e._name, res_id=e.id))
        normal.write({"raw": b"xyz"})
        normal.unlink()

    def test_rounding_events(self):
        self.c.action_unprepare()
        self.line.write(dict(price_unit=1.005, product_qty=1))
        self.p.action_refresh()
        self.c.action_prepare()
        for qty in (0.33, 0.66, 1):
            self.approve(self.draft(str(qty), qty))
            self.money(self.p.certified_amount_untaxed, self.inr.round(qty * 1.005))
        self.money(self.c.certified_amount_untaxed, self.c.contract_amount_untaxed)

    def test_mixed_rollback(self):
        self.c.action_unprepare()
        self.unit = self.env.ref("uom.product_uom_unit")
        second = self.env["product.product"].create(dict(name="Fittings", type="service", uom_id=self.unit.id))
        line = self.env["purchase.order.line"].create(dict(order_id=self.po.id, product_id=second.id,
            product_qty=20, price_unit=60000, uom_id=self.unit.id, tax_ids=[Command.clear()]))
        p = self.package(self.o, purchase_line_id=line.id, package_code="B")
        self.c.action_prepare()
        c = self.draft("mixed", 5000)
        l = c.line_ids.create(dict(certificate_id=c.id, work_package_id=p.id,
                                   measurement_reference="MB-mixed", cumulative_measured_qty=20))
        self.attach(l)
        r = self.review(c)
        l.with_user(self.manager).approved_cumulative_qty = 0
        with self.assertRaises(ValidationError):
            r.action_certify()
        self.assertFalse(any(r.line_ids.mapped("certification_sequence")))
        self.money(self.c.certified_amount_untaxed, 0)
        l.with_user(self.manager).approved_cumulative_qty = 20
        # Fail after all events have been written, before the header transition.
        from unittest.mock import patch
        with patch.object(type(r), "_change", side_effect=ValidationError("late failure")):
            with self.assertRaisesRegex(ValidationError, "late failure"):
                r.action_certify()
        self.assertEqual(r.state, "submitted")
        self.assertFalse(any(r.line_ids.mapped("certification_sequence")))
        self.assertFalse(any(r.line_ids.mapped("certified_delta_amount")))
        r.action_certify()
        self.assertEqual(self.o.completion_percentage, 75)
        self.assertEqual(self.c.completion_percentage, 75)

    def test_form(self):
        from odoo.tests import Form
        form = Form(self.allowed(self.Cert, self.engineer))
        form.contract_id = self.c
        form.work_order_id = self.o
        form.external_reference = "Form-QA"
        form.reviewer_id = self.manager
        with form.line_ids.new() as line:
            line.work_package_id = self.p
            line.measurement_reference = "BOOK"
            line.cumulative_measured_qty = 15
        c = form.save()
        self.assertEqual(c.line_ids.incremental_measured_qty, 15)
        self.attach(c.line_ids)
        self.approve(c)

    def test_context_defaults(self):
        model = self.allowed(self.Cert, self.engineer).with_context(
            default_state="certified", default_approved_by_id=self.engineer.id,
            default_approval_date="2026-01-01", default_active=False)
        c = model.create(dict(contract_id=self.c.id, work_order_id=self.o.id, external_reference="protected"))
        self.assertEqual(c.state, "draft")
        self.assertTrue(c.active)
        self.assertFalse(c.approval_date or c.approved_by_id)
        self.denied(self.allowed(self.env["gt.swol.certificate.line"], self.engineer, self.other).create,
                    dict(certificate_id=c.id, work_package_id=self.p.id, measurement_reference="X", cumulative_measured_qty=10))
        self.denied(self.allowed(self.c, self.engineer).action_prepare)
        self.denied(self.allowed(self.c, self.engineer, self.other).action_history)
