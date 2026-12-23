from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .foundation import MODULE
from .progress import serialize


def normalize(value):
    key = " ".join((value or "").split()).casefold()
    if not key or len(key) > 200:
        raise ValidationError("Enter a reference of up to 200 characters.")
    return key


def allow(vals, keys):
    if vals.keys() - keys:
        raise AccessError(_("Protected ledger fields cannot be changed (%s).", ", ".join(sorted(vals.keys() - keys))))


class Protected(models.AbstractModel):
    _name = "gt.swol.protected"
    _description = "Certification input safeguards"
    _check_company_auto = True
    _inputs = set()

    @api.model
    def default_get(self, names):
        return {k: v for k, v in super().default_get(names).items() if k in self._inputs}

    def copy(self, default=None):
        raise ValidationError(_("Start a new document with fresh measurement identities."))

    @api.ondelete(at_uninstall=False)
    def _retain(self):
        raise AccessError(_("Retain the original document and its measurement identities."))


class Certificate(models.Model):
    _name = "gt.swol.certificate"
    _inherit = ["gt.swol.protected", "mail.thread", "mail.activity.mixin"]
    _description = "Completion Certificate"
    _order = "id desc"
    _draft = {"measurement_date", "period_start", "period_end", "notes", "correction_reason",
              "line_ids", "reviewer_id"}
    _inputs = _draft | {"contract_id", "work_order_id", "external_reference", "corrected_certificate_id"}

    name = fields.Char(required=True, readonly=True, index=True)
    active = fields.Boolean(default=True)
    contract_id = fields.Many2one("gt.swol.contract", required=True, index=True, ondelete="restrict", check_company=True)
    work_order_id = fields.Many2one("gt.swol.work.order", required=True, index=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="contract_id.currency_id", store=True)
    vendor_id = fields.Many2one(related="contract_id.vendor_id", store=True, index=True)
    project_id = fields.Many2one(related="contract_id.project_id", store=True, index=True)
    certificate_type = fields.Selection([("regular", "Regular Completion"), ("correction", "Correction")],
                                        required=True, readonly=True, index=True)
    external_reference = fields.Char(required=True)
    normalized_external_reference = fields.Char(required=True, readonly=True, index=True)
    measurement_date = fields.Date(required=True, default=fields.Date.context_today)
    period_start = fields.Date()
    period_end = fields.Date()
    submission_date = fields.Datetime(readonly=True)
    approval_date = fields.Datetime(readonly=True)
    rejection_date = fields.Datetime(readonly=True)
    prepared_by_id = fields.Many2one("res.users", readonly=True, required=True, ondelete="restrict")
    submitted_by_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    approved_by_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    rejected_by_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    reviewer_id = fields.Many2one("res.users", check_company=True)
    review_activity_id = fields.Many2one("mail.activity", readonly=True, ondelete="set null")
    state = fields.Selection([(s, s.title()) for s in ("draft", "submitted", "certified", "rejected", "cancelled")],
                             required=True, readonly=True, tracking=True, index=True)
    line_ids = fields.One2many("gt.swol.certificate.line", "certificate_id")
    can_review = fields.Boolean(compute="_permissions")
    can_edit = fields.Boolean(compute="_permissions")
    line_count = fields.Integer(compute="_totals")
    evidence_count = fields.Integer(compute="_totals")
    certificate_amount_untaxed = fields.Monetary(compute="_totals")
    notes = fields.Text()
    correction_reason = fields.Text()
    rejection_reason = fields.Text()
    corrected_certificate_id = fields.Many2one("gt.swol.certificate", check_company=True, ondelete="restrict", index=True)
    correction_ids = fields.One2many("gt.swol.certificate", "corrected_certificate_id", context={"active_test": False})
    _number = models.Constraint("UNIQUE(company_id,name)", "Duplicate certificate number.")
    _external = models.Constraint("UNIQUE(company_id,contract_id,normalized_external_reference)",
                                  "This measurement document is already registered.")

    @api.model
    def default_get(self, names):
        values = super().default_get(names)
        defaults = {"state": "draft", "name": _("New"), "prepared_by_id": self.env.uid}
        values.update({key: value for key, value in defaults.items() if key in names})
        return values

    @api.depends_context("uid")
    @api.depends("state", "prepared_by_id", "submitted_by_id", "corrected_certificate_id")
    def _permissions(self):
        user = self.env.user
        manager = user.has_group(MODULE + "group_manager")
        engineer = user.has_group(MODULE + "group_engineer")
        for c in self:
            c.can_review = manager and c.state == "submitted" and c.submitted_by_id != user
            c.can_edit = (c.state == "draft" and c.prepared_by_id == user
                          and (manager if c.corrected_certificate_id else engineer))

    @api.depends("line_ids.certified_delta_amount", "line_ids.evidence_ids")
    def _totals(self):
        for c in self:
            c.line_count = len(c.line_ids)
            c.evidence_count = len(c.line_ids.evidence_ids)
            c.certificate_amount_untaxed = sum(c.line_ids.mapped("certified_delta_amount"))

    def _role(self, role):
        if not self.env.user.has_group(MODULE + "group_" + role):
            raise AccessError(_("This action requires the %s role.", role))

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        batch = []
        for v in vals_list:
            allow(v, self._inputs)
            source = self.browse(v.get("corrected_certificate_id"))
            self._role("manager" if source else "engineer")
            order = self.env["gt.swol.work.order"].browse(v.get("work_order_id"))
            order.check_access("read")
            contract = order.contract_id
            contract._lock_scope()
            if not contract or (not source and contract.state not in ("draft", "active")) or not contract.prepared or order.state != "draft" or contract.id != v.get("contract_id"):
                raise ValidationError(_("Select a work order from this prepared subcontract."))
            if source:
                source.check_access("read")
                if source.state != "certified" or source.work_order_id != order:
                    raise ValidationError(_("Select a certified source from the same work order."))
            key = normalize(v.get("external_reference"))
            if self.with_context(active_test=False).search_count([
                    ("contract_id", "=", contract.id), ("normalized_external_reference", "=", key)]):
                raise ValidationError(_("This external reference is already registered."))
            code = "gt.swol.correction" if source else self._name
            seq = self.env["ir.sequence"].with_context({}).with_company(contract.company_id).search([
                ("company_id", "=", contract.company_id.id), ("code", "=", code)])
            if len(seq) != 1:
                raise ValidationError(_("Check the company certificate sequence."))
            batch.append(dict(v, name=seq.next_by_id(), normalized_external_reference=key,
                              prepared_by_id=self.env.uid, active=True, state="draft",
                              certificate_type="correction" if source else "regular",
                              corrected_certificate_id=source.id))
        return super().create(batch)

    def _guard(self, states, reviewer=False):
        self.ensure_one()
        self.check_access("write")
        self._role("manager" if reviewer or self.corrected_certificate_id else "engineer")
        self.contract_id._lock_scope()
        serialize(self)
        if self.company_id not in self.env.companies:
            raise AccessError(_("Switch to the certificate company."))
        if self.state not in states:
            raise ValidationError(_("This action is unavailable in the current state."))
        if reviewer:
            if self.state == "submitted" and self.submitted_by_id == self.env.user:
                raise AccessError(_("You cannot review your own submission."))
        elif self.prepared_by_id != self.env.user:
            raise AccessError(_("Only the preparer can edit or submit this document."))

    def write(self, vals):
        for c in self:
            if set(vals) == {"active"}:
                c._guard(["certified", "cancelled"], True)
            elif c.state == "submitted":
                c._guard(["submitted"], True)
                allow(vals, {"line_ids", "rejection_reason"})
            else:
                c._guard(["draft"])
                allow(vals, self._draft)
        return super().write(vals)

    def _change(self, state, message, **vals):
        if self.review_activity_id:
            self.review_activity_id.action_done()
            vals["review_activity_id"] = False
        super().write(dict(vals, state=state))
        self.message_post(body=message, subtype_xmlid="mail.mt_note")
        for records in (self.contract_id, self.work_order_id, self.line_ids.work_package_id):
            records.invalidate_recordset()
        return True

    def _validate_measurement(self, final):
        contract = self.contract_id
        if (not self.corrected_certificate_id and contract.state not in ("draft", "active")) or not contract.prepared or not self.line_ids or self.work_order_id.state != "draft":
            raise ValidationError(_("A prepared work order and measurement lines are required."))
        packages = self.line_ids.work_package_id
        packages._lock_packages()
        contract._review()
        if (self.measurement_date > fields.Date.today() or bool(self.period_start) != bool(self.period_end)
                or self.period_start and not self.period_start <= self.measurement_date <= self.period_end):
            raise ValidationError(_("Use a non-future measurement date inside a complete period."))
        if self.corrected_certificate_id and not (self.correction_reason or "").strip():
            raise ValidationError(_("Explain the correction."))
        if normalize(self.external_reference) != self.normalized_external_reference:
            raise ValidationError(_("Invalid document identity."))
        events = self.env["gt.swol.certificate.line"].with_context(active_test=False).search([
            ("work_package_id", "in", packages.ids), ("state", "=", "certified"),
            ("certification_sequence", "in", packages.mapped("certification_version"))])
        latest = {l.work_package_id.id: l for l in events
                  if l.certification_sequence == l.work_package_id.certification_version}
        changes = [(line, line._snapshot_event(final, latest.get(line.work_package_id.id))) for line in self.line_ids]
        for line, values in changes:
            line._record_event(values)

    def action_submit(self):
        self._guard(["draft"])
        reviewer = self.reviewer_id
        if (not reviewer or not reviewer.active or self.company_id not in reviewer.company_ids
                or not reviewer.with_user(reviewer).has_group(MODULE + "group_manager")
                or not self.with_user(reviewer).with_context(allowed_company_ids=[self.company_id.id]).has_access("write")):
            raise ValidationError(_("Choose a certifier with access to this company and document."))
        if reviewer == self.env.user:
            raise AccessError(_("Choose an independent certifier."))
        with self.env.cr.savepoint():
            self._validate_measurement(False)
            summary = ", ".join(
                "%s [%s] %s → %s" % (line.work_package_id.package_code, line.measurement_reference,
                                     line.baseline_qty, line.cumulative_measured_qty)
                for line in self.line_ids)
            activity = self.activity_schedule("mail.mail_activity_data_todo", user_id=reviewer.id,
                                              summary=_("Review %s", self.name))
            return self._change("submitted", _("Submitted for review: %(name)s. %(details)s", name=self.name, details=summary),
                                submitted_by_id=self.env.uid, submission_date=fields.Datetime.now(),
                                review_activity_id=activity.id, rejection_reason=False)

    def action_certify(self):
        self._guard(["submitted"], True)
        with self.env.cr.savepoint():
            self._validate_measurement(True)
            return self._change("certified", _("Certified: %s", self.name),
                                approved_by_id=self.env.uid, approval_date=fields.Datetime.now())

    def action_reject(self):
        self._guard(["submitted"], True)
        if not (self.rejection_reason or "").strip():
            raise ValidationError(_("Enter a rejection reason."))
        return self._change("rejected", _("Rejected: %s", self.rejection_reason),
                            rejected_by_id=self.env.uid, rejection_date=fields.Datetime.now())

    def action_reset_rejected_to_draft(self):
        self._guard(["rejected"])
        return self._change("draft", _("Returned for revision."))

    def action_withdraw(self):
        self._guard(["submitted"])
        return self._change("draft", _("Measurement withdrawn for revision."))

    def action_cancel(self):
        self._guard(["draft", "rejected"])
        return self._change("cancelled", _("Measurement cancelled."))

    def action_create_correction(self):
        self._guard(["certified"], True)
        return dict(type="ir.actions.act_window", res_model=self._name, view_mode="form",
                    context=dict(default_contract_id=self.contract_id.id, default_work_order_id=self.work_order_id.id,
                                 default_corrected_certificate_id=self.id))

