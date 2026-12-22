import math

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .foundation import Scope


class WorkPackage(models.Model):
    _name = "gt.swol.work.package"
    _inherit = "gt.swol.scope"
    _description = "Subcontract Work Package"
    _order = "sequence, id"
    _fixed = {"work_order_id", "purchase_line_id", "product_id", "uom_id", "contracted_qty", "agreed_rate"}
    _derived = {"contract_id", "company_id", "currency_id", "vendor_id", "project_id", "amount_untaxed", "purchase_order_id"}

    name = fields.Char(required=True)
    parent_state = fields.Selection(related='work_order_id.state')
    sequence = fields.Integer(default=10)
    work_order_id = fields.Many2one("gt.swol.work.order", required=True, index=True, check_company=True, ondelete="restrict")
    contract_id = fields.Many2one(related="work_order_id.contract_id", store=True, index=True)
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="contract_id.currency_id", store=True)
    vendor_id = fields.Many2one(related="contract_id.vendor_id", store=True, index=True)
    project_id = fields.Many2one(related="contract_id.project_id", store=True, index=True)
    purchase_order_id = fields.Many2one(related="contract_id.purchase_order_id")
    package_code = fields.Char(required=True)
    purchase_line_id = fields.Many2one("purchase.order.line", required=True, ondelete="restrict", check_company=True)
    product_id = fields.Many2one("product.product", required=True, readonly=True, check_company=True, ondelete="restrict")
    site_location = fields.Char()
    uom_id = fields.Many2one("uom.uom", string="Unit of Measure", required=True, readonly=True, ondelete="restrict")
    contracted_qty = fields.Float(string="Quantity", required=True, readonly=True, digits="Product Unit")
    agreed_rate = fields.Float(required=True, readonly=True, min_display_digits="Product Price")
    amount_untaxed = fields.Monetary(string="Untaxed Value", compute="_amount")
    _line_unique = models.Constraint("UNIQUE(purchase_line_id)", "This purchase line is already assigned.")
    _code_unique = models.Constraint("UNIQUE(contract_id, package_code)", "Package code already used in this subcontract.")

    @api.depends("contracted_qty", "agreed_rate", "currency_id")
    def _amount(self):
        for rec in self:
            rec.amount_untaxed = rec.currency_id.round(rec.contracted_qty * rec.agreed_rate) if rec.currency_id else 0

    @api.model
    def _snapshot(self, line, contract):
        line.check_access("read")
        if not line or line.order_id != contract.purchase_order_id or line.display_type:
            raise ValidationError(_("Select a commercial line from %s.", contract.purchase_order_id.name))
        product = line.product_id
        product.check_access("read")
        if (product.type != "service" or product.company_id and product.company_id != contract.company_id
                or not line.uom_id or line.uom_id not in line.allowed_uom_ids):
            raise ValidationError(_("%s requires a service with a valid purchase unit.", line.name or line.id))
        qty, price = line.product_qty, line.price_unit
        if (not math.isfinite(qty * price) or line.uom_id.compare(qty, 0) <= 0
                or price <= 0 or contract.currency_id.is_zero(qty * price)):
            raise ValidationError(_("%s needs a finite positive quantity, rate and rounded value.", line.name or line.id))
        if (line.discount or line.document_tax_mode == "tax_included" or any(
                tax._is_price_included(line.document_tax_mode) for tax in line.tax_ids.flatten_taxes_hierarchy())):
            raise ValidationError(_("Remove discounts and included taxes from %s.", line.name or line.id))
        return dict(product_id=product.id, uom_id=line.uom_id.id, contracted_qty=qty, agreed_rate=price)

    @api.onchange("purchase_line_id")
    def _onchange_line(self):
        if self.purchase_line_id and self.contract_id:
            self.update(self._snapshot(self.purchase_line_id, self.contract_id))

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        prepared = []
        for vals in vals_list:
            order = self.env["gt.swol.work.order"].browse(vals.get("work_order_id"))
            order.check_access("read")
            order._editable()
            line = self.env["purchase.order.line"].browse(vals.get("purchase_line_id"))
            snapshot = self._snapshot(line, order.contract_id)
            if any(vals.get(k, v) != v for k, v in snapshot.items()):
                raise ValidationError(_("Use the exact commercial values of %s.", line.name or line.id))
            code = (vals.get("package_code") or "").strip()
            if self.search_count(["|", ("purchase_line_id", "=", line.id), "&",
                                  ("contract_id", "=", order.contract_id.id), ("package_code", "=", code)]):
                raise ValidationError(_("Purchase line or package code %s already assigned.", code))
            prepared.append(dict(vals, package_code=code, **snapshot))
        return super().create(prepared)

    def _changed(self):
        snapshot = self._snapshot(self.purchase_line_id, self.contract_id)
        return any((self[key].id if key.endswith("_id") else self[key]) != value
                   for key, value in snapshot.items())

    def _editable(self):
        super()._editable()
        self.work_order_id._editable()

    def _validate(self):
        super()._validate()
        for rec in self:
            if not rec.package_code.strip() or not rec.name.strip():
                raise ValidationError(_("Enter a package code and scope name."))
            rec.contract_id._check_source()
            if rec._changed():
                raise ValidationError(_("Refresh the purchase values for %s.", rec.package_code))

    def action_refresh(self):
        self.check_access("write")
        self._require_role("officer")
        self._guard_scope()
        self._editable()
        for rec in self:
            rec.contract_id._check_source()
            super(Scope, rec).write(rec._snapshot(rec.purchase_line_id, rec.contract_id))
        self._validate()
        return True

