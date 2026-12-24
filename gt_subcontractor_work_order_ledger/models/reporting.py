"""Current commercial position. No snapshot writes or currency conversion."""
from collections import Counter

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import format_amount, format_date, format_datetime, formatLang

from .foundation import MODULE


AMOUNTS = dict(contracted="contract_amount_untaxed", certified="certified_amount_untaxed",
               protected="protected_reserved_amount", available="available_certified_amount",
               pending="pending_requested_amount", draft="draft_billed", gross="gross_billed",
               credits="posted_credits", net="net_billed", gap="protected_gap",
               certified_gap="certified_gap")


class Scope(models.AbstractModel):
    _inherit = "gt.swol.scope"

    def export_data(self, fields_to_export):
        result = super().export_data(fields_to_export)
        # The native XLSX writer infers formulas from untrusted text.
        for row in result["datas"]:
            for i, value in enumerate(row):
                if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "{=")):
                    row[i] = "'" + value
        return result

    def action_ledger_lines(self):
        self.ensure_one()
        self.check_access("read")
        key = self._event_key()
        domain = [(key, "=", self.id)] if key != "work_package_id" else [("id", "=", self.id)]
        return self.env["gt.swol.contract"]._ledger_action(
            self.env["gt.swol.work.package"].with_context(active_test=False).search(domain))


class Package(models.Model):
    _inherit = "gt.swol.work.package"

    discrepancy = fields.Boolean(compute="_check_balance", string="Reconciliation required")
    lifecycle = fields.Selection(related="contract_id.state", string="Agreement lifecycle")

    @api.depends("amount_untaxed", "certified_amount_untaxed", "protected_reserved_amount",
                 "net_billed", "available_certified_amount", "gross_billed", "posted_credits",
                 "protected_gap", "certified_gap")
    def _check_balance(self):
        for p in self:
            if not p.currency_id:
                p.discrepancy = False
                continue
            compare = p.currency_id.compare_amounts
            c, r, n = p.certified_amount_untaxed, p.protected_reserved_amount, p.net_billed
            p.discrepancy = any((compare(p.amount_untaxed, c) < 0, compare(c, r) < 0,
                                 compare(r, n) < 0, compare(n, 0) < 0,
                                 compare(p.available_certified_amount, c - r),
                                 compare(n, p.gross_billed - p.posted_credits),
                                 compare(p.protected_gap, r - n), compare(p.certified_gap, c - n)))


class Allocation(models.Model):
    _inherit = "gt.swol.allocation"

    supplier_reference = fields.Char(related="claim_id.claim_reference")
    claim_date = fields.Date(related="claim_id.claim_date")
    measurement = fields.Char(related="certificate_line_id.measurement_reference")
    protected_qty = fields.Float(compute="_effective", digits="Product Unit")
    protected_amount = fields.Monetary(compute="_effective")

    @api.depends("reservation_state", "allocated_qty", "allocated_amount")
    def _effective(self):
        for row in self:
            live = row.reservation_state == "reserved"
            row.protected_qty = row.allocated_qty if live else 0
            row.protected_amount = row.allocated_amount if live else 0


class Claim(models.Model):
    _inherit = "gt.swol.claim"

    ready_to_bill = fields.Boolean(compute="_eligibility", search="_search_ready")

    @api.depends("state", "contract_id.state", "billing_status", "exception_ids.state",
                 "exception_ids.severity", "allocation_ids.reservation_state")
    def _eligibility(self):
        eligible = set(self._ready().ids)
        for claim in self:
            claim.ready_to_bill = claim.id in eligible

    def _search_ready(self, operator, value):
        if operator != "in":
            return NotImplemented
        candidates = self.search([("state", "=", "approved"), ("contract_id.state", "=", "active")])
        return [("id", "in", candidates._ready().ids)]

    def _ready(self):
        """Only initial generations. Check commercial capacity before offering the workflow."""
        candidates = self.filtered(lambda c: c.state == "approved" and c.contract_id.state == "active"
                                   and c.billing_status == "none" and not any(
                                       e.state == "open" and e.severity == "blocking" for e in c.exception_ids))
        eligible = []
        for contract, claims in candidates.grouped("contract_id").items():
            # The native preflight reads purchase and journal configuration. Operational
            # readers receive only the reservation check, never elevated source access.
            native = all(self.env[m].has_access("read") for m in (
                "account.journal", "purchase.order", "account.account"))
            if native:
                try:
                    contract.with_company(contract.company_id)._financial_scope()
                except ValidationError:
                    continue
                except AccessError:
                    native = False
            for claim in claims:
                try:
                    claim._verify_reservations()
                except ValidationError:
                    continue
                if native and any(line.uom_id.compare(line.purchase_line_id.qty_to_invoice, line.approved_qty) < 0
                                  for line in claim.line_ids):
                    continue
                eligible.append(claim.id)
        return self.browse(eligible)


