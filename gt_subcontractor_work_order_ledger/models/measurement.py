import math

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .certificate import allow, normalize


class Measurement(models.Model):
    _name = "gt.swol.certificate.line"
    _inherit = "gt.swol.protected"
    _description = "Package Measurement"
    _rec_name = "measurement_reference"
    _order = "work_package_id, certification_sequence, id"
    _draft = {"measurement_location", "measurement_method", "engineer_notes", "cumulative_measured_qty", "evidence_ids"}
    _inputs = _draft | {"certificate_id", "work_package_id", "measurement_reference"}

    certificate_id = fields.Many2one("gt.swol.certificate", required=True, index=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="certificate_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="certificate_id.currency_id", store=True)
    contract_id = fields.Many2one(related="certificate_id.contract_id", store=True, index=True)
    work_order_id = fields.Many2one(related="certificate_id.work_order_id", store=True, index=True)
    work_package_id = fields.Many2one("gt.swol.work.package", required=True, index=True, check_company=True, ondelete="restrict")
    state = fields.Selection(related="certificate_id.state", store=True, index=True)
    approval_date = fields.Datetime(related="certificate_id.approval_date", store=True)
    measurement_date = fields.Date(related="certificate_id.measurement_date")
    approved_by_id = fields.Many2one(related="certificate_id.approved_by_id")
    certificate_type = fields.Selection(related="certificate_id.certificate_type")
    product_id = fields.Many2one(related="work_package_id.product_id")
    description = fields.Char(related="work_package_id.name")
    uom_id = fields.Many2one(related="work_package_id.uom_id")
    contracted_qty = fields.Float(related="work_package_id.contracted_qty")
    agreed_rate = fields.Float(related="work_package_id.agreed_rate")
    measurement_reference = fields.Char(required=True)
    normalized_measurement_reference = fields.Char(required=True, readonly=True, index=True)
    measurement_location = fields.Char()
    measurement_method = fields.Char()
    engineer_notes = fields.Text()
    reviewer_notes = fields.Text()
    evidence_ids = fields.One2many("gt.swol.evidence", "line_id")
    baseline_qty = fields.Float(readonly=True, digits="Product Unit")
    previous_certified_qty = fields.Float(compute="_preview", digits="Product Unit")
    cumulative_measured_qty = fields.Float(required=True, digits="Product Unit")
    incremental_measured_qty = fields.Float(compute="_preview", digits="Product Unit")
    approved_cumulative_qty = fields.Float(digits="Product Unit")
    certified_delta_qty = fields.Float(readonly=True, digits="Product Unit")
    remaining_contract_qty = fields.Float(compute="_preview", digits="Product Unit")
    stale = fields.Boolean(compute="_preview")
    certified_delta_amount = fields.Monetary(readonly=True)
    certification_sequence = fields.Integer(index=True, readonly=True)
    previous_certificate_line_id = fields.Many2one("gt.swol.certificate.line", readonly=True, ondelete="restrict")
    corrected_certificate_line_id = fields.Many2one("gt.swol.certificate.line", readonly=True, ondelete="restrict")
    _identity = models.Constraint("UNIQUE(work_package_id,normalized_measurement_reference)", "Duplicate measurement.")
    _one = models.Constraint("UNIQUE(certificate_id,work_package_id)", "Use one line per package.")
    _event = models.Constraint("UNIQUE(work_package_id,certification_sequence)", "Duplicate certification event.")

    @api.depends("work_package_id", "state", "baseline_qty", "cumulative_measured_qty", "certified_delta_qty",
                 "previous_certificate_line_id", "work_package_id.effective_certified_qty",
                 "work_package_id.certification_version")
    def _preview(self):
        for line in self:
            package = line.work_package_id
            previous = package.effective_certified_qty if not line.state or line.state == "draft" else line.baseline_qty
            line.previous_certified_qty = previous
            line.incremental_measured_qty = line.cumulative_measured_qty - previous
            line.remaining_contract_qty = package.contracted_qty - previous - line.certified_delta_qty
            line.stale = line.state == "submitted" and (
                package.certification_version != line.previous_certificate_line_id.certification_sequence)

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        seen = set()
        batch = []
        for v in vals_list:
            allow(v, self._inputs)
            self._validate_numbers(v)
            c = self.env["gt.swol.certificate"].browse(v.get("certificate_id"))
            c._guard(["draft"])
            p = self.env["gt.swol.work.package"].browse(v.get("work_package_id"))
            p.check_access("read")
            if not p or p.work_order_id != c.work_order_id:
                raise ValidationError(_("Use a package from this work order."))
            key = normalize(v.get("measurement_reference"))
            if (c.id, p.id) in seen or self.search_count([
                    ("work_package_id", "=", p.id), "|", ("certificate_id", "=", c.id),
                    ("normalized_measurement_reference", "=", key)]):
                raise ValidationError(_("Duplicate package or measurement for %s.", p.package_code))
            seen.add((c.id, p.id))
            source = c.corrected_certificate_id.line_ids.filtered(lambda l: l.work_package_id == p)
            if c.corrected_certificate_id and not source:
                raise ValidationError(_("The source did not certify this package."))
            batch.append(dict(v, normalized_measurement_reference=key, corrected_certificate_line_id=source.id))
        return super().create(batch)

    def _validate_numbers(self, vals):
        for key in ("cumulative_measured_qty", "approved_cumulative_qty"):
            if key in vals:
                try:
                    if math.isfinite(float(vals[key])):
                        continue
                except (TypeError, ValueError, OverflowError):
                    pass
                raise ValidationError(_("Enter finite quantities."))

    def write(self, vals):
        self._validate_numbers(vals)
        self.check_access("write")
        for c in self.certificate_id:
            if c.state == "submitted":
                c._guard(["submitted"], True)
                allow(vals, {"approved_cumulative_qty", "reviewer_notes"})
            else:
                c._guard(["draft"])
                allow(vals, self._draft)
        return super().write(vals)

    @api.constrains("cumulative_measured_qty", "approved_cumulative_qty")
    def _finite(self):
        for l in self:
            if not all(map(math.isfinite, [l.cumulative_measured_qty, l.approved_cumulative_qty])):
                raise ValidationError(_("Enter finite quantities."))

    def _check_correction(self, approved):
        # Phase 3 must extend this locked check for protected allocations.
        source = self.corrected_certificate_line_id
        if (source.state != "certified" or source.certificate_id != self.certificate_id.corrected_certificate_id
                or source.work_package_id != self.work_package_id or source.uom_id != self.uom_id
                or source.agreed_rate != self.agreed_rate or self.uom_id.compare(approved, self.cumulative_measured_qty)):
            raise ValidationError(_("Use the exact supported correction and certified source."))

    def _record_event(self, values):
        return super().write(values)

    def _snapshot_event(self, final, latest):
        p, unit = self.work_package_id, self.uom_id
        previous = p.effective_certified_qty
        if self.work_order_id != p.work_order_id or normalize(self.measurement_reference) != self.normalized_measurement_reference:
            raise ValidationError(_("Invalid measurement identity."))
        if final and (self.previous_certificate_line_id.id != (latest.id if latest else False)
                      or unit.compare(previous, self.baseline_qty)):
            raise ValidationError(_("Stale package %(code)s: %(old)s is now %(new)s. Withdraw and resubmit.",
                                    code=p.package_code, old=self.baseline_qty, new=previous))
        self.evidence_ids._verify()
        self._finite()
        measured = unit.round(self.cumulative_measured_qty)
        approved = unit.round(self.approved_cumulative_qty) if final else measured
        if unit.compare(measured, 0) < 0 or unit.compare(measured, p.contracted_qty) > 0:
            raise ValidationError(_("Measurement outside the agreed quantity for %s.", p.package_code))
        change = unit.compare(approved, previous)
        if not change:
            raise ValidationError(_("No new quantity for %s.", p.package_code))
        if self.corrected_certificate_line_id:
            self._check_correction(approved)
        elif change < 0 or unit.compare(approved, measured) > 0:
            raise ValidationError(_("Approve a positive increment within the reported quantity."))
        elif unit.compare(approved, measured) and not (self.reviewer_notes or "").strip():
            raise ValidationError(_("Explain the partial approval."))
        if not final:
            return dict(baseline_qty=previous, previous_certificate_line_id=latest.id if latest else False,
                        approved_cumulative_qty=measured, reviewer_notes=False)
        rounded = self.currency_id.round
        return dict(certification_sequence=p.certification_version + 1,
                    certified_delta_qty=unit.round(approved - previous),
                    certified_delta_amount=rounded(rounded(approved * p.agreed_rate) - rounded(previous * p.agreed_rate)))
