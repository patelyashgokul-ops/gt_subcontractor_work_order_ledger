from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .foundation import Scope
from .progress import serialize

# Remains closed until release verification. Tests patch this in-process only.
PRODUCTION_VERIFIED = False


def financial_error(category, message):
    """Keep the user-facing native exception and a stable classification for revalidation."""
    error = ValidationError(message)
    error.billing_category = category
    return error


def financial_access(record, role="accountant"):
    record.ensure_one()
    record.check_access("read")
    contract = record if record._name == "gt.swol.contract" else record.contract_id
    contract._require_role(role)
    if record.company_id != record.env.company or not (
            record.env.su or record.env.user.has_group("account.group_account_invoice")):
        raise AccessError("Switch to the document company and obtain native billing access.")
    record.env["account.move"].check_access("read")


class Enrollment(models.Model):
    _name = "gt.swol.enrollment"
    _inherit = "gt.swol.journal"
    _description = "Dedicated subcontract service"
    _rec_name = "product_id"

    contract_id = fields.Many2one("gt.swol.contract", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    product_id = fields.Many2one("product.product", required=True, index=True, ondelete="restrict")
    status = fields.Selection(related="contract_id.state")
    _unique_product = models.Constraint("UNIQUE(product_id)", "Already enrolled.")


def enrolled(products, synchronize=False):
    if not products:
        return False
    if synchronize:
        serialize(products.filtered(lambda p: p.company_id and p.type == "service"))
    return products.env["gt.swol.enrollment"].sudo().search_count([("product_id", "in", products.ids)], limit=1)


class Contract(models.Model):
    _inherit = "gt.swol.contract"

    state = fields.Selection(selection_add=[("active", "Active"), ("hold", "On Hold"), ("closed", "Closed")],
                             ondelete=dict.fromkeys(["active", "hold", "closed"], "set default"))
    enrollment_ids = fields.One2many("gt.swol.enrollment", "contract_id", readonly=True)

    billing_file_ids = fields.One2many("gt.swol.billing.evidence", "contract_id", readonly=True)

    def _financial_scope(self, activation=False):
        if not self.prepared:
            raise ValidationError(_("Prepare the commercial scope first."))
        try:
            self._review()
        except ValidationError as exc:
            raise financial_error("Purchase scope mismatch", str(exc)) from exc
        po = self.purchase_order_id
        packages = self.work_order_ids.filtered(lambda o: o.state == "draft").package_ids
        products = packages.product_id
        if activation:
            serialize(products)
        if not self.env["account.journal"].search_count([
                ("company_id", "=", self.company_id.id), ("type", "=", "purchase"),
                ("currency_id", "in", [False, self.currency_id.id])]):
            raise ValidationError(_("Configure a compatible purchase journal."))
        if not self.vendor_id.property_account_payable_id or not self.currency_id.active:
            raise ValidationError(_("Configure the supplier payable account."))
        for p in products:
            if (not p.active or p.company_id != self.company_id or not p.purchase_ok or
                    p.purchase_method != "purchase" or not p.product_tmpl_id.get_product_accounts(
                        fiscal_pos=po.fiscal_position_id)["expense"]):
                raise financial_error("Product enrollment conflict", _("Use dedicated company services with ordered billing and expense accounts: %s", p.display_name))
        for line in packages.purchase_line_id:
            if line.is_downpayment or any(not t.active or t.company_id != self.company_id or
                                          t.type_tax_use != "purchase" for t in line.tax_ids):
                raise ValidationError(_("Check purchase taxes and down payments on %s.", line.name))
        if not activation:
            if self.enrollment_ids.product_id != products:
                raise ValidationError(_("Inconsistent service enrollment."))
            return
        if enrolled(products) or self.env["purchase.order.line"].sudo().search_count([
                ("product_id", "in", products.ids), ("order_id", "!=", po.id)], limit=1):
            raise financial_error("Product enrollment conflict", _("These services are already used by another purchase or subcontract."))
        claims = self._all_claims()
        history = self.env["account.move.line"].sudo().search([
            "|", ("purchase_line_id", "in", po.order_line.ids), ("product_id", "in", products.ids)], limit=1).move_id
        history |= self.env["account.move"].sudo().search([
            ("company_id", "=", self.company_id.id), ("move_type", "in", ["in_invoice", "in_refund", "in_receipt"]),
            "|", ("invoice_origin", "in", [po.name, self.name] + claims.mapped("name")),
            "&", ("commercial_partner_id", "=", self.vendor_id.commercial_partner_id.id),
            ("ref", "in", claims.mapped("claim_reference"))], limit=1)
        if history:
            history.with_env(self.env).check_access("read")
            raise financial_error("Existing billing before activation", _("Existing billing history on %s: %s", po.name, history.mapped("display_name")))
        for p in packages:
            if (p.purchase_line_id.qty_invoiced or p.available_claim_qty < 0 or p.remaining_work_qty < 0
                    or p.available_certified_amount < 0 or self.currency_id.compare_amounts(
                        p.effective_certified_qty * p.agreed_rate, p.certified_amount_untaxed)):
                raise ValidationError(_("Reconcile package %s.", p.package_code))
        for event in self.env["gt.swol.certificate.line"].with_context(active_test=False).search([
                ("work_package_id", "in", packages.ids), ("state", "=", "certified")]):
            if (event.available_source_qty < 0 or event.uom_id.compare(
                    sum(event.reduction_ids.mapped("reduced_qty")), max(0, -event.certified_delta_qty))
                    or self.currency_id.compare_amounts(sum(event.reduction_ids.mapped("reduced_amount")),
                                                        max(0, -event.certified_delta_amount))):
                raise ValidationError(_("Reconcile certification %s.", event.measurement_reference))
        for claim in claims.filtered(lambda c: c.state == "approved"):
            claim._verify_reservations()
        if claims.exception_ids.filtered(lambda e: e.state == "open" and e.severity == "blocking"):
            raise ValidationError(_("Resolve open blocking claim exceptions before enrollment."))
        self.env["gt.swol.enrollment"]._append([dict(contract_id=self.id, product_id=p.id) for p in products])

    def _all_claims(self):
        return self.env["gt.swol.claim"].with_context(active_test=False).search([("contract_id", "=", self.id)])

    def _transition(self, allowed, target, reason=""):
        financial_access(self, "admin")
        self.check_access("write")
        self._lock_scope()
        if self.state not in allowed.split():
            raise ValidationError(_("Refresh the agreement status."))
        serialize(self.purchase_order_id)
        self.work_order_ids.package_ids._lock_packages()
        with self.env.cr.savepoint():
            if target == "active":
                if not PRODUCTION_VERIFIED:
                    raise ValidationError(_("Production billing is disabled pending financial verification."))
                self._financial_scope(activation=self.state == "draft")
            if target == "cancel" and (self._all_claims() or self.env["gt.swol.certificate"].with_context(
                    active_test=False).search_count([("contract_id", "=", self.id)], limit=1)):
                raise ValidationError(_("Only an unused agreement may be cancelled."))
            if target == "closed":
                claims = self._all_claims()
                if (not reason.strip() or self.pending_certificate_count or any(
                        c.state in ("draft", "submitted") or c.state == "approved" and c.billing_status != "posted"
                        for c in claims) or claims.sudo().attempt_ids.move_ids.filtered(lambda m: m.state == "draft")
                        or claims.exception_ids.filtered(lambda e: e.state == "open" and e.severity == "blocking")):
                    raise ValidationError(_("Resolve commitments and provide a closure reason."))
            super(Scope, self).write({"state": target})
            self.message_post(body=_("Billing status changed to %s. %s", target, reason))
        return True

    def action_activate(self):
        return self._transition("draft", "active")

    def action_hold(self):
        return self._transition("active", "hold")

    def action_resume(self):
        return self._transition("hold", "active")

    def action_cancel_unused(self):
        return self._transition("active hold", "cancel")

    def action_close(self, reason=""):
        return self._transition("active hold", "closed", reason)


class Purchase(models.Model):
    _inherit = "purchase.order"

    def action_create_invoice(self, attachment_ids=False):
        self.check_access("read")
        if self.env["gt.swol.enrollment"].sudo().search_count([
                ("contract_id.purchase_order_id", "in", self.ids)], limit=1):
            raise ValidationError(_("Bill enrolled purchases through approved subcontract claims."))
        return super().action_create_invoice(attachment_ids=attachment_ids)


def protect(products):
    if enrolled(products, True):
        raise ValidationError("Dedicated subcontract service configuration is protected.")


CONFIG = {"type", "purchase_ok", "company_id", "active", "uom_id", "purchase_method", "product_tmpl_id",
          "attribute_line_ids", "uom_ids"}


class Template(models.Model):
    _inherit = "product.template"

    def write(self, vals):
        if CONFIG.intersection(vals):
            self.check_access("write")
            protect(self.with_context(active_test=False).product_variant_ids)
        return super().write(vals)


class Product(models.Model):
    _inherit = "product.product"

    def write(self, vals):
        if CONFIG.intersection(vals):
            self.check_access("write")
            protect(self)
        return super().write(vals)


class PurchaseLine(models.Model):
    _inherit = "purchase.order.line"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        protect(lines.product_id)
        return lines

    def write(self, vals):
        result = super().write(vals)
        if {"product_id", "order_id"} & vals.keys():
            protect(self.product_id)
        return result
