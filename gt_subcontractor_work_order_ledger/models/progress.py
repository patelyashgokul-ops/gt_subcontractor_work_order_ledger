from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import SQL

from .foundation import Scope


def serialize(records):
    """Create a row version even for child-only mutations under repeatable read."""
    if not records:
        return
    records.check_access("read")
    records.flush_recordset()
    table = SQL.identifier(records._table)
    records.env.cr.execute(SQL(
        "SELECT id FROM %s WHERE id IN %s ORDER BY id FOR NO KEY UPDATE", table, tuple(records.ids)))
    records.env.cr.execute(SQL(
        "UPDATE %s SET write_date = write_date WHERE id IN %s", table, tuple(records.ids)))
    records.invalidate_recordset(flush=False)


class Progress(models.AbstractModel):
    _inherit = "gt.swol.scope"

    currency_id = fields.Many2one("res.currency")
    certified_amount_untaxed = fields.Monetary(compute="_progress")
    remaining_work_amount = fields.Monetary(compute="_progress")
    completion_percentage = fields.Float(compute="_progress")
    certificate_count = fields.Integer(compute="_progress")
    pending_certificate_count = fields.Integer(compute="_progress")
    certified_package_count = fields.Integer(compute="_progress")

    def _event_key(self):
        return {"gt.swol.contract": "contract_id", "gt.swol.work.order": "work_order_id",
                "gt.swol.work.package": "work_package_id"}[self._name]

    @api.depends_context("uid")
    def _progress(self):
        key = self._event_key()
        lines = self.env["gt.swol.certificate.line"].with_context(active_test=False)
        stats = {}
        if lines.has_access("read"):
            rows = lines._read_group(
                [(key, "in", self.ids), ("state", "in", ["submitted", "certified"])],
                [key, "state"], ["certificate_id:count_distinct", "certified_delta_qty:sum",
                                 "certified_delta_amount:sum", "certification_sequence:max",
                                 "approval_date:max", "work_package_id:count_distinct"])
            stats = {(r.id, state): values for r, state, *values in rows}
        for r in self:
            count, qty, amount, version, date, packages = stats.get(
                (r.id, "certified"), (0, 0, 0, 0, False, 0))
            r.certificate_count = count
            r.pending_certificate_count = stats.get((r.id, "submitted"), (0,))[0]
            r.certified_package_count = packages
            total = r.contract_amount_untaxed if key == "contract_id" else r.amount_untaxed
            r.certified_amount_untaxed = r.currency_id.round(amount) if r.currency_id else 0
            r.remaining_work_amount = r.currency_id.round(total - amount) if r.currency_id else 0
            if key == "work_package_id":
                r.certification_version = version
                r.last_certification_date = date
                r.effective_certified_qty = r.uom_id.round(qty) if r.uom_id else 0
                r.remaining_work_qty = r.uom_id.round(r.contracted_qty - qty) if r.uom_id else 0
                amount, total = r.effective_certified_qty, r.contracted_qty
            r.completion_percentage = 100 * amount / total if total else 0

    def action_history(self):
        self.ensure_one()
        self.check_access("read")
        self.env["gt.swol.certificate.line"].check_access("read")
        return dict(type="ir.actions.act_window", name=_("Certification History"),
                    res_model="gt.swol.certificate.line", view_mode="list",
                    domain=[(self._event_key(), "=", self.id), ("state", "=", "certified")],
                    context={"active_test": False})


class Package(models.Model):
    _inherit = "gt.swol.work.package"

    prepared = fields.Boolean(related="contract_id.prepared")
    certification_version = fields.Integer(compute="_progress")
    effective_certified_qty = fields.Float(compute="_progress", digits="Product Unit")
    remaining_work_qty = fields.Float(compute="_progress", digits="Product Unit")
    last_certification_date = fields.Datetime(compute="_progress")

    def _lock_packages(self):
        serialize(self)


class Order(models.Model):
    _inherit = "gt.swol.work.order"

    prepared = fields.Boolean(related="contract_id.prepared")


class Contract(models.Model):
    _inherit = "gt.swol.contract"

    prepared = fields.Boolean(readonly=True, tracking=True, copy=False, index=True)

    def _lock_scope(self):
        serialize(self)

    def _set_prepared(self, value):
        self.ensure_one()
        self.check_access("write")
        self._require_role("manager")
        self._lock_scope()
        serialize(self.purchase_order_id)
        self.work_order_ids.package_ids._lock_packages()
        if self.state != "draft" or self.prepared == value:
            raise ValidationError(_("Scope status already changed."))
        if value:
            self._review()
        elif self.env["gt.swol.claim"].with_context(active_test=False).search_count([("contract_id", "=", self.id)]):
            raise ValidationError(_("Registered claims require a frozen scope."))
        elif self.env["gt.swol.certificate"].with_context(active_test=False).search_count([
                ("contract_id", "=", self.id), ("state", "in", ["submitted", "certified"])]):
            raise ValidationError(_("Submitted or certified measurements require a frozen scope."))
        super(Scope, self).write({"prepared": value})
        self.message_post(body=_("Scope prepared") if value else _("Scope unprepared"))
        return True

    def action_prepare(self):
        return self._set_prepared(True)

    def action_unprepare(self):
        return self._set_prepared(False)


class Purchase(models.Model):
    _inherit = "purchase.order"

    def _guard_enrollment(self):
        # A buyer need not have ledger rights. Reveal only a yes/no refusal.
        orders = self.filtered(lambda order: order.state == "purchase")
        serialize(orders)
        if orders and self.env["gt.swol.contract"].sudo().with_context(active_test=False).search_count([
                ("purchase_order_id", "in", orders.ids), ("prepared", "=", True)], limit=1):
            raise ValidationError(_("Commercial changes require an unprepared subcontract."))

    def write(self, vals):
        if {"company_id", "currency_id", "partner_id", "state", "document_tax_mode", "fiscal_position_id"} & vals.keys():
            self.check_access("write")
            self._guard_enrollment()
        return super().write(vals)


class PurchaseLine(models.Model):
    _inherit = "purchase.order.line"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.order_id._guard_enrollment()
        return lines

    def write(self, vals):
        if {"order_id", "product_qty", "price_unit", "uom_id", "product_id", "discount",
                "tax_ids", "display_type", "product_uom_qty", "analytic_distribution", "is_downpayment", "document_tax_mode"} & vals.keys():
            self.check_access("write")
            (self.order_id | self.env["purchase.order"].browse(vals.get("order_id")))._guard_enrollment()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _protect_scope(self):
        self.order_id._guard_enrollment()
