from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .enrollment import financial_access


class Ledger(models.AbstractModel):
    _inherit = "gt.swol.scope"

    gross_billed = fields.Monetary(compute="_financials")
    draft_billed = fields.Monetary(compute="_financials")
    posted_credits = fields.Monetary(compute="_financials")
    net_billed = fields.Monetary(compute="_financials")
    certified_gap = fields.Monetary(string="Certified less net billed", compute="_financials")
    protected_gap = fields.Monetary(string="Protected less net billed", compute="_financials")
    awaiting_billing = fields.Integer(compute="_awaiting_billing")

    @api.depends(lambda self: ["state" if self._name == "gt.swol.contract" else "contract_id.state"])
    @api.depends_context("uid", "company")
    def _awaiting_billing(self):
        # Only forms requesting the count need the full billing preflight.
        # The dashboard already calculates eligibility for its own queue.
        key = self._event_key()
        lines = self.env["gt.swol.claim.line"].with_context(active_test=False).search([
            (key, "in", self.ids), ("state", "=", "approved")])
        ready = set(lines.claim_id._ready().ids)
        waiting = {}
        for line in lines:
            if line.claim_id.id in ready:
                waiting.setdefault(line[key].id, set()).add(line.claim_id.id)
        for rec in self:
            rec.awaiting_billing = len(waiting.get(rec.id, ()))

    def _financials(self):
        key = self._event_key()
        packages = self.env["gt.swol.work.package"].with_context(active_test=False)
        if key == "work_package_id":
            packages = self
        else:
            packages = packages.search([(key, "in", self.ids)])
        # The ledger reader can see commercial quantities and untaxed amounts only.
        lines = self.env["account.move.line"].sudo()
        stats = {}
        for state, kind in (("draft", "in_invoice"), ("posted", "in_invoice"), ("posted", "in_refund")):
            rows = lines._read_group([("swol_package_id", "in", packages.ids), ("parent_state", "=", state),
                                      ("move_id.move_type", "=", kind)], ["swol_package_id"],
                                     ["quantity:sum", "price_subtotal:sum"])
            for package, qty, amount in rows:
                rid = package.id if key == "work_package_id" else package[key].id
                values = stats.setdefault((rid, state, kind), [0, 0])
                values[0] += qty
                values[1] += amount
        for rec in self:
            draft, rec.draft_billed = stats.get((rec.id, "draft", "in_invoice"), (0, 0))
            gross, rec.gross_billed = stats.get((rec.id, "posted", "in_invoice"), (0, 0))
            credit, rec.posted_credits = stats.get((rec.id, "posted", "in_refund"), (0, 0))
            rec.net_billed = rec.gross_billed - rec.posted_credits
            rec.certified_gap = rec.certified_amount_untaxed - rec.net_billed
            rec.protected_gap = rec.protected_reserved_amount - rec.net_billed
            if key == "work_package_id":
                rec.draft_qty = draft
                rec.gross_qty = gross
                rec.credited_qty = credit
                rec.net_qty = rec.uom_id.round(gross - credit) if rec.uom_id else 0


class Package(models.Model):
    _inherit = "gt.swol.work.package"

    draft_qty = fields.Float(compute="_financials", digits="Product Unit")
    gross_qty = fields.Float(compute="_financials", digits="Product Unit")
    credited_qty = fields.Float(compute="_financials", digits="Product Unit")
    net_qty = fields.Float(compute="_financials", digits="Product Unit")


class Claim(models.Model):
    _inherit = "gt.swol.claim"

    def action_billing_dialog(self):
        financial_access(self)
        return dict(type="ir.actions.act_window", res_model="gt.swol.billing.request", view_mode="form",
                    target="new", name=_("Supplier document"), context=dict(default_claim_id=self.id,
                    default_operation=self.env.context.get("operation", "bill")))


class Contract(models.Model):
    _inherit = "gt.swol.contract"

    def action_activation_document(self):
        financial_access(self, "admin")
        return dict(type="ir.actions.act_window", res_model="gt.swol.billing.request", view_mode="form",
                    target="new", name=_("Activation evidence"), context=dict(default_agreement_id=self.id,
                    default_operation="evidence"))

    def action_closure_dialog(self):
        financial_access(self, "admin")
        return dict(type="ir.actions.act_window", res_model="gt.swol.billing.request", view_mode="form",
                    target="new", name=_("Close subcontract"), context=dict(default_agreement_id=self.id,
                    default_operation="close"))


class Request(models.TransientModel):
    _name = "gt.swol.billing.request"
    _description = "Request a controlled financial operation"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    operation = fields.Selection([("bill", "Supplier invoice"), ("credit", "Credit note"),
                                  ("replace", "Replacement"), ("cancel", "Cancel draft"), ("close", "Close"), ("evidence", "Activation evidence")],
                                 required=True)
    claim_id = fields.Many2one("gt.swol.claim")
    agreement_id = fields.Many2one("gt.swol.contract")
    source_id = fields.Many2one("account.move.line")
    quantity = fields.Float(digits="Product Unit")
    reference = fields.Char()
    reason = fields.Text()
    # Confirmation runs in a separate request. A bytea column loses the
    # original filename required by the protected evidence workflow.
    document = fields.Binary(attachment=True)

    def action_apply(self):
        self.ensure_one()
        self.check_access("read")
        if self.operation == "evidence":
            financial_access(self.agreement_id, "admin")
            self.env["gt.swol.billing.evidence"].create(dict(contract_id=self.agreement_id.id,
                                                            document=self.document))
            return {"type": "ir.actions.act_window_close"}
        if self.operation == "close":
            self.agreement_id.action_close(self.reason or "")
            return {"type": "ir.actions.act_window_close"}
        c = self.claim_id
        financial_access(c)
        if not self.document:
            raise ValidationError(_("Attach a named supplier document."))
        file = self.env["gt.swol.billing.evidence"].create(dict(contract_id=c.contract_id.id, document=self.document))
        if self.operation == "cancel":
            c.action_cancel_bill(self.reason or "", file.id)
            return {"type": "ir.actions.act_window_close"}
        if self.operation == "credit":
            return c.action_credit(self.reference, self.reason or "", file.id, self.source_id.id, self.quantity)
        return c.action_create_bill(self.reference, self.reason or _("Supplier invoice"), file.id,
                                    self.operation == "replace")
