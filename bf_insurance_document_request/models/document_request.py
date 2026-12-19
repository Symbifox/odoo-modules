from odoo import api, fields, models


class BfDocumentRequest(models.Model):
    _inherit = "bf.document.request"

    bf_insurance_certificate_request = fields.Boolean(
        string="Certificate of insurance", readonly=True, copy=False
    )
    bf_insurance_activity_id = fields.Many2one(
        "mail.activity", string="Recording activity", readonly=True, copy=False, ondelete="set null", index="btree_not_null"
    )

    @api.model
    def _bf_insurance_document_type(self):
        doc_type = self.env.ref(
            "bf_document_request.doc_type_insurance", raise_if_not_found=False
        )
        if not doc_type or not doc_type.active:
            doc_type = self.env["bf.document.type"].search([("code", "=", "insurance")], limit=1)
        return doc_type

    @api.model
    def _bf_insurance_prepare(self, partner):
        """A draft request for a proof of insurance. Nothing is sent: the user
        reviews the request and sends it."""
        doc_type = self._bf_insurance_document_type()
        vals = {
            "partner_id": partner.id,
            "message": self.env._(
                "Please send us your up-to-date certificate of insurance, with "
                "its endorsements."
            ),
            "bf_insurance_certificate_request": True,
        }
        if doc_type:
            vals["line_ids"] = [(0, 0, {"document_type_id": doc_type.id})]
        request = self.create(vals)
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": request.id,
            "view_mode": "form",
        }

    def _submit(self, ip=None, ua=None):
        res = super()._submit(ip=ip, ua=ua)
        self._bf_insurance_after_submit()
        return res

    def _bf_insurance_after_submit(self):
        """The partner has uploaded its certificate: the requester records it."""
        for request in self.filtered("bf_insurance_certificate_request"):
            request._bf_insurance_schedule_record()

    def _bf_insurance_schedule_record(self):
        """Runs in the public upload, as the superuser: who records the
        certificate is the requester, else an insurance administrator."""
        self.ensure_one()
        if self.bf_insurance_activity_id.exists():
            return
        company = self.company_id or self.env.company
        user = company._bf_insurance_reminder_user(self.user_id)
        if user and not user.has_group("bf_securetransfer.group_securetransfer_user"):
            # The fallback must be able to open the request it is sent to.
            admins = self.env.ref("bf_insurance.group_bf_insurance_manager").sudo().users
            user = admins.filtered(
                lambda u: u.has_group("bf_securetransfer.group_securetransfer_user")
                and u.active
                and not u._is_superuser()
                and company in u.company_ids
            )[:1]
        if not user:
            return
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        lang = user.lang or self.env.lang
        loc = self.sudo().with_context(lang=lang)
        activity = loc.activity_schedule(
            activity_type_id=todo.id if todo else False,
            date_deadline=fields.Date.context_today(loc),
            summary=loc.env._(
                "Record the certificate of insurance of %s", self.partner_id.display_name
            ),
            note=loc.env._(
                "Check it against what you require (limits, endorsements, "
                "dates) and record it under Insurance > Certificates received."
            ),
            user_id=user.id,
        )
        self.sudo().bf_insurance_activity_id = activity

    def _bf_insurance_close_record(self):
        """The certificate is recorded: the activity is done."""
        for request in self:
            act = request.bf_insurance_activity_id.exists()
            if not act:
                continue
            if self.env.user.partner_id.email:
                act.sudo().action_feedback(feedback=self.env._("Certificate recorded."))
            else:
                act.sudo().unlink()
