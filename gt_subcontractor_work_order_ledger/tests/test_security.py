from odoo.exceptions import ValidationError

from .common import LedgerCase


class TestSecurity(LedgerCase):
    def test_readers(self):
        c = self.contract()
        o = self.order(c)
        p = self.package(o)
        for role in ("auditor", "accountant", "reviewer", "engineer", ""):
            user = self.user(role)
            for rec in (c, o, p):
                r = self.allowed(rec, user)
                if role:
                    self.assertEqual(r.read(["name"])[0]["name"], rec.name)
                else:
                    self.denied(r.read, ["name"])
                self.denied(r.create, {})
                self.denied(r.write, {"notes": "change"})
                self.denied(r.unlink)
            self.denied(self.allowed(c, user).action_cancel)
            self.denied(self.allowed(p, user).action_refresh)
            self.assertFalse(self.allowed(self.po, user).has_access("write"))

    def test_officer_manager(self):
        officer = self.user("officer", True)
        manager = self.user("manager", True)
        c = self.allowed(self.Contract, officer).create(dict(
            company_id=self.company.id, project_id=self.project.id,
            purchase_order_id=self.po.id, vendor_id=self.vendor.id))
        c.notes = "Site"
        o = self.allowed(self.Order, officer).create(dict(contract_id=c.id, title="Tower A"))
        p = self.allowed(self.Package, officer).create(dict(work_order_id=o.id, name="Flooring",
                                                           package_code="F", purchase_line_id=self.line.id))
        p.action_refresh()
        self.denied(c.action_cancel)
        self.denied(c.action_review)
        self.denied(c.with_user(manager).write, {"notes": "change"})
        self.assertTrue(c.with_user(manager).action_review())
        o.with_user(manager).action_cancel()
        c.with_user(manager).action_cancel()
        with self.assertRaises(ValidationError):
            c.write({"notes": "change"})

    def test_documents(self):
        c = self.contract()
        note = c.message_post(body="Scope review", subtype_xmlid="mail.mt_note")
        doc = self.env["ir.attachment"].create(dict(
            name="site.txt", raw=b"site", res_model=c._name, res_id=c.id, company_id=self.company.id))
        self.assertFalse(doc.public)
        user = self.user("auditor")
        for rec, field in ((doc, "raw"), (note, "body")):
            self.assertTrue(self.allowed(rec, user).read([field]))
            self.denied(self.allowed(rec, user, self.other).read, [field])
