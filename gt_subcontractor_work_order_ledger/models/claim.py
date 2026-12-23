import json

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .certificate import allow, normalize
from .foundation import MODULE
from .progress import serialize


class Claim(models.Model):
    _name = "gt.swol.claim"
    _inherit = ["gt.swol.protected", "mail.thread", "mail.activity.mixin"]
    _description = "Running account claim"
    _order = "id desc"
    _draft = {"claim_date", "period_start", "period_end", "notes", "line_ids", "evidence_ids", "reviewer_id"}
    _inputs = _draft | {"contract_id", "claim_reference"}

    name = fields.Char(required=True, readonly=True, index=True)
    active = fields.Boolean(default=True)
    contract_id = fields.Many2one("gt.swol.contract", required=True, index=True, check_company=True, ondelete="restrict")
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    vendor_id = fields.Many2one(related="contract_id.vendor_id", store=True, index=True)
    project_id = fields.Many2one(related="contract_id.project_id")
    currency_id = fields.Many2one(related="contract_id.currency_id", store=True)
    purchase_order_id = fields.Many2one(related="contract_id.purchase_order_id")
    claim_reference = fields.Char(required=True)
    normalized_claim_reference = fields.Char(required=True, readonly=True, index=True)
    claim_date = fields.Date(required=True, default=fields.Date.context_today)
    period_start = fields.Date()
    period_end = fields.Date()
    state = fields.Selection([("draft", "Draft"), ("submitted", "Submitted"), ("approved", "Approved / Reserved"),
                              ("rejected", "Rejected"), ("cancelled", "Cancelled")],
                             required=True, readonly=True, tracking=True, index=True)
    prepared_by_id = fields.Many2one("res.users", readonly=True, required=True, ondelete="restrict")
    reviewer_id = fields.Many2one("res.users", check_company=True)
    review_activity_id = fields.Many2one("mail.activity", readonly=True)
    submission_history = fields.Text(readonly=True)
    submitted_by_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    submitted_at = fields.Datetime(readonly=True)
    approved_by_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    approved_at = fields.Datetime(readonly=True)
    rejected_by_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    rejected_at = fields.Datetime(readonly=True)
    cancelled_by_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    cancelled_at = fields.Datetime(readonly=True)
    reviewed_by_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    cancellation_reason = fields.Text()
    rejection_reason = fields.Text()
    notes = fields.Text()
    line_ids = fields.One2many("gt.swol.claim.line", "claim_id")
    preview_line_ids = fields.One2many("gt.swol.claim.line", "claim_id", readonly=True)
    allocation_ids = fields.One2many("gt.swol.allocation", "claim_id")
    exception_ids = fields.One2many("gt.swol.exception", "claim_id")
    evidence_ids = fields.One2many("gt.swol.claim.evidence", "claim_id")
    requested_amount = fields.Monetary(compute="_totals")
    approved_amount = fields.Monetary(compute="_totals")
    reserved_amount = fields.Monetary(compute="_totals")
    released_amount = fields.Monetary(compute="_totals")
    line_count = fields.Integer(compute="_totals")
    allocation_count = fields.Integer(compute="_totals")
    exception_count = fields.Integer(compute="_totals")
    evidence_count = fields.Integer(compute="_totals")
    _number = models.Constraint("UNIQUE(company_id,name)", "Duplicate claim number.")
    _supplier = models.Constraint("UNIQUE(company_id,contract_id,normalized_claim_reference)", "Duplicate supplier reference.")

    @api.depends_context("uid")
    @api.depends("line_ids.requested_amount", "line_ids.approved_amount", "allocation_ids.reservation_state",
                 "allocation_ids.released_amount", "exception_ids.state", "evidence_ids")
    def _totals(self):
        for c in self:
            c.line_count = len(c.line_ids)
            c.allocation_count = len(c.allocation_ids)
            c.exception_count = len(c.exception_ids.filtered(lambda e: e.state == "open"))
            c.evidence_count = len(c.evidence_ids) if self.env["gt.swol.claim.evidence"].has_access("read") else 0
            c.requested_amount = sum(c.line_ids.mapped("requested_amount"))
            c.approved_amount = sum(c.line_ids.mapped("approved_amount"))
            c.released_amount = sum(c.allocation_ids.mapped("released_amount"))
            c.reserved_amount = sum(a.allocated_amount for a in c.allocation_ids if a.reservation_state == "reserved")

    @api.model
    def default_get(self, names):
        values = super().default_get(names)
        defaults = dict(name=_("New"), state="draft", prepared_by_id=self.env.uid, active=True)
        return values | {k: v for k, v in defaults.items() if k in names}

    def _role(self, role):
        if not self.env.user.has_group(MODULE + "group_" + role):
            raise AccessError(_("Requires the subcontract %s role.", role))

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        self._role("accountant")
        if any(not v.get("contract_id") for v in vals_list):
            raise ValidationError(_("Select a prepared subcontract."))
        contracts = self.env["gt.swol.contract"].browse([v["contract_id"] for v in vals_list])
        contracts._lock_scope()
        batch, seen = [], set()
        for v, c in zip(vals_list, contracts):
            allow(v, self._inputs)
            if not c or c.state not in ("draft", "active") or not c.prepared or c.company_id not in self.env.companies:
                raise ValidationError(_("Select a prepared subcontract in an enabled company."))
            key = normalize(v.get("claim_reference"))
            if (c.id, key) in seen or self.with_context(active_test=False).search_count([
                    ("contract_id", "=", c.id), ("normalized_claim_reference", "=", key)]):
                raise ValidationError(_("This supplier claim reference is already registered."))
            seen.add((c.id, key))
            seq = self.env["ir.sequence"].with_context({}).with_company(c.company_id).search([
                ("company_id", "=", c.company_id.id), ("code", "=", self._name)])
            if len(seq) != 1:
                raise ValidationError(_("Check the company claim sequence."))
            batch.append(dict(v, name=seq.next_by_id(), normalized_claim_reference=key, state="draft",
                              active=True, prepared_by_id=self.env.uid))
        return super().create(batch)

    def _guard(self, states, role):
        self.ensure_one()
        self.check_access("write")
        self._role(role)
        self.contract_id._lock_scope()
        serialize(self)
        if self.company_id not in self.env.companies:
            raise AccessError(_("Enable the claim company."))
        if self.state not in states.split():
            raise ValidationError(_("Claim state changed. Refresh the record."))
        if role == "accountant" and self.prepared_by_id != self.env.user:
            raise AccessError(_("Only the preparer may edit or submit."))
        if role == "reviewer" and self.submitted_by_id == self.env.user:
            raise AccessError(_("Independent review is required."))
        self.line_ids.work_package_id._lock_packages()

    def write(self, vals):
        for c in self:
            if set(vals) == {"active"}:
                c._guard("approved cancelled", "admin")
            elif c.state == "approved":
                allow(vals, {"cancellation_reason"})
                c._guard("approved", "admin")
            elif c.state == "submitted":
                allow(vals, {"rejection_reason", "line_ids"})
                c._guard("submitted", "reviewer")
            elif c.state == "rejected":
                allow(vals, {"cancellation_reason"})
                c._guard("rejected", "accountant")
            else:
                allow(vals, self._draft | {"cancellation_reason"})
                c._guard("draft", "accountant")
        return super().write(vals)

    def _invalidate_totals(self):
        for records in (self.contract_id, self.line_ids.work_order_id, self.line_ids.work_package_id):
            records.invalidate_recordset()

    def _close_issues(self, issues, note, state="resolved"):
        if issues:
            issues._update_entry(dict(state=state, resolution_note=note, resolved_by_id=self.env.uid,
                                      resolved_at=fields.Datetime.now()))

    def _validate_claim(self, capture=False):
        self.ensure_one()
        c = self.contract_id
        if c.state not in ("draft", "active") or not c.prepared or not self.line_ids or normalize(self.claim_reference) != self.normalized_claim_reference:
            raise ValidationError(_("Check the prepared agreement, reference and claim lines."))
        if bool(self.period_start) != bool(self.period_end) or self.period_start and self.period_start > self.period_end:
            raise ValidationError(_("Enter a complete, ordered billing period."))
        c._review()
        self.evidence_ids._verify()
        matches = self.with_context(active_test=False).search([
            ("company_id", "=", self.company_id.id), ("normalized_claim_reference", "=", self.normalized_claim_reference),
            ("vendor_id.commercial_partner_id", "=", self.vendor_id.commercial_partner_id.id), ("id", "!=", self.id)])
        if c in matches.contract_id:
            raise ValidationError(_("Duplicate supplier claim."))
        sources = self.env["gt.swol.certificate.line"].with_context(active_test=False).search([
            ("work_package_id", "in", self.line_ids.work_package_id.ids), ("state", "=", "certified"),
            ("certified_delta_qty", ">", 0)], order="certification_sequence, id").grouped("work_package_id")
        opened = {(e.claim_line_id.id, e.exception_type): e for e in self.exception_ids if e.state == "open"}
        problems, entries, plans = [], [], {}
        for line in self.line_ids:
            p = line.work_package_id
            snap, preview, issues = line._plan(sources.get(p, []))
            plans[line.id] = snap
            for issue in issues:
                problems.append("%s: %s" % (p.package_code, issue))
            warning = "Repeated vendor reference on another agreement"
            if matches and line == self.line_ids[0]:
                issues[warning] = 0
            values = dict(validation_status=", ".join(issues) or _("Eligible"))
            if self.state == "draft":
                values.update(preview=preview, baseline=snap, certification_version=p.certification_version,
                              reservation_version=p.reservation_version)
            line._snapshot(**values)
            for kind, exposure in issues.items():
                old = opened.pop((line.id, kind), None)
                if old and (old.requested_qty, old.requested_rate, old.available_qty) == (
                        line.requested_qty, line.requested_rate, p.available_claim_qty):
                    continue
                if old:
                    self._close_issues(old, _("Changed inputs"), "superseded")
                desc = ("%s: %s" % (p.package_code, kind)) + (
                    _(" - review %s", ", ".join(matches.mapped("name"))) if kind == warning else
                    _(" - withdraw or reject, revise and resubmit."))
                entries.append(dict(claim_line_id=line.id, exception_type=kind, state="open", description=desc,
                                    severity="warning" if kind == warning else "blocking", exposure_amount=exposure,
                                    requested_qty=line.requested_qty, requested_rate=line.requested_rate,
                                    available_qty=p.available_claim_qty,
                                    excess_qty=max(0, p.uom_id.round(line.requested_qty - p.available_claim_qty)),
                                    detected_at=fields.Datetime.now(), detected_by_id=self.env.uid))
                self.message_post(body=desc)
        if entries:
            self.env["gt.swol.exception"]._append(entries)
        for old in opened.values():
            if capture or not old.exception_type.startswith("Stale"):
                self._close_issues(old, _("Revalidated against current capacity and rates."))
        self._invalidate_totals()
        return problems, plans

    def action_validate(self):
        self._guard("draft submitted", "reviewer" if self.state == "submitted" else "accountant")
        self._validate_claim()
        return True

    def _change(self, state, message, **values):
        if self.review_activity_id:
            self.review_activity_id.action_done()
            values["review_activity_id"] = False
        super().write(dict(values, state=state))
        self.message_post(body=message)
        self._invalidate_totals()
        return True

    def action_submit(self):
        self._guard("draft", "accountant")
        reviewer = self.reviewer_id
        if (not reviewer or reviewer == self.env.user or not reviewer.active or self.company_id not in reviewer.company_ids
                or not reviewer.with_user(reviewer).has_group(MODULE + "group_reviewer")
                or not self.with_user(reviewer).with_context(allowed_company_ids=self.company_id.ids).has_access("write")):
            raise ValidationError(_("Assign an independent claim reviewer with company access."))
        with self.env.cr.savepoint():
            problems, plans = self._validate_claim(True)
            now = fields.Datetime.now()
            revision = dict(date=str(now), submitter=self.env.uid, lines=plans, evidence=self.evidence_ids.mapped("digest"))
            activity = self.activity_schedule("mail.mail_activity_data_todo", user_id=reviewer.id,
                                              summary=_("Review %s", self.name))
            return self._change("submitted", _("Submitted for review. ") + ", ".join(problems),
                                submitted_by_id=self.env.uid, submitted_at=now, review_activity_id=activity.id,
                                submission_history=(self.submission_history or "") + json.dumps(revision) + "\n",
                                rejection_reason=False, cancellation_reason=False)

    def action_approve(self):
        self._guard("submitted", "reviewer")
        with self.env.cr.savepoint():
            problems, plans = self._validate_claim()
            if problems or self.allocation_ids:
                raise ValidationError(_("Approval blocked. Validate and resubmit. %s", ", ".join(problems)))
            now, batch = fields.Datetime.now(), []
            for line in self.line_ids:
                line._snapshot(approved_qty=line.requested_qty, approved_amount=line.contractual_amount)
                for source, qty, amount in plans[line.id]["plan"]:
                    batch.append(dict(claim_line_id=line.id, certificate_line_id=source, allocated_qty=qty,
                                      allocated_amount=amount, reserved_at=now, reserved_by_id=self.env.uid,
                                      reservation_state="reserved"))
            self.env["gt.swol.allocation"]._append(batch)
            self._close_issues(self.exception_ids.filtered(lambda e: e.state == "open"), _("Reviewed on approval."))
            self._change("approved", _("Approved and reserved."), reviewed_by_id=self.env.uid,
                         approved_by_id=self.env.uid, approved_at=now)
            self._verify_reservations()
        return True

    def _verify_reservations(self):
        self.ensure_one()
        self.check_access("read")
        if self.state != "approved" or not self.line_ids:
            raise ValidationError(_("Approved claim required."))
        for l in self.line_ids:
            p, rows = l.work_package_id, l.allocation_ids
            if (not rows or any(a.reservation_state != "reserved" or a.certificate_line_id.work_package_id != p
                                or a.certificate_line_id.state != "certified" or a.certificate_line_id.available_source_qty < 0
                                for a in rows)
                    or p.available_claim_qty < 0 or p.available_certified_amount < 0
                    or p.uom_id.compare(sum(rows.mapped("allocated_qty")), l.approved_qty)
                    or p.currency_id.compare_amounts(sum(rows.mapped("allocated_amount")), l.approved_amount)
                    or p.currency_id.compare_amounts(l.approved_qty * p.agreed_rate, l.approved_amount)):
                raise ValidationError(_("Reconcile reservations for %s.", p.package_code))

    def _check_downstream(self):
        """Phase 4 must reject irreversible dependencies here under the same locks."""
        self._verify_reservations()

    def action_release_reservation(self):
        self._guard("approved", "admin")
        if not (self.cancellation_reason or "").strip():
            raise ValidationError(_("Explain the full reservation release."))
        with self.env.cr.savepoint():
            self._check_downstream()
            now = fields.Datetime.now()
            for a in self.allocation_ids:
                a._update_entry(dict(reservation_state="released", released_qty=a.allocated_qty,
                                     released_amount=a.allocated_amount, released_by_id=self.env.uid,
                                     released_at=now, release_reason=self.cancellation_reason))
            return self._change("cancelled", _("Reservations released. %s", self.cancellation_reason),
                                cancelled_by_id=self.env.uid, cancelled_at=now)

    def action_reject(self):
        self._guard("submitted", "reviewer")
        if not (self.rejection_reason or "").strip():
            raise ValidationError(_("Provide a rejection reason."))
        return self._change("rejected", _("Rejected. %s", self.rejection_reason), reviewed_by_id=self.env.uid,
                            rejected_by_id=self.env.uid, rejected_at=fields.Datetime.now())

    def action_reset_rejected_to_draft(self):
        self._guard("rejected", "accountant")
        return self._change("draft", _("Returned for revision."))

    def action_withdraw(self):
        self._guard("submitted", "accountant")
        return self._change("draft", _("Withdrawn for revision."))

    def action_cancel(self):
        self._guard("draft rejected", "accountant")
        if not (self.cancellation_reason or "").strip():
            raise ValidationError(_("Provide a cancellation reason."))
        self._close_issues(self.exception_ids.filtered(lambda e: e.state == "open"), _("Cancelled"), "superseded")
        return self._change("cancelled", _("Cancelled. %s", self.cancellation_reason),
                            cancelled_by_id=self.env.uid, cancelled_at=fields.Datetime.now())



