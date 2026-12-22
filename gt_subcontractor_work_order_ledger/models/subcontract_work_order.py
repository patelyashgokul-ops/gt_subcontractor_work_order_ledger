from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class WorkOrder(models.Model):
    _name = "gt.swol.work.order"
    _inherit = "gt.swol.header"
    _description = "Subcontract Work Order"
    _order = "id desc"
    _fixed = {"name", "contract_id"}
    _derived = {"company_id", "currency_id", "vendor_id", "project_id", "package_count", "amount_untaxed"}

    contract_id = fields.Many2one("gt.swol.contract", required=True, index=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="contract_id.currency_id", store=True)
    vendor_id = fields.Many2one(related="contract_id.vendor_id", store=True, index=True)
    project_id = fields.Many2one(related="contract_id.project_id", store=True, index=True)
    work_order_reference = fields.Char(index=True)
    title = fields.Char(required=True)
    site_location = fields.Char()
    package_ids = fields.One2many("gt.swol.work.package", "work_order_id", context={"active_test": False})
    package_count = fields.Integer(compute="_totals")
    amount_untaxed = fields.Monetary(string="Untaxed Value", compute="_totals")

    @api.depends("package_ids.amount_untaxed")
    def _totals(self):
        for rec in self:
            rec.package_count = len(rec.package_ids)
            rec.amount_untaxed = rec.currency_id.round(sum(rec.package_ids.mapped("amount_untaxed"))) if rec.currency_id else 0

    def _source_company(self, vals):
        parent = self.env["gt.swol.contract"].browse(vals.get("contract_id"))
        parent.check_access("read")
        return parent.company_id

    def _editable(self):
        super()._editable()
        self.contract_id._editable()

    def _validate(self):
        super()._validate()
        for rec in self:
            if not (rec.title or "").strip():
                raise ValidationError(_("Enter a title for %s.", rec.name))
            rec.contract_id._check_source()

    def _check_cancel(self):
        # Retain packages and their commercial identity on cancelled orders.
        return
