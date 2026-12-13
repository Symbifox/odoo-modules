import base64

from odoo import api, models

from odoo.addons.bf_document_protection.models.pdf_tools import lock_pdf

from .bf_document_protection import is_encrypted, sealing_state


class IrAttachment(models.Model):
    _inherit = "ir.attachment"

    @api.model_create_multi
    def create(self, vals_list):
        """While a protected request is sealed, the completion certificate
        bf_sign keeps as its own file is locked like the signed document (it
        names the document and its signers, and leaves with it). The signed
        document itself arrives locked already."""
        state = sealing_state()
        if state is not None:
            vals_list = [self._bf_doc_locked_vals(vals, state) for vals in vals_list]
        return super().create(vals_list)

    def _bf_doc_locked_vals(self, vals, state):
        if (
            vals.get("res_model") != "bf.sign.request"
            or vals.get("res_id") != state["request"]
            or vals.get("res_field")
            or vals.get("mimetype") != "application/pdf"
            or not vals.get("datas")
        ):
            return vals
        content = base64.b64decode(vals["datas"])
        if is_encrypted(content):
            return vals
        _projects, doc_type, password = state["plan"]
        locked = lock_pdf(
            self.env,
            content,
            password if doc_type.encrypt else "",
            allow_print=doc_type.allow_print,
            allow_copy=doc_type.allow_copy,
            allow_modify=doc_type.allow_modify,
        )
        return dict(vals, datas=base64.b64encode(locked))
