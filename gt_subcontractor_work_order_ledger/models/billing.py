import math

from odoo import _, api, Command, fields, models
from odoo.exceptions import ValidationError

from .accounting import controlled
from .certificate import normalize
from .enrollment import financial_access, financial_error
from .progress import serialize


class BillingEvidence(models.Model):
    _name = "gt.swol.billing.evidence"
    _inherit = "gt.swol.upload"
    _description = "Supplier billing evidence"
    _inputs = {"contract_id", "document"}

    contract_id = fields.Many2one("gt.swol.contract", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)

    def _authorize(self, vals):
        contract = self.env["gt.swol.contract"].browse(vals.get("contract_id"))
        financial_access(contract, "admin" if contract.state == "draft" else "accountant")

    def _parent(self):
        return self.contract_id


class Attempt(models.Model):
    _name = "gt.swol.billing.attempt"
    _inherit = "gt.swol.journal"
    _description = "Claim billing generation"
    _order = "generation desc, id desc"
    _rec_name = "reference"

    claim_id = fields.Many2one("gt.swol.claim", required=True, ondelete="restrict", index=True)
    contract_id = fields.Many2one(related="claim_id.contract_id", store=True, index=True)
    company_id = fields.Many2one(related="claim_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="claim_id.currency_id")
    generation = fields.Integer(required=True)
    previous_id = fields.Many2one("gt.swol.billing.attempt", ondelete="restrict")
    reference = fields.Char(required=True)
    reason = fields.Text()
    bill_id = fields.Many2one("account.move", ondelete="restrict")
    move_ids = fields.One2many("account.move", "swol_attempt_id")
    status = fields.Char(compute="_summary")
    gross = fields.Monetary(compute="_summary")
    credited = fields.Monetary(compute="_summary")
    net = fields.Monetary(compute="_summary")
    _generation = models.Constraint("UNIQUE(claim_id, generation)", "Duplicate generation.")
    _bill = models.Constraint("UNIQUE(bill_id)", "Duplicate vendor bill.")

    def _credits(self):
        return (self.move_ids - self.bill_id).filtered(lambda m: m.state == "posted")

    def _credit_balance(self, pending=None):
        bill = self.bill_id
        credits = self._credits()
        if pending:
            credits |= pending
        complete = True
        for src in bill.invoice_line_ids:
            lines = credits.invoice_line_ids.filtered(lambda l: l.swol_source_line_id == src)
            qty = src.product_uom_id.compare(sum(lines.mapped("quantity")), src.quantity)
            value = self.currency_id.compare_amounts(sum(lines.mapped("price_subtotal")), src.price_subtotal)
            if qty > 0:
                raise financial_error("Credit quantity overstatement", _("Credit exceeds remaining quantity on %s.", src.name))
            if value > 0 or (qty == 0) != (value == 0):
                raise financial_error("Credit amount overstatement", _("Credit exceeds remaining quantity or value on %s.", src.name or src.product_id.display_name))
            complete &= qty == 0
        if complete and self.currency_id.compare_amounts(sum(credits.mapped("amount_tax")), bill.amount_tax):
            raise financial_error("Incomplete full reversal", _("Full reversal requires matching tax amounts."))
        return complete

    def _prior_clear(self):
        return all(a.status in ("credited", "cancel") and not a.move_ids.filtered(lambda m: m.state == "draft")
                   for a in self.claim_id.attempt_ids if a.generation < self.generation)

    @api.depends("bill_id.state", "move_ids.state", "move_ids.amount_untaxed")
    def _summary(self):
        for a in self:
            a.gross = a.bill_id.amount_untaxed if a.bill_id.state == "posted" else 0
            a.credited = sum(a._credits().mapped("amount_untaxed"))
            a.net = a.gross - a.credited
            a.status = ("credited" if a._credit_balance() else "partial") if a.credited else a.bill_id.state


class Claim(models.Model):
    _inherit = "gt.swol.claim"

    attempt_ids = fields.One2many("gt.swol.billing.attempt", "claim_id", readonly=True)
    billing_status = fields.Selection([("none", "Not billed"), ("draft", "Draft bill"), ("posted", "Posted"),
                                       ("partial", "Partially credited"), ("credited", "Fully credited"),
                                       ("cancel", "Draft cancelled")], compute="_billing", compute_sudo=True)
    gross_billed = fields.Monetary(compute="_billing", compute_sudo=True)
    posted_credits = fields.Monetary(compute="_billing", compute_sudo=True)
    net_billed = fields.Monetary(compute="_billing", compute_sudo=True)

    @api.depends("attempt_ids.status", "attempt_ids.net")
    def _billing(self):
        for c in self:
            c.billing_status = c.attempt_ids[:1].status or "none"
            c.gross_billed = sum(c.attempt_ids.mapped("gross"))
            c.posted_credits = sum(c.attempt_ids.mapped("credited"))
            c.net_billed = c.gross_billed - c.posted_credits

    def _lock_billing(self):
        financial_access(self)
        self.contract_id._lock_scope()
        serialize(self)
        self.contract_id.work_order_ids.package_ids._lock_packages()
        serialize(self.attempt_ids)
        serialize(self.attempt_ids.move_ids)

    def _refresh_billing(self):
        self.attempt_ids.invalidate_recordset()
        self.invalidate_recordset()
        for records in (self.contract_id, self.line_ids.work_order_id, self.line_ids.work_package_id):
            records.invalidate_recordset()

    def _billing_check(self, refund=False, recheck=False):
        if self.contract_id.state not in (("active", "hold", "closed") if refund else ("active",)):
            raise ValidationError(_("Ordinary billing requires an active subcontract."))
        self.contract_id._financial_scope()
        try:
            self._verify_reservations()
        except ValidationError as exc:
            raise financial_error("Missing claim authorization", str(exc)) from exc
        if not self.line_ids or any(l.work_package_id.contract_id != self.contract_id or l.approved_qty <= 0
                                     for l in self.line_ids):
            raise ValidationError(_("Missing approved commercial quantities."))
        if not recheck and any(e.severity == "blocking" and e.state == "open" for e in self.exception_ids):
            raise ValidationError(_("Revalidate blocking exceptions first."))

    def _check_downstream(self):
        super()._check_downstream()
        if any(m.state != "cancel" or m.posted_before or not m.swol_cancel_reason
               for m in self.sudo().attempt_ids.move_ids):
            raise financial_error("Protected reservation release conflict", _("Accounting history prevents reservation release."))

    def _open_move(self, move):
        move.ensure_one()
        move.check_access("read")
        return dict(type="ir.actions.act_window", res_model="account.move", view_mode="form", res_id=move.id)

    def _document(self, reason, evidence):
        if not (reason or "").strip():
            raise ValidationError(_("Provide a reason."))
        doc = self.env["gt.swol.billing.evidence"].browse(evidence).exists()
        doc._verify()
        doc.ensure_one()
        if doc.contract_id != self.contract_id:
            raise ValidationError(_("Evidence must belong to this agreement."))
        return doc

    def action_create_bill(self, reference="", reason="", evidence=False, replacement=False):
        return self._generate(reference, reason, evidence, "replace" if replacement else "bill")

    def action_replace_bill(self, reference, reason, evidence):
        return self._generate(reference, reason, evidence, "replace")

    def action_credit(self, reference, reason, evidence, source_id, quantity):
        return self._generate(reference, reason, evidence, "credit", source_id, quantity)

    def _generate(self, reference, reason, evidence, operation, source_id=False, quantity=0):
        self._lock_billing()
        self.env["account.move"].check_access("create")
        claim = self.with_context({"allowed_company_ids": self.company_id.ids})
        refund = operation == "credit"
        claim._billing_check(refund)
        prior = claim.attempt_ids[:1]
        if operation == "bill" and prior:
            if prior.status == "cancel":
                raise ValidationError(_("Use the replacement workflow."))
            return self._open_move(prior.bill_id)
        if operation == "replace" and (not prior or prior.status not in ("cancel", "credited")):
            raise financial_error("Duplicate replacement attempt", _("Only a cancelled draft or fully credited bill can be replaced."))
        doc = claim._document(reason, evidence) if operation != "bill" or evidence else False
        ref = reference or (claim.claim_reference if operation == "bill" else "")
        key = normalize(ref)
        if operation == "bill" and key != claim.normalized_claim_reference and not doc:
            raise ValidationError(_("Attach the supplier invoice for this separate reference."))
        if claim.env["account.move"].sudo().search_count([
                ("company_id", "=", claim.company_id.id),
                ("commercial_partner_id", "=", claim.vendor_id.commercial_partner_id.id),
                ("move_type", "=", "in_refund" if refund else "in_invoice"), ("swol_reference", "=", key)]):
            raise financial_error("Duplicate vendor bill", _("Duplicate supplier reference."))
        lines = claim.line_ids
        if refund:
            if not prior or prior.status not in ("posted", "partial") or any(m.state == "draft" for m in prior.move_ids):
                raise financial_error("Invalid credit source", _("A posted bill without a pending credit is required."))
            src = prior.bill_id.invoice_line_ids.filtered(lambda l: l.id == source_id)
            if (not src or not math.isfinite(quantity) or quantity <= 0 or src.product_uom_id.round(quantity) != quantity):
                raise financial_error("Invalid credit source", _("Choose an original line and positive credit quantity at unit precision."))
            lines = src.swol_claim_line_id
        vals = claim.purchase_order_id._prepare_invoice()
        for cl in lines:
            po = cl.purchase_line_id
            if not refund and cl.uom_id.compare(po.qty_to_invoice, cl.approved_qty) < 0:
                raise ValidationError(_("Insufficient invoiceable quantity on %s.", po.name))
            data = po._prepare_account_move_line()
            data.update(name=po.name or cl.product_id.display_name, quantity=quantity if refund else cl.approved_qty, swol_claim_line_id=cl.id,
                        swol_source_line_id=src.id if refund else False)
            if refund or po.analytic_distribution:
                data["analytic_distribution"] = src.analytic_distribution if refund else po.analytic_distribution
            vals["invoice_line_ids"].append(Command.create(data))
        with self.env.cr.savepoint():
            attempt = prior if refund else self.env["gt.swol.billing.attempt"]._append([dict(
                claim_id=self.id, generation=(prior.generation or 0) + 1, previous_id=prior.id,
                reference=ref, reason=reason)]).with_env(claim.env)
            vals.update(move_type="in_refund" if refund else "in_invoice", ref=ref, swol_reference=key,
                        reversed_entry_id=prior.bill_id.id if refund else False,
                        swol_attempt_id=attempt.id, invoice_date=fields.Date.context_today(claim),
                        swol_reason=reason or ("Supplier invoice" if doc else False), swol_evidence_id=doc and doc.id, auto_post="no")
            move = controlled(claim.env["account.move"]).create(vals)
            move.swol_tax_snapshot = move._tax_config()
            if not refund:
                attempt._update_entry(dict(bill_id=move.id))
            claim._refresh_billing()
            move._validate_swol()
            self.message_post(body=_("Supplier document %s created in generation %s.", ref, attempt.generation))
            return self._open_move(move.with_env(self.env))

    def action_cancel_bill(self, reason, evidence):
        self._lock_billing()
        doc = self._document(reason, evidence)
        draft = self.attempt_ids[:1].move_ids.filtered(lambda m: m.state == "draft")
        if len(draft) != 1 or draft.posted_before or draft.reversal_move_ids:
            raise ValidationError(_("Select an eligible never-posted draft."))
        draft.check_access("write")
        with self.env.cr.savepoint():
            controlled(draft).button_cancel()
            controlled(draft).write(dict(swol_cancel_reason=reason, swol_cancel_file_id=doc.id,
                                         swol_cancel_user_id=self.env.uid, swol_cancel_date=fields.Datetime.now()))
            self._refresh_billing()
            self.message_post(body=_("Cancelled draft %s: %s", draft.ref, reason))
        return True

    @api.depends("attempt_ids.move_ids.state")
    def _has_draft(self):
        for claim in self:
            claim.has_draft_bill = any(m.state == "draft" for m in claim.attempt_ids.move_ids)

    has_draft_bill = fields.Boolean(compute="_has_draft", compute_sudo=True)
    agreement_state = fields.Selection(related="contract_id.state", string="Agreement status")

    def action_recheck_billing(self):
        self._lock_billing()
        if self.state != "approved":
            raise ValidationError(_("Use claim validation before approval."))
        old = self.exception_ids.filtered(lambda e: e.state == "open" and e.exception_type.startswith("Billing"))
        try:
            drafts = self.attempt_ids.move_ids.filtered(lambda m: m.state == "draft")
            if len(drafts) > 1:
                raise financial_error("Duplicate vendor bill", _("Duplicate billing drafts."))
            self._billing_check(bool(drafts and drafts.move_type == "in_refund"), True)
            for move in drafts:
                move._validate_swol(True)
        except ValidationError as error:
            if not self.line_ids:
                raise
            self.env["gt.swol.exception"]._append([dict(claim_line_id=self.line_ids[0].id,
                exception_type="Billing / " + getattr(error, "billing_category", "Reconciliation discrepancy"), severity="blocking", state="open", description=str(error),
                detected_at=fields.Datetime.now(), detected_by_id=self.env.uid)])
        self._close_issues(old, _("Rechecked financial conditions."), "superseded")
        return True
