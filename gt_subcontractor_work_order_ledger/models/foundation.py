from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

MODULE = "gt_subcontractor_work_order_ledger."


class Company(models.Model):
    _inherit = "res.company"

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        companies._ensure_swol_sequences()
        return companies

    def _ensure_swol_sequences(self):
        # Install/upgrade or just-created companies only. Never create on first use.
        sequences = self.env["ir.sequence"].sudo().with_context({})
        for company in self or self.with_context(active_test=False).search([]):
            for code, prefix in (("gt.swol.contract", "SC"), ("gt.swol.work.order", "WO"),
                                 ("gt.swol.certificate", "CERT"), ("gt.swol.correction", "CORR"),
                                 ("gt.swol.claim", "CLM")):
                if not sequences.with_context(active_test=False).search_count([
                    ("company_id", "=", company.id), ("code", "=", code)
                ]):
                    sequences.create(dict(name=code, code=code, company_id=company.id,
                                          prefix=prefix + "/%(year)s/", padding=5))


class Scope(models.AbstractModel):
    _name = "gt.swol.scope"
    _description = "Draft scope safeguards"
    _check_company_auto = True

    active = fields.Boolean(default=True)
    description = fields.Text()
    notes = fields.Text()
    _fixed = frozenset()
    _derived = frozenset()

    def _guard_scope(self):
        contracts = self if self._name == "gt.swol.contract" else self.contract_id
        contracts._lock_scope()
        if any(contracts.mapped("prepared")):
            raise ValidationError(_("Unprepare the scope before making commercial changes."))

    def _require_role(self, role):
        if not self.env.su and not self.env.user.has_group(MODULE + "group_" + role):
            raise AccessError(_("This operation requires a subcontract %s.", role))

    def _editable(self):
        for rec in self:
            if not rec.active or getattr(rec, "state", "draft") != "draft":
                raise ValidationError(_("%s is archived or cancelled.", rec.display_name))

    def _validate(self):
        self._editable()
        self._check_company()

    @api.model
    def default_get(self, names):
        values = super().default_get(names)
        for key in self._derived:
            values.pop(key, None)
        values.update({k: v for k, v in {"active": True, "state": "draft"}.items()
                       if k in names and k in self._fields})
        return values

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        self._require_role("officer")
        for vals in vals_list:
            if self._derived.intersection(vals) or vals.get("state", "draft") != "draft" or not vals.get("active", True):
                raise ValidationError(_("Create an active draft without overriding derived fields."))
        records = super().create(vals_list)
        records._guard_scope()
        records._validate()
        return records

    def write(self, vals):
        self.check_access("write")
        if self._name == "gt.swol.contract" and set(vals) == {"active"}:
            self._lock_scope()
        else:
            self._guard_scope()
        if set(vals) == {"active"}:
            self._require_role("manager")
            if any(getattr(r, "state", None) != "cancel" for r in self):
                raise ValidationError(_("Only cancelled agreements and orders can be archived."))
            return super().write(vals)
        self._require_role("officer")
        if (self._fixed | self._derived | {"state", "active"}).intersection(vals):
            raise ValidationError(_("Identity, status and source values are protected. Use the draft actions."))
        self._editable()
        result = super().write(vals)
        self._validate()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_only_unused(self):
        self._require_role("officer")
        self._editable()
        self._guard_scope()
        self._check_unused()

    def _check_unused(self):
        if any(getattr(r, "work_order_ids", False) or getattr(r, "package_ids", False)
               for r in self.with_context(active_test=False)):
            raise ValidationError(_("Remove unused draft children first. Historical children must be retained."))

    def copy(self, default=None):
        raise ValidationError(_("Create new scope from a distinct purchase source instead of duplicating it."))


class Header(models.AbstractModel):
    _name = "gt.swol.header"
    _inherit = "gt.swol.scope"
    _description = "Numbered draft scope"

    name = fields.Char(required=True, readonly=True, copy=False)
    state = fields.Selection([("draft", "Draft"), ("cancel", "Cancelled")],
                             required=True, default="draft", readonly=True, index=True)
    planned_start_date = fields.Date()
    planned_end_date = fields.Date()
    responsible_id = fields.Many2one("res.users", check_company=True, default=lambda self: self.env.user)
    _number_unique = models.Constraint("UNIQUE(company_id, name)", "Reference already used in this company.")

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        prepared = []
        for vals in vals_list:
            company = self._source_company(vals)
            if not company or company not in self.env.companies:
                raise AccessError(_("Select an allowed company for the draft."))
            sequence = self.env["ir.sequence"].with_context({}).with_company(company).search([
                ("company_id", "=", company.id), ("code", "=", self._name)
            ])
            if len(sequence) != 1:
                raise ValidationError(_("Check the numbering configuration for %s.", company.name))
            prepared.append(dict(vals, name=sequence.next_by_id()))
        return super().create(prepared)

    def _validate(self):
        super()._validate()
        for rec in self:
            if rec.planned_start_date and rec.planned_end_date and rec.planned_start_date > rec.planned_end_date:
                raise ValidationError(_("%s ends before its planned start.", rec.name))

    def action_cancel(self):
        self.check_access("write")
        self._require_role("manager")
        self._editable()
        self._guard_scope()
        self._check_cancel()
        return super(Scope, self).write({"state": "cancel"})

    def _check_cancel(self):
        self._check_unused()
