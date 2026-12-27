from odoo import http
from odoo.exceptions import AccessError, MissingError
from odoo.http import request

from odoo.addons.bf_document_portal.controllers.portal import DocumentPortal


class DocumentPortalProtection(DocumentPortal):
    def _bf_doc_locked(self, distribution):
        """True when the distribution's document follows a protected mandate
        and the reader is not an internal user."""
        if request.env.user._is_internal():
            return False
        Protection = request.env["bf.document.protection"].sudo()
        records = Protection._bf_distribution_records(distribution)
        return any(Protection._mandate_of(r).bf_doc_protected for r in records)

    def _body_sections(self, dist):
        """The body written in Odoo of a protected mandate's document is not
        shown on the page: its text would be read in clear next to the locked
        PDF. The PDF, locked, is the way to read it."""
        if self._bf_doc_locked(dist):
            return []
        return super()._body_sections(dist)

    @http.route()
    def portal_document_detail(self, dist_id, access_token=None, **kw):
        response = super().portal_document_detail(
            dist_id, access_token=access_token, **kw
        )
        qcontext = getattr(response, "qcontext", None)
        if qcontext is not None and qcontext.get("page_name") == "document":
            try:
                distribution = self._dist_access(dist_id, access_token)
            except (AccessError, MissingError):
                return response
            qcontext["bf_doc_locked"] = self._bf_doc_locked(distribution)
        return response

    @http.route()
    def portal_document_file(self, dist_id, access_token=None, **kw):
        """The document of a distribution of a protected mandate, served to
        someone who is not an internal user: a PDF leaves locked; anything
        else as it is, noted once on the distribution."""
        response = super().portal_document_file(
            dist_id, access_token=access_token, **kw
        )
        if response.status_code != 200 or request.env.user._is_internal():
            return response
        try:
            distribution = self._dist_access(dist_id, access_token)
        except (AccessError, MissingError):
            return request.redirect("/my")
        Protection = request.env["bf.document.protection"].sudo()
        records = Protection._bf_distribution_records(distribution)
        if not any(Protection._mandate_of(r).bf_doc_protected for r in records):
            return response
        document = distribution.sudo().document_id
        attachment = distribution.sudo().version_id.attachment_id
        # The same choice as the route above: the body of the SERVED version.
        from_body = bool(self._corps_servi(distribution))
        if from_body:
            name, attachment = (
                "%s.pdf" % (document.code or document.name or "document"),
                None,
            )
        else:
            name = attachment.name or ""
        data = response.get_data()
        # Unreadable, or two mandates: raises, and nothing is served.
        state, content = Protection._bf_portal_protect(
            records, lambda: data, name, response.mimetype or ""
        )
        if state in ("not_pdf", "signed"):
            Protection._bf_portal_note(distribution, attachment, state, name)
        elif state == "protected":
            response.set_data(content)
            response.mimetype = "application/pdf"
        return response