class Contract(models.Model):
    _inherit = "gt.swol.contract"

    def action_scope_claims(self):
        self.ensure_one()
        self.check_access("read")
        return dict(type="ir.actions.act_window", name=_("Claims"), res_model="gt.swol.claim",
                    view_mode="list,form", domain=[("contract_id", "=", self.id)],
                    context={"active_test": False, "default_contract_id": self.id})

    def action_scope_issues(self):
        self.ensure_one()
        self.check_access("read")
        return dict(type="ir.actions.act_window", name=_("Blocking exceptions"), res_model="gt.swol.exception",
                    view_mode="list,form", domain=[("contract_id", "=", self.id), ("state", "=", "open"),
                                                  ("severity", "=", "blocking")])

    def _ledger_action(self, records):
        records.check_access("read")
        package = records._name == "gt.swol.work.package"
        view = "package_ledger" if package else "contract_ledger"
        return dict(type="ir.actions.act_window", name=_("Work package ledger") if package else _("Financial ledger"),
                    res_model=records._name, views=[(self.env.ref(MODULE + view).id, "list"), (False, "form")],
                    domain=[("id", "in", records.ids)], context={"active_test": False, "create": False})

    def _position(self, currency, ready):
        totals = {key: currency.round(sum(self.mapped(field))) for key, field in AMOUNTS.items()}
        total = totals["contracted"]
        return dict(totals, count=len(self), active=sum(c.state == "active" for c in self),
                    completion=100 * totals["certified"] / total if total else None,
                    issues=sum(self.mapped("blocking_exception_count")),
                    ready=sum(ready[c.id] for c in self))

    @api.model
    def control_center(self, filters=None, drill=None, row=None):
        self._require_role("reader")
        self.check_access("read")
        invalid = AccessError(_("This selection is unavailable. Reset the filters and try again."))
        filters = {} if filters is None else filters
        keys = {"company", "currency", "project", "vendor", "contract", "state"}
        if not isinstance(filters, dict) or filters.keys() - keys or any(
                type(v) is not (str if k == "state" else int) for k, v in filters.items()):
            raise invalid
        companies = self.env.companies
        company = companies.filtered(lambda c: c.id == filters.get("company", self.env.company.id))
        if not company:
            raise invalid
        model = self.with_context(active_test=False, allowed_company_ids=company.ids)
        env = model.env
        all_records = model.search([("company_id", "=", company.id), ("prepared", "=", True)])
        currencies = all_records.currency_id or company.currency_id
        default = company.currency_id if company.currency_id in currencies else currencies[:1]
        currency = currencies.filtered(lambda c: c.id == filters.get("currency", default.id))
        if not currency:
            raise invalid
        scope = all_records.filtered(lambda c: c.currency_id == currency)
        projects = scope.project_id._filtered_access("read")
        vendors = scope.vendor_id._filtered_access("read")
        states = dict(model._fields["state"]._description_selection(env))
        choices = dict(company=companies, currency=currencies, vendor=vendors, project=projects, contract=scope)
        if any(k in filters and filters[k] not in records.ids for k, records in choices.items()):
            raise invalid
        if "state" in filters and filters["state"] not in states:
            raise invalid
        matching = scope.filtered(lambda c: all(filters.get(k, v) == v for k, v in (
            ("project", c.project_id.id), ("vendor", c.vendor_id.id), ("contract", c.id), ("state", c.state))))
        records = matching.filtered(lambda c: c.state in ("active", "hold", "closed"))
        prepared = matching.filtered(lambda c: c.state == "draft")
        base = [("contract_id", "in", records.ids)]
        claims = env["gt.swol.claim"]
        ready = claims.search(base + [("state", "=", "approved")])._ready()
        counts = Counter(c.contract_id.id for c in ready)
        issues = env["gt.swol.exception"].search(base + [("state", "=", "open"), ("severity", "=", "blocking")],
                                                order="detected_at desc, id desc")
        packages = env["gt.swol.work.package"].search(base + [("work_order_id.state", "=", "draft")])
        broken = packages.filtered("discrepancy")
        queues = {}
        certificates = env["gt.swol.certificate"]
        if certificates.has_access("read") and (env.su or any(env.user.has_group(MODULE + "group_" + role)
                                                             for role in ("manager", "engineer", "auditor"))):
            queues["certificates"] = certificates.search(base + [("state", "=", "submitted")])
        queues.update({
            "claims": claims.search(base + [("state", "=", "submitted")]),
            "blocked": issues.claim_id, "ready": ready,
        })
        moves = env["account.move"]
        native = moves.has_access("read") and env["gt.swol.billing.attempt"].has_access("read")
        if native:
            managed = moves.search([("swol_attempt_id.contract_id", "in", records.ids),
                                    ("company_id", "=", company.id), ("currency_id", "=", currency.id)])
            queues.update(bills=managed.filtered(lambda m: m.state == "draft" and m.move_type == "in_invoice"),
                          refunds=managed.filtered(lambda m: m.state == "draft" and m.move_type == "in_refund"))
        if drill is not None:
            if not isinstance(drill, str):
                raise invalid
            if drill in ("project", "vendor"):
                if type(row) is not int or row not in choices[drill].ids:
                    raise invalid
                return self._ledger_action(records.filtered(lambda c: c[drill + "_id"].id == row))
            if drill in ("ledger", "active", "prepared", "packages", "broken"):
                return self._ledger_action(dict(ledger=records, active=records.filtered(lambda c: c.state == "active"),
                                                prepared=prepared, packages=packages, broken=broken)[drill])
            targets = dict(queues, issues=issues)
            if native:
                targets["net"] = managed.filtered(lambda m: m.state == "posted")
            if drill not in targets:
                raise invalid
            target = targets[drill]
            if row is not None and (type(row) is not int or row not in target.ids):
                raise invalid
            target.check_access("read")
            return dict(type="ir.actions.act_window", name=target._description, res_model=target._name,
                        views=[(False, "form")] if row else [(False, "list"), (False, "form")],
                        domain=[("id", "in", target.ids)], res_id=row or False,
                        context={"active_test": False, "create": False})

        def label(rec, allowed):
            return rec.display_name if rec in allowed else _("Restricted")

        def analysis(key):
            return [dict(group._position(currency, counts), id=ref.id, name=ref.display_name)
                    for ref, group in records.grouped(key + "_id").items() if ref in choices[key]]

        def detail(doc):
            move = doc._name == "account.move"
            cert = doc._name == "gt.swol.certificate"
            c = doc.swol_contract_id if move else doc.contract_id
            date = doc.invoice_date or doc.date if move else doc.measurement_date if cert else doc.claim_date
            amount = doc.amount_untaxed if move else doc.certificate_amount_untaxed if cert else doc.requested_amount
            owner = c.responsible_id if move else doc.reviewer_id or c.responsible_id
            return dict(id=doc.id, name=doc.display_name, vendor=label(c.vendor_id, vendors),
                        project=label(c.project_id, projects), date=format_date(env, date),
                        owner=owner.display_name, amount=amount,
                        status=dict(doc._fields["state"]._description_selection(env))[doc.state])

        options = {k: [(r.id, r.display_name) for r in rs] for k, rs in choices.items()}
        options["state"] = list(states.items())
        return dict(filters=dict(filters, company=company.id, currency=currency.id), options=options,
                    code=currency.name, prepared=len(prepared), native=native, broken=len(broken),
                    totals=records._position(currency, counts), project=analysis("project"), vendor=analysis("vendor"),
                    queues={k: dict(count=len(rs), rows=[detail(r) for r in rs[:5]]) for k, rs in queues.items()},
                    issues=[dict(detail(e.claim_id), id=e.id, kind=e.exception_type, description=e.description,
                                 date=format_datetime(env, e.detected_at), requested=e.requested_qty,
                                 available=e.available_qty, unit=e.work_package_id.uom_id.display_name,
                                 exposure=e.exposure_amount) for e in issues[:8]])


