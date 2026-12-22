from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class Journal(models.AbstractModel):
    _name = "gt.swol.journal"
    _inherit = "gt.swol.protected"
    _description = "Workflow-only ledger entries"

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(_("Use the document workflow."))

    def write(self, vals):
        raise AccessError(_("Ledger entries are protected."))

    def _append(self, batch):
        # Only validated server-generated values. Strip RPC defaults.
        return super(Journal, self.with_context({}).sudo()).create(batch)

    def _update_entry(self, values):
        return super(Journal, self.with_context({}).sudo()).write(values)


class Adjustment(models.Model):
    _name = "gt.swol.certification.adjustment"
    _inherit = "gt.swol.journal"
    _description = "Certified source reduction"
    _rec_name = "correction_id"

    correction_id = fields.Many2one("gt.swol.certificate.line", required=True, index=True, ondelete="restrict")
    source_id = fields.Many2one("gt.swol.certificate.line", required=True, index=True, ondelete="restrict")
    work_package_id = fields.Many2one(related="source_id.work_package_id", store=True, index=True)
    company_id = fields.Many2one(related="source_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="source_id.currency_id")
    approved_by_id = fields.Many2one(related="correction_id.approved_by_id")
    approved_at = fields.Datetime(related="correction_id.approval_date")
    reduced_qty = fields.Float(required=True, digits="Product Unit")
    reduced_amount = fields.Monetary(required=True)
    _pair = models.Constraint("UNIQUE(correction_id,source_id)", "Duplicate reduction.")

    def _backfill(self):
        lines = self.env["gt.swol.certificate.line"].with_context(active_test=False)
        for line in lines.search([("state", "=", "certified"), ("certified_delta_qty", "<", 0)],
                                 order="work_package_id, certification_sequence"):
            if not line.reduction_ids:
                line._reduce_sources(-line.certified_delta_qty, -line.certified_delta_amount)


class Entry(models.AbstractModel):
    _name = "gt.swol.entry"
    _inherit = "gt.swol.journal"
    _description = "Claim line event"

    claim_line_id = fields.Many2one("gt.swol.claim.line", required=True, index=True, ondelete="restrict")
    claim_id = fields.Many2one(related="claim_line_id.claim_id", store=True, index=True)
    company_id = fields.Many2one(related="claim_line_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="claim_line_id.currency_id")
    contract_id = fields.Many2one(related="claim_line_id.contract_id", store=True, index=True)
    work_order_id = fields.Many2one(related="claim_line_id.work_order_id", store=True, index=True)
    work_package_id = fields.Many2one(related="claim_line_id.work_package_id", store=True, index=True)
    agreed_rate = fields.Float(related="claim_line_id.agreed_rate")


class Allocation(models.Model):
    _name = "gt.swol.allocation"
    _inherit = "gt.swol.entry"
    _description = "Certified claim allocation"
    _rec_name = "claim_id"

    certificate_line_id = fields.Many2one("gt.swol.certificate.line", required=True, index=True, ondelete="restrict")
    certificate_id = fields.Many2one(related="certificate_line_id.certificate_id", store=True, index=True)
    purchase_line_id = fields.Many2one(related="claim_line_id.purchase_line_id")
    uom_id = fields.Many2one(related="claim_line_id.uom_id")
    allocated_qty = fields.Float(required=True, digits="Product Unit")
    allocated_amount = fields.Monetary(required=True)
    reservation_state = fields.Selection([("reserved", "Reserved"), ("released", "Released")], required=True, index=True)
    reserved_by_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    reserved_at = fields.Datetime(required=True)
    released_qty = fields.Float(digits="Product Unit")
    released_amount = fields.Monetary()
    released_by_id = fields.Many2one("res.users", ondelete="restrict")
    released_at = fields.Datetime()
    release_reason = fields.Text()
    _pair = models.Constraint("UNIQUE(claim_line_id,certificate_line_id)", "Already allocated.")
    _positive = models.Constraint("CHECK(allocated_qty > 0 AND allocated_amount >= 0)", "Invalid allocation.")


class Issue(models.Model):
    _name = "gt.swol.exception"
    _inherit = "gt.swol.entry"
    _description = "Claim exception"
    _rec_name = "exception_type"

    exception_type = fields.Char(required=True, index=True)
    severity = fields.Selection([("warning", "Warning"), ("blocking", "Blocking")], required=True)
    description = fields.Text()
    detected_at = fields.Datetime()
    detected_by_id = fields.Many2one("res.users", ondelete="restrict")
    requested_qty = fields.Float()
    requested_rate = fields.Float()
    available_qty = fields.Float()
    excess_qty = fields.Float()
    exposure_amount = fields.Monetary()
    state = fields.Selection([("open", "Open"), ("resolved", "Resolved"), ("superseded", "Superseded")], index=True)
    resolution_note = fields.Text()
    resolved_by_id = fields.Many2one("res.users", ondelete="restrict")
    resolved_at = fields.Datetime()


class Source(models.Model):
    _inherit = "gt.swol.certificate.line"

    adjustment_ids = fields.One2many("gt.swol.certification.adjustment", "source_id")
    reduction_ids = fields.One2many("gt.swol.certification.adjustment", "correction_id")
    allocation_ids = fields.One2many("gt.swol.allocation", "certificate_line_id")
    consumed_qty = fields.Float(compute="_capacity")
    available_source_qty = fields.Float(compute="_capacity")

    @api.depends("state", "certified_delta_qty", "adjustment_ids.reduced_qty",
                 "allocation_ids.reservation_state", "allocation_ids.allocated_qty")
    def _capacity(self):
        for line in self:
            used = sum(line.allocation_ids.filtered(lambda a: a.reservation_state == "reserved").mapped("allocated_qty"))
            line.consumed_qty = used
            free = max(0, line.certified_delta_qty) - used - sum(line.adjustment_ids.mapped("reduced_qty"))
            line.available_source_qty = line.uom_id.round(free) if line.state == "certified" else 0

    def _check_correction(self, approved):
        super()._check_correction(approved)
        package = self.work_package_id
        if (self.uom_id.compare(approved, package.protected_allocated_qty) < 0 or
                self.currency_id.compare_amounts(approved * package.agreed_rate, package.protected_reserved_amount) < 0):
            raise ValidationError(_("Correction would invalidate protected claim reservations."))

    def _record_event(self, values):
        result = super()._record_event(values)
        if values.get("certified_delta_qty", 0) < 0:
            self._reduce_sources(-values["certified_delta_qty"], -values["certified_delta_amount"])
        return result

    def _reduce_sources(self, quantity, amount):
        target = self.corrected_certificate_line_id
        if not target or target.work_package_id != self.work_package_id or target.state != "certified":
            raise ValidationError(_("Missing correction origin for measurement %s.", self.measurement_reference))
        sources = self.with_context(active_test=False).search([
            ("work_package_id", "=", self.work_package_id.id), ("state", "=", "certified"),
            ("certification_sequence", "<", self.certification_sequence), ("certified_delta_qty", ">", 0)],
            order="certification_sequence desc")
        remaining, value, batch = quantity, amount, []
        for source in sources.sorted(key=lambda s: s != target):
            take = min(remaining, source.available_source_qty)
            if take <= 0:
                continue
            remaining = self.uom_id.round(remaining - take)
            part = min(value, self.currency_id.round(take * self.agreed_rate)) if remaining else value
            batch.append(dict(correction_id=self.id, source_id=source.id, reduced_qty=take, reduced_amount=part))
            value = self.currency_id.round(value - part)
            if not remaining:
                break
        if remaining:
            raise ValidationError(_("Cannot reconcile correction %s with free certified work.", self.measurement_reference))
        self.env["gt.swol.certification.adjustment"]._append(batch)


class Ledger(models.AbstractModel):
    _inherit = "gt.swol.scope"

    protected_reserved_amount = fields.Monetary(compute="_reservations")
    available_certified_amount = fields.Monetary(compute="_reservations")
    pending_requested_amount = fields.Monetary(compute="_reservations")
    approved_claim_count = fields.Integer(compute="_reservations")
    pending_claim_count = fields.Integer(compute="_reservations")
    blocking_exception_count = fields.Integer(compute="_reservations")

    @api.depends_context("uid")
    @api.depends("certified_amount_untaxed")
    def _reservations(self):
        key = self._event_key()

        def groups(model, domain, aggregates):
            rows = self.env["gt.swol." + model].with_context(active_test=False)._read_group(
                [(key, "in", self.ids)] + domain, [key], aggregates)
            return {r.id: data for r, *data in rows}

        live = groups("allocation", [("reservation_state", "=", "reserved")],
                      ["allocated_qty:sum", "allocated_amount:sum", "claim_id:count_distinct", "__count"])
        history = groups("allocation", [], ["__count"]) if key == "work_package_id" else {}
        pending = groups("claim.line", [("state", "=", "submitted")], ["requested_amount:sum", "claim_id:count_distinct"])
        issues = groups("exception", [("state", "=", "open"), ("severity", "=", "blocking")], ["__count"])
        for r in self:
            qty, amount, count, rows = live.get(r.id, (0, 0, 0, 0))
            r.protected_reserved_amount = amount
            r.approved_claim_count = count
            r.available_certified_amount = r.currency_id.round(r.certified_amount_untaxed - amount) if r.currency_id else 0
            r.pending_requested_amount, r.pending_claim_count = pending.get(r.id, (0, 0))
            r.blocking_exception_count = issues.get(r.id, (0,))[0]
            if key == "work_package_id":
                r.reservation_version = 2 * history.get(r.id, (0,))[0] - rows
                r.protected_allocated_qty = r.uom_id.round(qty) if r.uom_id else 0
                r.available_claim_qty = r.uom_id.round(r.effective_certified_qty - qty) if r.uom_id else 0

    def action_allocations(self):
        self.ensure_one()
        self.check_access("read")
        self.env["gt.swol.allocation"].check_access("read")
        return dict(type="ir.actions.act_window", name=_("Allocation history"), view_mode="list,form",
                    res_model="gt.swol.allocation", domain=[(self._event_key(), "=", self.id)])


class Package(models.Model):
    _inherit = "gt.swol.work.package"

    reservation_version = fields.Integer(compute="_reservations")
    protected_allocated_qty = fields.Float(compute="_reservations", digits="Product Unit")
    available_claim_qty = fields.Float(compute="_reservations", digits="Product Unit")

