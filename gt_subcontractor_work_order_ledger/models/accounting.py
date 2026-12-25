from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .certificate import normalize
from .enrollment import enrolled, financial_access, financial_error
from .progress import serialize

# Never accept a serializable context flag as authority. Return records in the original environment.
_INTERNAL = object()


def internal(records):
    return records.env.context.get("_swol_operation") is _INTERNAL


def controlled(records):
    return records.with_context({"allowed_company_ids": records.env.company.ids, "_swol_operation": _INTERNAL})


def reject_links(records, vals):
    if any(k.startswith("swol_") for k in vals) or any(
            k.startswith("default_swol_") for k in records.env.context):
        raise AccessError("Only approved billing operations may set ledger links.")


def blocked():
    raise financial_error("Unauthorized billing attempt", "Use the approved claim workflow for dedicated subcontract billing.")


class Move(models.Model):
    _inherit = "account.move"

    swol_attempt_id = fields.Many2one("gt.swol.billing.attempt", readonly=True, copy=False, index=True, ondelete="restrict")
    swol_claim_id = fields.Many2one(related="swol_attempt_id.claim_id")
    swol_contract_id = fields.Many2one(related="swol_attempt_id.contract_id")
    swol_reason = fields.Text(readonly=True, copy=False)
    swol_evidence_id = fields.Many2one("gt.swol.billing.evidence", readonly=True, copy=False, ondelete="restrict")
    swol_reference = fields.Char(readonly=True, copy=False)
    swol_tax_snapshot = fields.Json(readonly=True, copy=False)
    swol_cancel_reason = fields.Text(readonly=True, copy=False)
    swol_cancel_file_id = fields.Many2one("gt.swol.billing.evidence", readonly=True, copy=False, ondelete="restrict")
    swol_cancel_user_id = fields.Many2one("res.users", readonly=True, copy=False)
    swol_cancel_date = fields.Datetime(readonly=True, copy=False)
    swol_post_user_id = fields.Many2one("res.users", readonly=True, copy=False)
    swol_post_date = fields.Datetime(readonly=True, copy=False)
    _unique_supplier = models.Constraint("UNIQUE(company_id, commercial_partner_id, move_type, swol_reference)",
                                         "Supplier document reference already used.")

    def _screen_unmanaged(self, synchronize=False):
        if self.sudo().reversed_entry_id.swol_attempt_id:
            blocked()
        for move in self.filtered(lambda m: (m.invoice_origin or m.ref) and m.move_type in (
                "in_invoice", "in_refund", "in_receipt")):
            # Buyers need no ledger permissions. Only disclose the generic refusal.
            scope = [("company_id", "=", move.company_id.id),
                     ("vendor_id.commercial_partner_id", "=", move.commercial_partner_id.id)]
            contracts = self.env["gt.swol.contract"].sudo().with_context(active_test=False)
            origins = [part.strip() for part in (move.invoice_origin or "").split(",") if part.strip()]
            if origins:
                contracts = contracts.search(scope + [
                    "|", ("purchase_order_id.name", "in", origins), ("name", "in", origins)])
            reference = " ".join((move.ref or "").split()).casefold()
            claims = self.env["gt.swol.claim"].sudo().with_context(active_test=False).search(scope + [
                "|", ("name", "in", origins), ("normalized_claim_reference", "=", reference)])
            contracts |= claims.contract_id
            if contracts:
                serialize(contracts.work_order_ids.package_ids.product_id)
                if contracts.enrollment_ids:
                    blocked()
        self.line_ids._screen_lines(synchronize=synchronize)

    @api.model_create_multi
    def create(self, vals_list):
        if internal(self):
            return super().create(vals_list)
        for vals in vals_list:
            reject_links(self, vals)
        moves = super().create(vals_list)
        if moves.swol_attempt_id:
            blocked()
        moves._screen_unmanaged()
        return moves

    def write(self, vals):
        if not internal(self):
            reject_links(self, vals)
            if self.swol_attempt_id and vals.keys() - {
                    "message_follower_ids", "message_partner_ids", "message_main_attachment_id",
                    "activity_ids", "review_state", "is_move_sent", "checked", "matched_payment_ids",
                    "is_manually_modified", "sending_data", "needed_terms_dirty"}:
                blocked()
        result = super().write(vals)
        if not internal(self) and {"move_type", "company_id", "partner_id", "ref", "reversed_entry_id",
                                   "invoice_origin", "invoice_line_ids", "line_ids"} & vals.keys():
            self._screen_unmanaged(synchronize="move_type" in vals)
        return result

    def copy(self, default=None):
        if self.swol_attempt_id:
            blocked()
        return super().copy(default)

    @api.ondelete(at_uninstall=False)
    def _keep_swol(self):
        if self.swol_attempt_id:
            blocked()

    def button_cancel(self):
        if self.swol_attempt_id and not internal(self):
            blocked()
        return super().button_cancel()

    def button_draft(self):
        if self.swol_attempt_id:
            blocked()
        return super().button_draft()

    def _reverse_moves(self, default_values_list=None, cancel=False):
        if self.swol_attempt_id:
            blocked()
        return super()._reverse_moves(default_values_list, cancel)

    def _tax_config(self):
        taxes = self.invoice_line_ids.tax_ids
        taxes |= taxes.flatten_taxes_hierarchy()
        return {str(t.id): [t.amount, t.amount_type, t.price_include, t.include_base_amount,
                            t.sequence, t.active, [[r.id, r.factor_percent, r.account_id.id, r.tag_ids.ids,
                                                  r.document_type, r.repartition_type] for r in t.repartition_line_ids]]
                for t in taxes}

    def _validate_swol(self, recheck=False):
        self.ensure_one()
        a = self.swol_attempt_id
        claim = a.claim_id
        refund = self.move_type == "in_refund"
        claim._billing_check(refund, recheck)
        original = a.bill_id
        if self.currency_id != claim.currency_id:
            raise financial_error("Currency mismatch", _("Restore the purchase currency."))
        if self.swol_reference != normalize(self.ref):
            raise financial_error("Supplier reference", _("Supplier invoice reference changed."))
        if (self.state != "draft" or self.posted_before or self.auto_post != "no" or
                self.company_id != claim.company_id or self.partner_id != claim.vendor_id or
                self.journal_id.type != "purchase" or
                self.journal_id.company_id != claim.company_id or not self.invoice_date or self.invoice_cash_rounding_id or
                (self.swol_tax_snapshot or {}) != self._tax_config() or
                self.fiscal_position_id.id != claim.purchase_order_id._prepare_invoice()["fiscal_position_id"] or
                self.document_tax_mode != claim.purchase_order_id.document_tax_mode or
                self.move_type not in ("in_invoice", "in_refund") or not self.invoice_line_ids or
                a != claim.attempt_ids[:1] or not a._prior_clear()):
            raise financial_error("Invalid billing generation", _("Check billing generation, references, taxes, supplier and currency."))
        self._check_company()
        if refund:
            if (original != self.reversed_entry_id or original.state != "posted" or
                    original.swol_attempt_id != a or not self.swol_reason or
                    any((original.swol_tax_snapshot or {}).get(k) != v for k, v in self._tax_config().items())):
                raise financial_error("Invalid credit source", _("Invalid original bill or changed credit taxes."))
        elif self != original or self.reversed_entry_id or len(self.invoice_line_ids) != len(claim.line_ids):
            blocked()
        if refund or a.generation > 1 or self.swol_evidence_id:
            self.swol_evidence_id._verify()
            if self.swol_evidence_id.contract_id != claim.contract_id or not self.swol_reason:
                blocked()
        else:
            claim.evidence_ids._verify()
            if self.swol_reference != claim.normalized_claim_reference:
                raise ValidationError(_("Provide the separate supplier invoice."))
        for line in self.invoice_line_ids:
            cl = line.swol_claim_line_id
            po = cl.purchase_line_id
            src = line.swol_source_line_id
            if not cl or cl.claim_id != claim:
                raise financial_error("Missing claim authorization", _("Missing approved claim line."))
            if not po or line.purchase_line_id != po or line.product_id != cl.product_id:
                raise financial_error("Missing purchase traceability", _("Check purchase source for %s.", line.name))
            if line.price_unit != cl.agreed_rate or line.discount:
                raise financial_error("Rate mismatch", _("Restore the agreed rate for %s.", line.name))
            if line.product_uom_id != cl.uom_id or line.quantity <= 0 or not refund and line.quantity != cl.approved_qty:
                raise financial_error("Quantity mismatch", _("Check the approved quantity on %s.", line.name))
            if (line.display_type != "product" or
                    line.tax_ids != po.tax_ids or
                    line.currency_id != self.currency_id or
                    line.account_id != cl.product_id.product_tmpl_id.get_product_accounts(
                        fiscal_pos=self.fiscal_position_id)["expense"] or
                    (po.analytic_distribution and line.analytic_distribution != po.analytic_distribution) or
                    self.currency_id.compare_amounts(line.price_subtotal, line.quantity * cl.agreed_rate)):
                raise ValidationError(_("Check the commercial values and purchase source for %s.", line.name))
            if not refund and cl.uom_id.compare(po.qty_invoiced, po.product_qty) > 0:
                raise ValidationError(_("Purchase quantity exceeded on %s.", po.name))
            if refund:
                if (not src or src.move_id != original or src.swol_claim_line_id != cl or
                        src.account_id != line.account_id or src.analytic_distribution != line.analytic_distribution):
                    blocked()
            elif src or self.currency_id.compare_amounts(line.price_subtotal, cl.approved_amount):
                raise financial_error("Monetary rounding conflict", _("Quantity or amount differs from the approved claim."))
        if self.currency_id.compare_amounts(self.amount_untaxed, sum(self.invoice_line_ids.mapped("price_subtotal"))):
            blocked()
        if refund:
            a._credit_balance(self)
        elif self.currency_id.compare_amounts(self.amount_untaxed, claim.approved_amount):
            blocked()

    def _post(self, soft=True):
        managed = self.filtered("swol_attempt_id")
        (self - managed)._screen_unmanaged()
        if not managed:
            return super()._post(soft=soft)
        self.check_access("write")
        if self != managed:
            raise ValidationError(_("Post subcontract bills separately."))
        managed.swol_contract_id._lock_scope()
        clean = controlled(managed)
        with self.env.cr.savepoint():
            for m in clean.sorted("id"):
                financial_access(m.swol_claim_id)
                m.swol_claim_id._lock_billing()
                m._validate_swol()
                if m.date > fields.Date.context_today(m) and soft:
                    raise ValidationError(_("Scheduled posting is unavailable for managed bills."))
            clean.write(dict(swol_post_user_id=self.env.uid, swol_post_date=fields.Datetime.now()))
            posted = super(Move, clean)._post(soft=soft)
            if any(m.state != "posted" for m in clean):
                blocked()
            clean.swol_claim_id._refresh_billing()
        return posted.with_env(self.env)