class Attempt(models.Model):
    _inherit = "gt.swol.billing.attempt"

    reconciliation = fields.Text(compute="_reconcile_lines", string="Posted quantities by original invoice line")
    replacement = fields.Boolean(compute="_reconcile_lines", string="Eligible for replacement review")

    @api.depends("status", "claim_id.billing_status", "claim_id.agreement_state", "move_ids.state")
    def _reconcile_lines(self):
        for attempt in self:
            bill = attempt.bill_id
            attempt.move_ids.check_access("read")
            attempt.replacement = (attempt == attempt.claim_id.attempt_ids[:1]
                                   and attempt.status in ("credited", "cancel")
                                   and attempt.claim_id.state == "approved"
                                   and attempt.contract_id.state == "active"
                                   and not attempt.claim_id.has_draft_bill)
            rows = []
            if bill.state == "posted":
                credits = attempt._credits().invoice_line_ids.grouped("swol_source_line_id")
                for line in bill.invoice_line_ids:
                    matched = credits.get(line, self.env["account.move.line"])
                    qty = sum(matched.mapped("quantity"))
                    amount = sum(matched.mapped("price_subtotal"))
                    currency = attempt.currency_id
                    rows.append(_(
                        "%(code)s (%(unit)s) · Original %(original)s / %(gross)s · Credited %(credited)s / %(credit)s "
                        "· Net and remaining creditable %(net)s / %(amount)s · Protected %(protected)s",
                        code=line.swol_package_id.package_code, unit=line.product_uom_id.display_name,
                        original=formatLang(self.env, line.quantity, dp="Product Unit"),
                        gross=format_amount(self.env, line.price_subtotal, currency),
                        credited=formatLang(self.env, qty, dp="Product Unit"),
                        credit=format_amount(self.env, amount, currency),
                        net=formatLang(self.env, line.quantity - qty, dp="Product Unit"),
                        amount=format_amount(self.env, line.price_subtotal - amount, currency),
                        protected=formatLang(self.env, sum(line.swol_claim_line_id.allocation_ids.mapped(
                            "protected_qty")), dp="Product Unit")))
            attempt.reconciliation = "\n".join(rows)

