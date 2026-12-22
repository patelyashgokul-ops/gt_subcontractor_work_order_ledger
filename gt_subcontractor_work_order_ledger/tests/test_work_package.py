from odoo.exceptions import ValidationError

from .common import LedgerCase


class TestPackage(LedgerCase):
    def test_flooring(self):
        c = self.contract()
        o = self.order(c)
        p = self.package(o)
        self.assertEqual(p.uom_id, self.unit)
        self.quantity(p.contracted_qty, 10000)
        self.money(p.agreed_rate, 120)
        for amount in (p.amount_untaxed, o.amount_untaxed, c.contract_amount_untaxed):
            self.money(amount, 1200000)
        self.assertTrue(c.action_review())
        self.line.write({"price_unit": 121, "product_qty": 5000})
        self.assertIn("A3", c.validation_status)
        self.money(p.amount_untaxed, 1200000)
        with self.assertRaises(ValidationError):
            c.action_review()
        p.action_refresh()
        self.money(c.contract_amount_untaxed, 605000)
        p.unlink()
        self.money(c.contract_amount_untaxed, 0)

    def test_line_identity(self):
        second = self.make_line(self.po)
        c = self.contract()
        o = self.order(c)
        with self.assertRaises(ValidationError):
            self.package(o, purchase_line_id=self.make_po().order_line.id)
        self.package(o)
        other = self.order(c)
        with self.assertRaises(ValidationError):
            self.package(other, package_code="B")
        with self.assertRaises(ValidationError):
            self.package(other, purchase_line_id=second.id)

    def test_invalid_source(self):
        for field, value in (("product_qty", -1), ("product_qty", 0), ("price_unit", -1),
                             ("price_unit", 0), ("discount", 10), ("uom_id", self.env.ref("uom.product_uom_unit").id)):
            with self.subTest(field=field, value=value), self.assertRaises(ValidationError):
                self.line.write({field: value})
                self.contract()
        goods = self.env["product.product"].create(dict(name="Tiles", type="consu", uom_id=self.unit.id))
        self.line.product_id = goods
        with self.assertRaises(ValidationError):
            self.contract()

    def test_manual(self):
        o = self.order(self.contract())
        for key, value in (("contracted_qty", 1), ("agreed_rate", float("nan")), ("agreed_rate", float("inf")),
                           ("uom_id", self.env.ref("uom.product_uom_unit").id), ("company_id", self.other.id)):
            with self.assertRaises(ValidationError):
                self.package(o, **{key: value})
        p = self.package(o)
        for key in ("agreed_rate", "work_order_id", "company_id", "purchase_line_id", "contracted_qty"):
            with self.assertRaises(ValidationError):
                p.write({key: 1})

    def test_rounding(self):
        self.line.write(dict(product_qty=1, price_unit=1.005))
        second = self.make_line(self.po, 1, 1.005)
        c = self.contract()
        o = self.order(c)
        self.money(self.package(o).amount_untaxed, 1.01)
        self.package(o, package_code="B", purchase_line_id=second.id)
        self.money(o.amount_untaxed, 2.02)
        self.money(c.contract_amount_untaxed, 2.02)

    def test_tax_and_display(self):
        self.po.document_tax_mode = "tax_included"
        with self.assertRaises(ValidationError):
            self.contract()
        self.po.document_tax_mode = "tax_excluded"
        section = self.env["purchase.order.line"].create(dict(
            order_id=self.po.id, name="Heading", product_qty=0, display_type="line_section"))
        order = self.order(self.contract())
        with self.assertRaises(ValidationError):
            self.package(order, purchase_line_id=section.id)

    def test_form_entry(self):
        from odoo.tests import Form

        agreement = Form(self.Contract)
        agreement.purchase_order_id = self.po
        agreement.project_id = self.project
        c = agreement.save()
        order = Form(self.Order)
        order.contract_id = c
        order.title = "Tower A Flooring"
        package = Form(self.Package)
        package.work_order_id = order.save()
        package.name = "Flooring"
        package.package_code = "A3"
        package.purchase_line_id = self.line
        self.money(package.save().amount_untaxed, 1200000)
        self.money(c.contract_amount_untaxed, 1200000)