class MoveLine(models.Model):
    _inherit = "account.move.line"

    swol_claim_line_id = fields.Many2one("gt.swol.claim.line", readonly=True, copy=False, index=True, ondelete="restrict")
    swol_package_id = fields.Many2one(related="swol_claim_line_id.work_package_id", store=True, index=True)
    swol_source_line_id = fields.Many2one("account.move.line", readonly=True, copy=False, ondelete="restrict", index=True)
    _unique_claim_line = models.Constraint("UNIQUE(move_id, swol_claim_line_id)", "Duplicate claim line.")

    def _screen_lines(self, synchronize=True):
        if not self:
            return
        if self.swol_claim_line_id or self.move_id.swol_attempt_id:
            blocked()
        lines = self.sudo()
        products = lines.filtered(lambda l: l.move_id.move_type in (
            "in_invoice", "in_refund", "in_receipt", "entry")).product_id
        if enrolled(products | lines.purchase_line_id.product_id, synchronize):
            blocked()

    @api.model_create_multi
    def create(self, vals_list):
        if internal(self):
            return super().create(vals_list)
        for vals in vals_list:
            reject_links(self, vals)
        lines = super().create(vals_list)
        lines._screen_lines()
        return lines

    def write(self, vals):
        if internal(self):
            return super().write(vals)
        reject_links(self, vals)
        if self.move_id.swol_attempt_id and vals.keys() - {
                "matching_number", "full_reconcile_id", "epd_dirty", "discount_allocation_dirty"}:
            blocked()
        result = super().write(vals)
        if {"move_id", "purchase_line_id", "product_id", "display_type", "company_id"} & vals.keys():
            self._screen_lines()
        return result

    @api.ondelete(at_uninstall=False)
    def _retain_swol(self):
        if not internal(self) and self.move_id.swol_attempt_id:
            blocked()
