from odoo.exceptions import UserError

from .common import LedgerCase


class TestCompanies(LedgerCase):
    def test_links(self):
        with self.assertRaises(UserError):
            self.contract(purchase_order_id=self.make_po(self.other).id)
        with self.assertRaises(UserError):
            self.contract(project_id=self.make_project(self.other).id)
        self.project.company_id = False
        with self.assertRaises(UserError):
            self.contract()

    def test_rules(self):
        c = self.contract()
        o = self.order(c)
        p = self.package(o)
        user = self.user("admin", True)
        for record in (c, o, p):
            hidden = self.allowed(record, user, self.other)
            self.assertFalse(hidden.search([("id", "=", record.id)]))
            self.denied(hidden.read, ["name"])
            self.denied(hidden.write, {"notes": "change"})
        for rec in (self.project, self.po):
            visible = self.allowed(rec, user)
            self.assertEqual(visible.swol_contract_count, 1)
            self.assertEqual(visible.action_swol_contracts()["domain"][0][2], c.ids)
            self.denied(self.allowed(rec, user, self.other).action_swol_contracts)
        second = self.contract(company_id=self.other.id, project_id=self.make_project(self.other).id,
                               purchase_order_id=self.make_po(self.other).id)
        self.assertEqual(second.name, c.name)
        self.money(self.allowed(second, user, self.other).contract_amount_untaxed, 0)
