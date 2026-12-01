from odoo import http
from odoo.http import request

from ..models.survey_user_input import _CODE_ALPHABET


class CertificateVerify(http.Controller):
    """Public verification of a certificate number.

    The page is the counterpart of the number printed on the PDF: whoever
    holds a number can confirm the certificate is genuine. It shows the
    holder's name (never an email address), the course, the completion date
    and the issuing company, nothing else - and answers the same way for a
    wrong number and for a malformed one, so it confirms numbers without
    helping to guess them (the number space, 25^12, makes guessing
    pointless anyway).

    Without a number, /certificat and /certificate show a form to type the
    number in, for whoever holds the paper document rather than its QR code;
    /certifications, the address people guess, leads to that form.
    """

    @http.route(
        ["/certificat/<string:code>", "/certificate/<string:code>"],
        type="http", auth="public", methods=["GET"], website=False,
    )
    def verify(self, code, **kwargs):
        # The whole page follows the language of the route: the static
        # terms through the request context, the computed values (date,
        # course title) through _bf_certificate_values(lang=...).
        lang = self._page_lang()
        request.update_context(lang=lang)
        env = request.env
        normalized = env["survey.user_input"]._bf_normalize_certificate_code(code)
        user_input = env["survey.user_input"].sudo().search(
            [("bf_certificate_code", "=", normalized),
             ("scoring_success", "=", True),
             ("test_entry", "=", False)],
            limit=1,
        ) if normalized else env["survey.user_input"].sudo()

        if not user_input:
            return self._respond(self._not_found_values(lang), status=404)

        values = {
            "found": True,
            "page_title": env._("Certificate verification"),
            "lang_short": lang.split("_")[0],
            "form_action": self._form_path(),
            "v": user_input._bf_certificate_values(lang=lang),
        }
        return self._respond(values)

    @http.route(
        ["/certificat", "/certificate"],
        type="http", auth="public", methods=["GET"], website=False,
    )
    def lookup(self, code=None, **kwargs):
        """The form, and where it sends: a typed number goes to its
        verification page, so the address that answers is the same one the
        QR code opens and the result can be shared as is."""
        lang = self._page_lang()
        request.update_context(lang=lang)
        env = request.env
        if not any(c.isalnum() for c in (code or "")):
            # first visit, or a submission with nothing to read in it (empty,
            # spaces, dashes, invisible characters): the form, nothing else
            return self._respond({
                "found": False,
                "lookup": True,
                "page_title": env._("Verify a certificate"),
                "lang_short": lang.split("_")[0],
                "form_action": self._form_path(),
            })
        normalized = env["survey.user_input"]._bf_normalize_certificate_code(code)
        # Only a number written in the certificate alphabet can exist; any
        # other answers here, exactly as the verification page would answer
        # it, without building an address out of what was typed.
        if normalized and all(c in _CODE_ALPHABET for c in normalized):
            response = request.redirect(
                "%s/%s" % (self._form_path(), normalized), code=303, local=True)
            response.headers["Cache-Control"] = "no-store"
            return response
        return self._respond(self._not_found_values(lang), status=404)

    @http.route(
        ["/certifications"],
        type="http", auth="public", methods=["GET"], website=False,
    )
    def lookup_alias(self, **kwargs):
        """The address people guess. It names no language, so the browser's
        preference picks the form's; a number passed along is kept."""
        wanted = self._browser_word() or self._page_lang(default=True)[:2]
        path = "/certificat" if wanted == "fr" else "/certificate"
        code = (kwargs.get("code") or "").strip()
        if code:
            normalized = request.env["survey.user_input"]._bf_normalize_certificate_code(code)
            if normalized and all(c in _CODE_ALPHABET for c in normalized):
                path = "%s/%s" % (path, normalized)
        response = request.redirect(path, code=302, local=True)
        response.headers["Cache-Control"] = "no-store"
        return response

    # ------------------------------------------------------------------

    def _not_found_values(self, lang):
        return {
            "found": False,
            "lookup": False,
            "page_title": request.env._("Certificate verification"),
            "lang_short": lang.split("_")[0],
            "form_action": self._form_path(),
        }

    def _respond(self, values, status=200):
        response = request.render(
            "bf_survey_certificate.certificate_verify_page", values,
            status=status,
        )
        # The answer names a person: no shared or disk cache may keep it.
        response.headers["Cache-Control"] = "no-store"
        return response

    def _browser_word(self):
        """"fr" or "en", whichever the browser ranks first, else None.
        Not werkzeug's best_match: it prefers an exact tag, so "en-GB,
        fr;q=0.5" would pick French over the reader's first choice. A
        language given a quality of 0 is one the browser refuses: skipped."""
        for value, quality in request.httprequest.accept_languages or []:
            if quality <= 0:
                continue
            primary = value.replace("_", "-").split("-")[0].lower()
            if primary in ("fr", "en"):
                return primary
        return None

    def _route_word(self):
        """The first segment of the path: "certificat", "certificate" or
        "certifications". Compared whole - "/certificate" starts with
        "/certificat"."""
        return request.httprequest.path.strip("/").split("/")[0]

    def _form_path(self):
        return "/certificat" if self._route_word() == "certificat" else "/certificate"

    def _page_lang(self, default=False):
        """/certificat answers in French, /certificate in English, each
        falling back to whatever matching language the database has, then to
        the first installed one. The page addresses the holder of a paper
        document: the URL is the only language hint there is.

        `default` skips the route and returns the default language: the
        current website's when the website module is installed, else the
        company's if it is installed, and only then the first installed
        language (get_installed() sorts by name, not by preference)."""
        installed = [code for code, _name in request.env["res.lang"].sudo().get_installed()]
        if default:
            return self._default_lang(installed)
        wanted = "fr" if self._route_word() == "certificat" else "en"
        preferred = {"fr": ["fr_CA", "fr_FR"], "en": ["en_US", "en_CA", "en_GB"]}[wanted]
        for lang in preferred:
            if lang in installed:
                return lang
        for lang in installed:
            if lang.startswith(wanted):
                return lang
        return installed[0] if installed else "en_US"

    def _default_lang(self, installed):
        if "website" in request.env:
            website = request.env["website"].sudo().get_current_website()
            if website.default_lang_id.code in installed:
                return website.default_lang_id.code
        company_lang = request.env.company.partner_id.lang
        if company_lang in installed:
            return company_lang
        return installed[0] if installed else "en_US"
