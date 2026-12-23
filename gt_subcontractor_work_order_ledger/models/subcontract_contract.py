from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class Contract(models.Model):
    _name = "gt.swol.contract"
    _inherit = ["gt.swol.header", "mail.thread", "mail.activity.mixin"]
    _description = "Subcontract Agreement"
    _order = "id desc"
    _fixed = {"name", "purchase_order_id", "company_id", "currency_id", "vendor_id", "project_id"}
    _derived = {"prepared", "work_order_count", "work_package_count", "contract_amount_untaxed", "validation_status", "enrollment_ids", "billing_file_ids"}

    state = fields.Selection(tracking=True)
    company_id = fields.Many2one("res.company", required=True, index=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one("res.currency", required=True, readonly=True)
    vendor_id = fields.Many2one("res.partner", required=True, index=True, check_company=True, ondelete="restrict")
    project_id = fields.Many2one("project.project", required=True, index=True, check_company=True, ondelete="restrict")
    purchase_order_id = fields.Many2one("purchase.order", required=True, check_company=True, ondelete="restrict")
    contract_reference = fields.Char(index=True, tracking=True)
    contract_date = fields.Date(required=True, default=fields.Date.context_today)
    work_order_ids = fields.One2many("gt.swol.work.order", "contract_id", context={"active_test": False})
    work_order_count = fields.Integer(compute="_totals")
    work_package_count = fields.Integer(compute="_totals")
    contract_amount_untaxed = fields.Monetary(compute="_totals", string="Untaxed Value")
    validation_status = fields.Text(compute="_status")
    _po_unique = models.Constraint("UNIQUE(purchase_order_id)", "This purchase order already has a subcontract.")

    @api.depends("work_order_ids.state", "work_order_ids.amount_untaxed", "work_order_ids.package_count")
    def _totals(self):
        for rec in self:
            orders = rec.work_order_ids
            rec.work_order_count = len(orders)
            rec.work_package_count = sum(orders.mapped("package_count"))
            rec.contract_amount_untaxed = rec.currency_id.round(sum(
                o.amount_untaxed for o in orders if o.state == "draft"
            )) if rec.currency_id else 0

    def _source_company(self, vals):
        return self.env["res.company"].browse(vals["company_id"])

    @api.onchange("purchase_order_id")
    def _onchange_purchase(self):
        self.vendor_id = self.purchase_order_id.partner_id
        self.currency_id = self.purchase_order_id.currency_id

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        prepared = []
        for vals in vals_list:
            po = self.env["purchase.order"].browse(vals.get("purchase_order_id"))
            po.check_access("read")
            if not po or vals.get("currency_id", po.currency_id.id) != po.currency_id.id:
                raise ValidationError(_("Select a purchase order and use its currency."))
            if self.with_context(active_test=False).search_count([("purchase_order_id", "=", po.id)]):
                raise ValidationError(_("%s is already enrolled.", po.name))
            prepared.append(dict(vals, currency_id=po.currency_id.id,
                                 company_id=vals.get("company_id", self.env.company.id)))
        return super().create(prepared)

    def _check_source(self):
        self.ensure_one()
        po = self.purchase_order_id
        for record in (po, self.project_id, self.vendor_id):
            record.check_access("read")
        if po.company_id != self.company_id or self.project_id.company_id != self.company_id:
            raise ValidationError(_("%s requires a company-specific project and PO in the same company.", self.name))
        if po.partner_id != self.vendor_id or po.currency_id != self.currency_id or po.state != "purchase":
            raise ValidationError(_("%s must be confirmed with the original supplier and currency.", po.name))
        lines = po.order_line.filtered(lambda line: not line.display_type)
        if not lines:
            raise ValidationError(_("%s has no service lines.", po.name))
        for line in lines:
            self.env["gt.swol.work.package"]._snapshot(line, self)

    def _validate(self):
        super()._validate()
        for rec in self:
            rec._check_source()

    def _check_cancel(self):
        if any(o.state != "cancel" for o in self.work_order_ids):
            raise ValidationError(_("Cancel the draft work orders first."))

    def _review(self):
        if self.state == "draft":
            self._editable()
        self._check_source()
        orders = self.work_order_ids.filtered(lambda o: o.state == "draft")
        if not orders or any(not o.package_ids for o in orders):
            raise ValidationError(_("%s needs a package in each draft work order.", self.name))
        packages = orders.package_ids
        changed = packages.filtered(lambda p: p._changed())
        if changed:
            raise ValidationError(_("Review changed packages: %s", ", ".join(changed.mapped("package_code"))))
        if self.purchase_order_id.order_line.filtered(lambda l: not l.display_type) - packages.purchase_line_id:
            raise ValidationError(_("%s has unassigned service lines.", self.purchase_order_id.name))

    @api.depends_context("uid", "company")
    @api.depends("state", "work_order_ids.state", "work_order_ids.package_ids.amount_untaxed",
                 "purchase_order_id.state", "purchase_order_id.partner_id", "purchase_order_id.currency_id",
                 "purchase_order_id.order_line.product_qty", "purchase_order_id.order_line.price_unit",
                 "purchase_order_id.order_line.discount", "purchase_order_id.order_line.tax_ids",
                 "purchase_order_id.order_line.product_id", "purchase_order_id.order_line.uom_id",
                 "purchase_order_id.document_tax_mode", "work_order_ids.package_ids.package_code",
                 "work_order_ids.package_ids.product_id", "work_order_ids.package_ids.uom_id", "project_id.company_id")
    def _status(self):
        for rec in self:
            if not rec.id or rec.state != "draft":
                rec.validation_status = _("Review unavailable")
                continue
            try:
                rec._review()
            except AccessError:
                rec.validation_status = _("Source access required")
            except ValidationError as error:
                rec.validation_status = str(error)
            else:
                rec.validation_status = _("Draft scope matches purchase order")

    def action_review(self):
        self.check_access("read")
        self._require_role("manager")
        for rec in self:
            rec._review()
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"message": _("Draft scope matches. Billing remains uncontrolled."), "type": "info"}}
