from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, new_test_user

MODULE = "gt_subcontractor_work_order_ledger."


class LedgerCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.inr = cls.env.ref("base.INR")
        cls.inr.active = True
        cls.company = cls.make_company("ABC Construction Company")
        cls.other = cls.make_company("Second Construction Company")
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=[cls.company.id, cls.other.id]))
        cls.env.user.company_ids = [Command.link(c.id) for c in (cls.company, cls.other)]
        cls.project = cls.make_project(cls.company)
        cls.vendor = cls.make_vendor()
        cls.unit = cls.env.ref("uom.product_uom_square_foot")
        cls.unit.active = True
        cls.service = cls.make_service()
        cls.po = cls.make_po()
        cls.line = cls.po.order_line
        cls.Contract = cls.env["gt.swol.contract"]
        cls.Order = cls.env["gt.swol.work.order"]
        cls.Package = cls.env["gt.swol.work.package"]

    @classmethod
    def make_company(cls, name):
        if cls.env["res.company"].search_count([("name", "=", name)]):
            name += " (test)"
        return cls.env["res.company"].create(dict(name=name, currency_id=cls.inr.id))

    @classmethod
    def make_project(cls, company):
        return cls.env["project.project"].with_company(company).create(
            dict(name="Skyline Commercial Tower", company_id=company.id))

    @classmethod
    def make_vendor(cls):
        return cls.env["res.partner"].create(dict(name="Precision Flooring Contractors", is_company=True))

    @classmethod
    def make_service(cls):
        return cls.env["product.product"].create(dict(name="Flooring", type="service", uom_id=cls.unit.id,
                                                      purchase_method="purchase"))

    @classmethod
    def make_line(cls, po, qty=10000, rate=120):
        return cls.env["purchase.order.line"].with_company(po.company_id).create(dict(
            order_id=po.id, product_id=cls.service.id, product_qty=qty, uom_id=cls.unit.id,
            price_unit=rate, tax_ids=[Command.clear()]))

    @classmethod
    def make_po(cls, company=None, confirm=True):
        company = company or cls.company
        po = cls.env["purchase.order"].with_company(company).create(dict(
            company_id=company.id, partner_id=cls.vendor.id, currency_id=cls.inr.id))
        cls.make_line(po)
        if confirm:
            po.button_confirm()
        return po

    def contract(self, **kw):
        vals = dict(company_id=self.company.id, project_id=self.project.id, vendor_id=self.vendor.id,
                    purchase_order_id=self.po.id, contract_reference="Flooring Installation Agreement")
        return self.Contract.create(vals | kw)

    def order(self, contract, **kw):
        return self.Order.create(dict(contract_id=contract.id, title="Tower A Flooring") | kw)

    def package(self, order, **kw):
        return self.Package.create(dict(work_order_id=order.id, purchase_line_id=self.line.id,
                                        name="Tower A / Floor 3", package_code="A3") | kw)

    def user(self, role, native=False):
        groups = MODULE + "group_" + role if role else "base.group_user"
        if native:
            groups += ",purchase.group_purchase_user,project.group_project_user"
        return new_test_user(self.env, context={"no_reset_password": True}, login="test_swol_" + role, groups=groups,
                             company_id=self.company.id, company_ids=[Command.set([self.company.id, self.other.id])])

    def allowed(self, record, user, company=None):
        return record.with_user(user).with_context(allowed_company_ids=[(company or self.company).id])

    def denied(self, fn, *args):
        with self.assertRaises(AccessError):
            fn(*args)

    def money(self, value, expected):
        self.assertEqual(self.inr.compare_amounts(value, expected), 0)

    def quantity(self, value, expected):
        self.assertEqual(self.unit.compare(value, expected), 0)
