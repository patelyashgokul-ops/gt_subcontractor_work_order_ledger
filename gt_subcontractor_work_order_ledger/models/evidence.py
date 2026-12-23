import hashlib

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .certificate import allow

_UPLOAD = object()
_OWNER = "gt.swol.evidence"
_CLAIM = "gt.swol.claim.evidence"
_OWNERS = {_OWNER, _CLAIM, "gt.swol.billing.evidence"}


class Evidence(models.AbstractModel):
    _name = "gt.swol.upload"
    _inherit = "gt.swol.protected"
    _description = "Protected supporting file"

    document = fields.Binary(required=True, attachment=True)
    name = fields.Char(required=True, readonly=True)
    digest = fields.Char(required=True, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access("create")
        batch = []
        for vals in vals_list:
            allow(vals, self._inputs)
            self._authorize(vals)
            data = self._fields["document"].convert_to_cache(vals.get("document"), self)
            if not data or not data.filename or not 0 < data.size <= 20 * 1024 * 1024:
                raise ValidationError(_("Upload a named, nonempty file up to 20 MiB."))
            if data.filename.lower().rsplit(".", 1)[-1] not in {"pdf", "png", "jpg", "jpeg", "txt", "csv", "xlsx"}:
                raise ValidationError(_("Use a supported document filename."))
            batch.append(dict(vals, name=data.filename, digest=hashlib.sha256(data.content).hexdigest()))
        clean = self.with_context({"allowed_company_ids": self.env.companies.ids, "_swol_upload": _UPLOAD,
                                   "image_no_postprocess": True})
        records = super(Evidence, clean).create(batch).with_env(self.env)
        for e in records:
            e._parent().message_post(body=_("Evidence added %(file)s (%(digest)s)", file=e.name, digest=e.digest))
        return records

    def write(self, vals):
        raise AccessError(_("Evidence is append-only. Add a separate supporting document."))

    def _verify(self):
        if not self:
            raise ValidationError(_("Attach supporting evidence before submission."))
        self.check_access("read")
        self.invalidate_recordset(["document"])
        for e in self:
            if not e.document or hashlib.sha256(e.document.content).hexdigest() != e.digest:
                raise ValidationError(_("Missing or changed evidence: %s", e.name))


class MeasurementEvidence(models.Model):
    _name = _OWNER
    _inherit = "gt.swol.upload"
    _description = "Measurement Evidence"
    _inputs = {"line_id", "document"}

    line_id = fields.Many2one("gt.swol.certificate.line", required=True, index=True, check_company=True, ondelete="restrict")
    company_id = fields.Many2one(related="line_id.company_id", store=True, index=True)
    state = fields.Selection(related="line_id.state", store=True, index=True)

    def _authorize(self, vals):
        line = self.env["gt.swol.certificate.line"].browse(vals.get("line_id"))
        line.check_access("read")
        line.certificate_id._guard(["draft"])

    def _parent(self):
        return self.line_id.certificate_id


class ClaimEvidence(models.Model):
    _name = _CLAIM
    _inherit = "gt.swol.upload"
    _description = "Claim evidence"
    _inputs = {"claim_id", "document"}

    claim_id = fields.Many2one("gt.swol.claim", required=True, index=True, check_company=True, ondelete="restrict")
    company_id = fields.Many2one(related="claim_id.company_id", store=True, index=True)

    def _authorize(self, vals):
        self.env["gt.swol.claim"].browse(vals.get("claim_id"))._guard("draft", "accountant")

    def _parent(self):
        return self.claim_id


class Attachment(models.Model):
    _inherit = "ir.attachment"

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("res_model", self.env.context.get("default_res_model")) in _OWNERS:
                if self.env.context.get("_swol_upload") is not _UPLOAD or vals.get("res_field") != "document":
                    raise AccessError(_("Upload through the protected evidence field."))
                owner = self.env[vals["res_model"]].browse(vals["res_id"])
                vals.update(company_id=owner.company_id.id, public=False, access_token=False, name=owner.name)
        records = super().create(vals_list)
        if self.env.context.get("_swol_upload") is _UPLOAD:
            for a in records:
                if a.mimetype not in {"application/pdf", "image/png", "image/jpeg", "text/plain", "text/csv",
                                      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}:
                    raise ValidationError(_("Use PDF, PNG, JPEG, plain text, CSV or XLSX evidence."))
        return records

    def _guard_evidence(self):
        if any(a.res_model in _OWNERS for a in self.sudo()):
            raise AccessError(_("Managed evidence cannot be changed, shared or reassigned."))

    def write(self, vals):
        if vals.get("res_model") in _OWNERS:
            raise AccessError(_("Attachment reassignment is forbidden."))
        self._guard_evidence()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _retain_evidence(self):
        self._guard_evidence()

    def _get_raw_access_token(self):
        self._guard_evidence()
        return super()._get_raw_access_token()
