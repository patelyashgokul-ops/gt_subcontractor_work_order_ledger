from odoo import _, api, fields, models


class Project(models.Model):
    _inherit = "project.project"

    swol_contract_count = fields.Integer(compute="_compute_swol_count", groups="gt_subcontractor_work_order_ledger.group_reader")

    def _swol_contracts(self):
        self.check_access("read")
        return self.env["gt.swol.contract"].with_context(active_test=False).search([
            ("project_id", "in", self.ids), ("company_id", "in", self.env.companies.ids)
        ])

    @api.depends_context("uid", "company")
    def _compute_swol_count(self):
        contracts = self._swol_contracts()
        for rec in self:
            rec.swol_contract_count = len(contracts.filtered(lambda c: c.project_id == rec))

    def action_swol_contracts(self):
        self.ensure_one()
        contracts = self._swol_contracts()
        return {"type": "ir.actions.act_window", "name": _("Subcontracts"),
                "res_model": "gt.swol.contract", "view_mode": "list,form",
                "domain": [("id", "in", contracts.ids)], "context": {"active_test": False}}
