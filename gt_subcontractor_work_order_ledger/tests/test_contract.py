from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import ValidationError

from .common import LedgerCase


class TestContract(LedgerCase):
    def test_identity(self):
        first = self.contract(name="manual")
        self.assertRegex(first.name, r"^SC/\d{4}/\d{5}$")
        self.assertEqual(first.currency_id, self.inr)
        self.assertNotEqual(first.name, self.contract(purchase_order_id=self.make_po().id).name)
        with self.assertRaises(ValidationError):
            self.contract()

    def test_vendor_state(self):
        with self.assertRaises(ValidationError):
            self.contract(vendor_id=self.make_vendor().id)
        with self.assertRaises(ValidationError):
            self.contract(purchase_order_id=self.make_po(confirm=False).id)

    def test_lifecycle(self):
        c = self.contract()
        for state in ("active", "cancel", "closed", "hold"):
            with self.assertRaises(ValidationError):
                c.with_context(allow_state_change=True).write({"state": state})
        c.action_cancel()
        c.active = False
        self.assertEqual(c.state, "cancel")
        for operation in (c.unlink, lambda: c.write({"notes": "change"}), self.contract, lambda: self.order(c)):
            with self.assertRaises(ValidationError):
                operation()

    def test_native_invoice(self):
        po = self.make_po()
        self.assertEqual(po.state, "purchase")
        self.quantity(po.order_line.qty_received, 0)
        self.quantity(po.order_line.qty_invoiced, 0)
        self.assertEqual(po.order_line._prepare_account_move_line()["purchase_line_id"], po.order_line.id)
        self.assertFalse(po.invoice_ids)


class TestNativeBilling(AccountTestInvoicingCommon):
    def test_unrelated_posting(self):
        self.product_a.purchase_method = "purchase"
        po = self.env["purchase.order"].create(dict(
            partner_id=self.partner_a.id,
            order_line=[Command.create(dict(product_id=self.product_a.id, product_qty=2,
                                            uom_id=self.product_a.uom_id.id, price_unit=50))]))
        po.button_confirm()
        po.action_create_invoice()
        bill = po.invoice_ids
        self.assertEqual(bill.state, "draft")
        bill.invoice_date = fields.Date.today()
        bill.action_post()
        self.assertEqual(bill.state, "posted")
        self.assertEqual(po.order_line.qty_invoiced, 2)
