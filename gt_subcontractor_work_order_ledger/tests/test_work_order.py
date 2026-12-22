from odoo.exceptions import ValidationError

from .common import LedgerCase


class TestOrder(LedgerCase):
    def test_multiple(self):
        c = self.contract()
        a, b = self.order(c), self.order(c)
        self.assertRegex(a.name, r"^WO/\d{4}/\d{5}$")
        self.assertNotEqual(a.name, b.name)
        self.assertEqual(c.work_order_count, 2)
        for vals in ({"title": " "}, {"planned_start_date": "2026-06-02", "planned_end_date": "2026-06-01"}):
            with self.assertRaises(ValidationError):
                self.order(c, **vals)
        a.action_cancel()
        with self.assertRaises(ValidationError):
            self.package(a)
        with self.assertRaises(ValidationError):
            (a | b).write({"notes": "invalid"})

    def test_archive(self):
        c = self.contract()
        o = self.order(c)
        p = self.package(o)
        o.action_cancel()
        self.money(c.contract_amount_untaxed, 0)
        o.active = False
        c.action_cancel()
        c.active = False
        self.money(o.amount_untaxed, 1200000)
        self.assertEqual(c.work_package_count, 1)
        for r in (c, o, p):
            with self.assertRaises(ValidationError):
                r.copy()
            with self.assertRaises(ValidationError):
                r.unlink()
