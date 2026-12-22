import math

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .certificate import allow


class ClaimLine(models.Model):
    _name = "gt.swol.claim.line"
    _inherit = "gt.swol.protected"
    _description = "Incremental claim"
    _rec_name = "work_package_id"
    _draft = {"requested_qty", "requested_rate"}
    _inputs = _draft | {"claim_id", "work_package_id"}

    claim_id = fields.Many2one("gt.swol.claim", required=True, index=True, ondelete="restrict", check_company=True)
    state = fields.Selection(related="claim_id.state", store=True, index=True)
    company_id = fields.Many2one(related="claim_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="claim_id.currency_id", store=True)
    contract_id = fields.Many2one(related="claim_id.contract_id", store=True, index=True)
    work_package_id = fields.Many2one("gt.swol.work.package", required=True, index=True, ondelete="restrict", check_company=True)
    work_order_id = fields.Many2one(related="work_package_id.work_order_id", store=True, index=True)
    purchase_line_id = fields.Many2one(related="work_package_id.purchase_line_id")
    product_id = fields.Many2one(related="work_package_id.product_id")
    description = fields.Char(related="work_package_id.name")
    uom_id = fields.Many2one(related="work_package_id.uom_id")
    contracted_qty = fields.Float(related="work_package_id.contracted_qty")
    agreed_rate = fields.Float(related="work_package_id.agreed_rate", min_display_digits="Product Price")
    requested_qty = fields.Float(required=True, string="Incremental quantity")
    requested_rate = fields.Float(required=True, min_display_digits="Product Price")
    requested_amount = fields.Monetary(compute="_requested", store=True)
    contractual_amount = fields.Monetary(compute="_requested", store=True)
    rate_difference = fields.Float(compute="_requested", store=True)
    approved_qty = fields.Float(readonly=True)
    approved_amount = fields.Monetary(readonly=True)
    allocation_ids = fields.One2many("gt.swol.allocation", "claim_line_id")
    certification_version = fields.Integer(readonly=True)
    reservation_version = fields.Integer(readonly=True)
    baseline = fields.Json(readonly=True)
    preview = fields.Text(readonly=True)
    reviewer_notes = fields.Text()
    effective_certified_qty = fields.Float(compute="_context_values")
    previously_allocated_qty = fields.Float(compute="_context_values")
    available_claim_qty = fields.Float(compute="_context_values")
    excess_qty = fields.Float(compute="_context_values")
    potential_excess_amount = fields.Monetary(compute="_context_values")
    validation_status = fields.Char(readonly=True)
    _unique = models.Constraint("UNIQUE(claim_id,work_package_id)", "Use one row per package.")

    @api.depends("requested_rate", "requested_qty", "agreed_rate", "currency_id")
    def _requested(self):
        for l in self:
            rounded = l.currency_id.round if l.currency_id else float
            l.requested_amount = rounded(l.requested_rate * l.requested_qty)
            l.contractual_amount = rounded(l.agreed_rate * l.requested_qty)
            l.rate_difference = l.requested_rate - l.agreed_rate

    @api.depends("baseline", "state", "requested_qty", "work_package_id.available_claim_qty")
    def _context_values(self):
        for l in self:
            p = l.work_package_id
            snap = l.baseline if l.state and l.state != "draft" and l.baseline else {}
            l.effective_certified_qty = snap.get("certified", p.effective_certified_qty)
            l.previously_allocated_qty = snap.get("protected", p.protected_allocated_qty)
            l.available_claim_qty = snap.get("available", p.available_claim_qty)
            l.excess_qty = max(0, p.uom_id.round(l.requested_qty - l.available_claim_qty)) if p else 0
            l.potential_excess_amount = p.currency_id.round(l.excess_qty * p.agreed_rate) if p else 0

    def _check_input(self, claim, package, qty, rate):
        package.check_access("read")
        if (not package or not claim.contract_id.prepared or package.contract_id != claim.contract_id
                or package.parent_state != "draft" or package.purchase_line_id.order_id != claim.purchase_order_id
                or package.company_id != claim.company_id or package.currency_id != claim.currency_id
                or package.vendor_id != claim.vendor_id or package.purchase_line_id.uom_id != package.uom_id):
            raise ValidationError(_("Choose an active package of the same prepared agreement."))
        try:
            q, r = float(qty), float(rate)
            if (q > 0 and r > 0 and math.isfinite(q * r) and math.isfinite(q * package.agreed_rate)
                    and math.isclose(package.uom_id.round(q), q, rel_tol=0, abs_tol=1e-10)
                    and package.uom_id.compare(q, 0) > 0):
                return
        except (ValueError, TypeError, OverflowError):
            pass
        raise ValidationError(_("Use finite positive rates and positive quantities at the package unit precision."))

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        seen = set()
        for v in vals_list:
            allow(v, self._inputs)
            claim = self.env["gt.swol.claim"].browse(v.get("claim_id"))
            claim._guard("draft", "accountant")
            p = self.env["gt.swol.work.package"].browse(v.get("work_package_id"))
            self._check_input(claim, p, v.get("requested_qty"), v.get("requested_rate"))
            if p in claim.line_ids.work_package_id or (claim.id, p.id) in seen:
                raise ValidationError(_("Duplicate work package."))
            seen.add((claim.id, p.id))
        return super().create(vals_list)

    def write(self, vals):
        self.check_access("write")
        for l in self:
            if set(vals) == {"reviewer_notes"}:
                l.claim_id._guard("submitted", "reviewer")
            else:
                allow(vals, self._draft)
                l.claim_id._guard("draft", "accountant")
                l._check_input(l.claim_id, l.work_package_id, vals.get("requested_qty", l.requested_qty),
                               vals.get("requested_rate", l.requested_rate))

        if set(vals) != {"reviewer_notes"}:
            vals = dict(vals, preview=False, validation_status=False, baseline=False)
        return super().write(vals)

    def _snapshot(self, **values):
        return super().write(values)

    def _plan(self, sources):
        p = self.work_package_id
        self._check_input(self.claim_id, p, self.requested_qty, self.requested_rate)
        unit, currency = p.uom_id, p.currency_id
        free = p.available_claim_qty
        if (unit.compare(sum(s.available_source_qty for s in sources), free)
                or any(s.available_source_qty < 0 or s.contract_id != self.contract_id for s in sources)
                or unit.compare(p.effective_certified_qty, p.contracted_qty) > 0
                or currency.compare_amounts(p.certified_amount_untaxed, p.effective_certified_qty * p.agreed_rate)):
            raise ValidationError(_("Reconcile certificate history for %s.", p.package_code))
        excess = max(0, unit.round(self.requested_qty - free))
        issues = {}
        if excess:
            issues["Excess quantity"] = currency.round(excess * p.agreed_rate)
        if self.requested_rate != p.agreed_rate:
            issues["Rate mismatch"] = currency.round(max(0, self.rate_difference) * self.requested_qty)
        if currency.compare_amounts(self.contractual_amount, p.available_certified_amount) > 0 and not excess:
            issues["Rounding conflict - revise quantity or consolidate claims"] = 0
        plan, details = [], []
        remaining, value = self.requested_qty, self.contractual_amount
        for s in sources:
            take = min(remaining, s.available_source_qty)
            if take <= 0:
                continue
            remaining = unit.round(remaining - take)
            part = min(value, currency.round(take * p.agreed_rate)) if remaining else value
            value = currency.round(value - part)
            plan.append([s.id, take, part])
            details.append(_("%(cert)s / %(ref)s · certified %(qty)s · reserved %(used)s · free %(free)s · propose %(take)s (%(value)s)",
                             cert=s.certificate_id.name, ref=s.measurement_reference, qty=s.certified_delta_qty,
                             used=s.consumed_qty, free=s.available_source_qty, take=take, value=part))
            if not remaining:
                break
        if remaining and not excess:
            raise ValidationError(_("Insufficient eligible sources."))
        snap = dict(package=p.id, certification_version=p.certification_version, reservation_version=p.reservation_version,
                    certified=p.effective_certified_qty, protected=p.protected_allocated_qty, available=free,
                    value=p.available_certified_amount, requested=self.requested_qty, rate=self.requested_rate,
                    agreed=p.agreed_rate, subtotal=self.contractual_amount, plan=plan)
        if self.state == "submitted":
            if self.certification_version != p.certification_version:
                issues["Stale certification"] = 0
            if self.reservation_version != p.reservation_version:
                issues["Stale reservation"] = 0
            if self.baseline != snap and not issues:
                issues["Stale preview"] = 0
        return snap, "\n".join(details), issues


