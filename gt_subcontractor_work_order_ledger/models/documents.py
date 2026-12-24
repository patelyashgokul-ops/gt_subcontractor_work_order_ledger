from odoo import _, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import format_datetime


class Document(models.AbstractModel):
    _name = "gt.swol.document"
    _description = "Authorized current ledger document"

    def _get_report_values(self, docids, data=None):
        self.env["gt.swol.contract"]._require_role("reader")
        if not docids or any(type(i) is not int or i <= 0 for i in docids):
            raise AccessError(_("Invalid document selection."))
        docs = self.env[self._source].with_context(active_test=False).search([("id", "in", docids)])
        if set(docs.ids) != set(docids) or docs.company_id - self.env.companies:
            raise AccessError(_("Document selection unavailable."))
        docs = docs.browse(docids)
        contracts = docs if self._source == "gt.swol.contract" else docs.contract_id
        contracts.check_access("read")
        if self._source == "gt.swol.certificate" and any(d.state != "certified" for d in docs):
            raise ValidationError(_("Only certified measurements may be printed."))
        if self._source == "gt.swol.contract" and any(not c.prepared for c in docs):
            raise ValidationError(_("Prepare the scope before printing a ledger."))
        return dict(doc_ids=docs.ids, doc_model=self._source, docs=docs,
                    generated=format_datetime(self.env, fields.Datetime.now()))

    def _attempts(self, claims):
        attempts = self.env["gt.swol.billing.attempt"]
        if not attempts.has_access("read") or not self.env["account.move"].has_access("read"):
            return None
        rows = attempts.search([("claim_id", "in", claims.ids)], order="claim_id, generation")
        if not rows.bill_id.has_access("read"):
            return None
        return rows


class CertificateReport(models.AbstractModel):
    _name = "report.gt_subcontractor_work_order_ledger.certificate_pdf"
    _inherit = "gt.swol.document"
    _description = "Completion certificate"
    _source = "gt.swol.certificate"


class ClaimReport(models.AbstractModel):
    _name = "report.gt_subcontractor_work_order_ledger.claim_pdf"
    _inherit = "gt.swol.document"
    _description = "Claim reconciliation"
    _source = "gt.swol.claim"

    def _get_report_values(self, docids, data=None):
        values = super()._get_report_values(docids, data)
        values["history"] = {d.id: self._attempts(d) for d in values["docs"]}
        return values


class LedgerReport(models.AbstractModel):
    _name = "report.gt_subcontractor_work_order_ledger.contract_pdf"
    _inherit = "gt.swol.document"
    _description = "Subcontract financial ledger"
    _source = "gt.swol.contract"

    def _get_report_values(self, docids, data=None):
        values = super()._get_report_values(docids, data)
        history = {}
        for c in values["docs"]:
            claims = c._all_claims()
            packages = c.work_order_ids.filtered(lambda o: o.state == "draft").package_ids
            events = c.env["gt.swol.certificate.line"].search(
                [("contract_id", "=", c.id), ("state", "=", "certified")],
                order="approval_date, work_package_id, certification_sequence, id")
            history[c.id] = dict(packages=packages, broken=packages.filtered("discrepancy"),
                                 events=events, claims=claims.sorted("id"), attempts=self._attempts(claims),
                                 issues=claims.exception_ids.filtered(lambda e: e.state == "open"))
        values["history"] = history
        return values
