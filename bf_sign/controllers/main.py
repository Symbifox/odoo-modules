import base64
import hmac
import io
import logging
import threading
import time
from collections import defaultdict

from odoo import _, http
from odoo.exceptions import UserError
from odoo.http import Controller, request, route

from ..models.bf_sign_field import VALUE_TYPES
from . import i18n

_logger = logging.getLogger(__name__)

# Anti-brute-force on token validation (per client IP), mirrors bf_appointment.
_token_fail_lock = threading.Lock()
_token_fail_data = defaultdict(list)
_TOKEN_FAIL_MAX = 10
_TOKEN_FAIL_WINDOW = 300  # seconds


def _client_ip():
    """Best-effort client IP for rate limiting — socket peer only.

    proxy_mode = True is set in this deployment, so ProxyFix has already put the
    real client in ``remote_addr``. Parsing X-Forwarded-For / X-Real-IP ourselves
    would trust an attacker-controlled header and let a client rotate its
    rate-limit bucket per request. Mirrors bf_meeting.
    """
    try:
        return request.httprequest.remote_addr or "unknown"
    except Exception:
        return "unknown"


def _user_agent():
    try:
        return request.httprequest.headers.get("User-Agent", "")[:512]
    except Exception:
        return ""


def _check_token_rate_limit():
    ip = _client_ip()
    now = time.monotonic()
    with _token_fail_lock:
        attempts = _token_fail_data[ip]
        cutoff = now - _TOKEN_FAIL_WINDOW
        _token_fail_data[ip] = [t for t in attempts if t > cutoff]
        return len(_token_fail_data[ip]) < _TOKEN_FAIL_MAX


def _record_token_failure():
    ip = _client_ip()
    now = time.monotonic()
    with _token_fail_lock:
        _token_fail_data[ip].append(now)


class BfSignController(Controller):

    # ── Langue des pages publiques ─────────────────────────────────────────────
    def _page_lang(self, signer=None):
        """Choix explicite (?lang=), puis fiche du signataire, puis navigateur."""
        partner_lang = signer.partner_id.lang if signer and signer.partner_id else None
        try:
            requested = request.params.get("lang")
            accept = request.httprequest.headers.get("Accept-Language")
        except Exception:  # noqa: BLE001
            requested = accept = None
        return i18n.pick(requested=requested, partner_lang=partner_lang, accept=accept)

    def _lang_ctx(self, lang):
        return {"page_lang": lang, "L": i18n.strings(lang), "i18n_js": i18n.js_payload(lang)}

    @staticmethod
    def _with_lang(url, lang):
        return "%s?lang=%s" % (url, lang)

    def _submit_steps(self, req_sudo, signer, has_fields, L):
        """Étapes que le serveur exécutera vraiment à l'envoi de CE signataire.

        Même ordre que ``register_signer_signature`` puis ``_post_sign_progress``
        et ``_finalize`` : la page les montre, elle ne les invente pas.
        """
        steps = [L["step_check"],
                 L["step_record_fields"] if has_fields else L["step_record"],
                 L["step_trail"]]
        others = req_sudo.signer_ids.filtered(lambda s: s != signer and s.state != "signed")
        if not others:
            # Même condition que `_finalize` : sans pavé ni QR, rien n'est apposé.
            if req_sudo.field_ids or req_sudo.verify_qr:
                steps.append(L["step_stamp"])
            if req_sudo._tsa_enabled():
                steps.append(L["step_tsa"])
            steps.append(L["step_cert"])
            if req_sudo._seal_enabled():
                steps.append(L["step_seal"])
            steps.append(L["step_send"])
        elif req_sudo.signing_order == "sequential":
            steps.append(L["step_next"])
        return steps

    def _sign_page_ctx(self, req_sudo, signer, access_token, **extra):
        """Shared render context for the public signing page.

        Computes the reading-order field list and the {field_id: number} map so
        the placement markers on the document and the inputs below share the
        same clear identifier.
        """
        overlay_fields = signer._overlay_fields()
        field_numbers = {f.id: i + 1 for i, f in enumerate(overlay_fields)}
        # 🔴 La page MONTRÉE au signataire doit être celle où la marque tombera.
        # Le gabarit lisait `of.page` en direct : un pavé ancré « dernière page »
        # s'affichait sur son numéro d'origine (9) alors que le scellement le
        # posait sur la dernière (12). Le signataire signait à un endroit et la
        # marque apparaissait ailleurs. Mesuré au parcours réel du 2026-09-22.
        nb_pages = req_sudo._document_page_count()
        field_pages = {f.id: f.effective_page(nb_pages) for f in overlay_fields}
        # Pre-compute the marker numbers per pad type in Python (QWeb does not
        # reliably evaluate list comprehensions inside t-value on the website
        # render path).
        sig_nums = ", ".join(str(field_numbers[f.id]) for f in overlay_fields
                             if f.field_type == "signature")
        ini_nums = ", ".join(str(field_numbers[f.id]) for f in overlay_fields
                             if f.field_type == "initials")
        ctx = {
            "req": req_sudo, "signer": signer, "access_token": access_token,
            "need_initials": signer.has_initials,
            "overlay_fields": overlay_fields, "field_numbers": field_numbers,
            "field_pages": field_pages,
            "sig_nums": sig_nums, "ini_nums": ini_nums,
            "default_initials": signer._default_initials(),
            # Kept in sync with the model so a new pad type does not need a
            # matching edit in the QWeb template.
            "value_types": tuple(sorted(VALUE_TYPES)),
            # Surfaced as maxlength: the server rejects anything longer, and
            # today it does so only at submit — after the signer has drawn
            # their signature and pressed Sign.
            "max_field_chars": int(request.env["ir.config_parameter"].sudo().get_param(
                "bf_sign.max_field_chars", "200") or 200),
        }
        lang = self._page_lang(signer)
        ctx.update(self._lang_ctx(lang))
        has_fields = any(f.field_type in VALUE_TYPES and f.fill_mode == "signer"
                         for f in overlay_fields)
        base = "/sign/%s/%s" % (req_sudo.id, access_token)
        ctx.update({
            "submit_steps": self._submit_steps(req_sudo, signer, has_fields, ctx["L"]),
            "preview_url": self._with_lang(base + "/preview", lang),
            "switch_url": self._with_lang(base, ctx["L"]["lang_other_code"]),
            # Clé du brouillon gardé dans l'onglet (champs texte seulement) : ni
            # jeton ni courriel, rien qui ouvre la demande à qui la lirait.
            "store_key": "bf_sign:%s:%s" % (req_sudo.id, signer.id),
            # Étiquettes et valeurs automatiques dans la langue de la page. Ce que
            # l'expéditeur a écrit (une légende propre au pavé) reste tel quel.
            "marker_labels": {
                f.id: (f.value_text if (f.fill_mode != "fixed" and f.value_text)
                       else ctx["L"]["types"].get(f.field_type) or f._marker_label())
                for f in overlay_fields},
            "auto_texts": {
                f.id: (ctx["L"]["auto_date"] if f.field_type == "date" else f._auto_placeholder())
                for f in overlay_fields if f.fill_mode == "auto"},
        })
        ctx.update(extra)
        return ctx

    def _resolve_signer(self, request_id, access_token):
        """Validate token → return (request_sudo, signer_sudo) or (False, False)."""
        if not access_token:
            return False, False
        if not _check_token_rate_limit():
            _logger.warning("bf_sign: token rate limit exceeded for IP %s", _client_ip())
            return False, False
        signer = request.env["bf.sign.signer"].sudo().search(
            [("request_id", "=", int(request_id))], limit=0)
        match = signer.filtered(
            lambda s: s.access_token and hmac.compare_digest(s.access_token, access_token))
        if not match:
            _record_token_failure()
            return False, False
        match = match[0]
        return match.request_id, match

    # ── Public verification (QR target) ───────────────────────────────────────
    @route("/sign/verify/<int:request_id>/<verify_token>", type="http", auth="public",
           methods=["GET"], csrf=False)
    def verify_page(self, request_id, verify_token, **kw):
        """Read-only proof page: does this document really come from here?

        Reachable by anyone holding the signed PDF, since the token is printed
        on it. It therefore states what a holder can already see (reference,
        date, signer NAMES) plus what they cannot check on their own (the
        recomputed integrity results), and nothing else — no email address, and
        never the document itself.
        """
        if not _check_token_rate_limit():
            return request.render("bf_sign.verify_unknown", self._lang_ctx(self._page_lang()))
        candidate = request.env["bf.sign.request"].sudo().browse(request_id).exists()
        # Constant-time comparison, like _resolve_signer: an equality search on
        # an indexed token column answers in a time that depends on the value.
        if (not verify_token or not candidate or not candidate.verify_token
                or not hmac.compare_digest(candidate.verify_token, verify_token)):
            _record_token_failure()
            return request.render("bf_sign.verify_unknown", self._lang_ctx(self._page_lang()))
        match = candidate
        checks = match._verify_integrity() if match.state == "signed" else {}
        # Formatted here rather than in QWeb: no other template in this module
        # relies on `format_datetime` being in the render context, and a public
        # page is a poor place to discover that it is not.
        signed_on_label = (
            match.signed_on.strftime("%Y-%m-%d %H:%M UTC") if match.signed_on else "")
        # Heure de chaque signature, en UTC puis à l'heure locale nommée : elles
        # figurent déjà sur le certificat que le détenteur a en main. Pour un
        # certificat d'avant 18.0.3.29.0, ce sont les seules justes.
        signer_times = {
            s.id: match._cert_time_parts(s.signed_on)
            for s in match.signer_ids if s.state == "signed" and s.signed_on}
        tsa_time = match._cert_time_parts(match.tsa_gentime) if match.tsa_gentime else None
        lang = self._page_lang()
        return request.render("bf_sign.verify_page", {
            **self._lang_ctx(lang),
            "vjs": i18n.js_payload(lang, "vjs"),
            "req": match,
            "checks": checks,
            "signed_on_label": signed_on_label,
            "signer_times": signer_times,
            "tsa_time": tsa_time,
            "genuine": bool(checks) and checks.get("chain_ok") and checks.get("content_ok")
            and checks.get("seal_ok") is not False and checks.get("tsa_ok") is not False,
        })

    # ── Sign page ─────────────────────────────────────────────────────────────
    @route("/sign/<int:request_id>/<access_token>", type="http", auth="public",
           methods=["GET"], csrf=False)
    def sign_page(self, request_id, access_token, **kw):
        req_sudo, signer = self._resolve_signer(request_id, access_token)
        if not signer:
            return request.not_found()
        lang = self._page_lang(signer)
        if signer.state == "signed":
            return request.redirect(self._with_lang(
                "/sign/%s/%s/done" % (request_id, access_token), lang))
        if req_sudo.state in ("cancelled", "expired", "refused"):
            return request.render("bf_sign.sign_unavailable",
                                  dict(self._lang_ctx(lang), req=req_sudo))
        if not req_sudo._signer_can_sign(signer):
            # Sequential: not this signer's turn yet.
            return request.render("bf_sign.sign_waiting",
                                  dict(self._lang_ctx(lang), req=req_sudo, signer=signer))
        if signer._otp_required():
            # Identity check: send a code on first arrival, then ask for it.
            if not signer.otp_sent_at:
                signer._otp_send()
            return request.render(
                "bf_sign.sign_otp", self._otp_ctx(req_sudo, signer, access_token))
        try:
            req_sudo.register_signer_view(signer, ip=_client_ip(), user_agent=_user_agent())
        except Exception as exc:  # noqa: BLE001
            _logger.warning("bf_sign: register_signer_view failed: %s", exc)
        return request.render(
            "bf_sign.sign_page",
            self._sign_page_ctx(req_sudo, signer, access_token))

    # ── Email OTP identity step ────────────────────────────────────────────────
    def _otp_ctx(self, req_sudo, signer, access_token, error=None):
        email = signer.email or ""
        masked = email
        if "@" in email:
            local, _sep, domain = email.partition("@")
            masked = ((local[0] + "***") if local else "***") + "@" + domain
        lang = self._page_lang(signer)
        return {
            **self._lang_ctx(lang),
            "req": req_sudo, "signer": signer, "access_token": access_token,
            "masked_email": masked, "error": error,
            "verify_url": self._with_lang(
                "/sign/%s/%s/otp/verify" % (req_sudo.id, access_token), lang),
            "resend_url": self._with_lang(
                "/sign/%s/%s/otp/resend" % (req_sudo.id, access_token), lang),
            "switch_url": self._with_lang(
                "/sign/%s/%s" % (req_sudo.id, access_token), i18n.strings(lang)["lang_other_code"]),
        }

    @route("/sign/<int:request_id>/<access_token>/otp/verify", type="http",
           auth="public", methods=["POST"], csrf=False)
    def sign_otp_verify(self, request_id, access_token, **post):
        req_sudo, signer = self._resolve_signer(request_id, access_token)
        if not signer:
            return request.not_found()
        if not signer._otp_required():
            return request.redirect(self._with_lang("/sign/%s/%s" % (request_id, access_token), self._page_lang(signer)))
        if signer._otp_verify(post.get("code")):
            request.env["bf.sign.log"].sudo()._append(
                req_sudo, "otp_verified", actor=signer.email, ip_address=_client_ip(),
                user_agent=_user_agent(), identity_method="email_otp",
                note=_("Signataire : %s") % signer.name)
            return request.redirect(self._with_lang("/sign/%s/%s" % (request_id, access_token), self._page_lang(signer)))
        return request.render(
            "bf_sign.sign_otp", self._otp_ctx(req_sudo, signer, access_token, error=True))

    @route("/sign/<int:request_id>/<access_token>/otp/resend", type="http",
           auth="public", methods=["POST"], csrf=False)
    def sign_otp_resend(self, request_id, access_token, **post):
        req_sudo, signer = self._resolve_signer(request_id, access_token)
        if not signer:
            return request.not_found()
        if signer._otp_required():
            signer._otp_send()
        return request.redirect(self._with_lang("/sign/%s/%s" % (request_id, access_token), self._page_lang(signer)))

    # ── Serve the document inline (original, plus marks already settled) ───────
    @route("/sign/<int:request_id>/<access_token>/document", type="http",
           auth="public", methods=["GET"], csrf=False)
    def sign_document(self, request_id, access_token, **kw):
        req_sudo, signer = self._resolve_signer(request_id, access_token)
        if not signer or not req_sudo.document_file:
            return request.not_found()
        # Une demande annulée, expirée ou refusée ne sert plus le
        # document. Une demande complétée le garde : le signataire le relit
        # (et télécharge l'exemplaire signé par /download).
        if req_sudo.state in ("cancelled", "expired", "refused"):
            return request.not_found()
        if signer._otp_required():
            return request.not_found()
        # Avec ce que les signataires précédents ont déjà apposé.
        pdf = req_sudo._signing_preview(signer)
        filename = req_sudo.document_filename or "document.pdf"
        return request.make_response(pdf, headers=[
            ("Content-Type", "application/pdf"),
            # Construit à la demande et changeant à chaque signature : jamais
            # repris d'un cache, ni du navigateur ni d'un mandataire.
            ("Cache-Control", "no-store"),
            ("Content-Disposition", http.content_disposition(filename).replace(
                "attachment", "inline")),
            ("Content-Length", len(pdf))])

    # ── Copie de consultation à télécharger (filigranée) ───────────────────────
    @route("/sign/<int:request_id>/<access_token>/preview", type="http",
           auth="public", methods=["GET"], csrf=False)
    def sign_preview_download(self, request_id, access_token, **kw):
        """Le document tel que le signataire le relit, marqué « Non valide pour
        signature » sur chaque page : on le lit ou l'imprime au calme, on ne le
        fait pas passer pour un exemplaire signé.

        Mêmes portes que /document.
        """
        req_sudo, signer = self._resolve_signer(request_id, access_token)
        if not signer or not req_sudo.document_file:
            return request.not_found()
        if req_sudo.state in ("cancelled", "expired", "refused"):
            return request.not_found()
        if signer._otp_required():
            return request.not_found()
        L = i18n.strings(self._page_lang(signer))
        pdf = req_sudo._watermark_pdf(
            req_sudo._signing_preview(signer), L["wm_main"], L["wm_band"])
        stem = (req_sudo.document_filename or "document.pdf").rsplit(".", 1)[0]
        filename = "%s - %s.pdf" % (stem, L["wm_suffix"])
        return request.make_response(pdf, headers=[
            ("Content-Type", "application/pdf"),
            ("Cache-Control", "no-store"),
            ("Content-Disposition", http.content_disposition(filename)),
            ("Content-Length", len(pdf))])

    # ── Submit the signature ───────────────────────────────────────────────────
    @route("/sign/<int:request_id>/<access_token>/submit", type="http",
           auth="public", methods=["POST"], csrf=False)
    def sign_submit(self, request_id, access_token, **post):
        req_sudo, signer = self._resolve_signer(request_id, access_token)
        if not signer:
            return request.not_found()
        if signer.state == "signed":
            return request.redirect(self._with_lang("/sign/%s/%s/done" % (request_id, access_token), self._page_lang(signer)))
        if signer._otp_required():
            return request.redirect(self._with_lang("/sign/%s/%s" % (request_id, access_token), self._page_lang(signer)))

        consent = post.get("consent") in ("on", "true", "1", "yes")
        sig_b64 = self._strip_data_url(post.get("signature", ""))
        ini_b64 = self._strip_data_url(post.get("initials", ""))
        field_values = {k[len("field_"):]: v for k, v in post.items()
                        if k.startswith("field_")}

        if not sig_b64 or not consent:
            return request.render(
                "bf_sign.sign_page",
                self._sign_page_ctx(req_sudo, signer, access_token, error=True))
        # Une image sans un seul pixel visible n'est pas une signature : la page
        # ne le laisse pas partir, le serveur ne s'y fie pas pour autant. Le
        # paraphe, de même, n'était exigé que par le navigateur.
        L = i18n.strings(self._page_lang(signer))
        max_b64 = req_sudo._max_signature_bytes() // 3 * 4 + 8
        problem = None
        if self._png_blank(sig_b64, max_b64):
            problem = L["err_blank_sig"]
        elif signer.has_initials and (not ini_b64 or self._png_blank(ini_b64, max_b64)):
            problem = L["err_blank_ini"]
        if problem:
            return request.render(
                "bf_sign.sign_page",
                self._sign_page_ctx(req_sudo, signer, access_token,
                                    error=True, error_message=problem))
        try:
            req_sudo.register_signer_signature(
                signer, sig_b64, ini_b64, consent,
                ip=_client_ip(), user_agent=_user_agent(), field_values=field_values)
        except UserError as exc:
            # Expected validation errors: surface their (safe) message.
            return request.render(
                "bf_sign.sign_page",
                self._sign_page_ctx(req_sudo, signer, access_token,
                                    error=True, error_message=str(exc)))
        except Exception:  # noqa: BLE001
            # Unexpected error: log internally, show a generic message (no detail leak).
            _logger.exception("bf_sign: signature failed for %s", req_sudo.name)
            return request.render(
                "bf_sign.sign_page",
                self._sign_page_ctx(req_sudo, signer, access_token, error=True))
        return request.redirect(self._with_lang("/sign/%s/%s/done" % (request_id, access_token), self._page_lang(signer)))

    # ── Refuse to sign ─────────────────────────────────────────────────────────
    @route("/sign/<int:request_id>/<access_token>/refuse", type="http",
           auth="public", methods=["POST"], csrf=False)
    def sign_refuse(self, request_id, access_token, **post):
        req_sudo, signer = self._resolve_signer(request_id, access_token)
        if not signer:
            return request.not_found()
        if signer.state == "signed":
            return request.redirect(self._with_lang("/sign/%s/%s/done" % (request_id, access_token), self._page_lang(signer)))
        # Refuser annule la demande entière — mêmes portes que signer
        # (état, code courriel, ordre de signature). Sans elles, un lien
        # transféré suffisait à tout refuser.
        if req_sudo.state in ("cancelled", "expired", "refused"):
            return request.render("bf_sign.sign_unavailable",
                                  dict(self._lang_ctx(self._page_lang(signer)), req=req_sudo))
        if signer._otp_required():
            return request.redirect(self._with_lang("/sign/%s/%s" % (request_id, access_token), self._page_lang(signer)))
        if not req_sudo._signer_can_sign(signer):
            return request.render("bf_sign.sign_waiting", dict(
                self._lang_ctx(self._page_lang(signer)), req=req_sudo, signer=signer))
        reason = (post.get("reason") or "").strip()[:1000]
        try:
            req_sudo.register_signer_refusal(
                signer, reason=reason, ip=_client_ip(), user_agent=_user_agent())
        except Exception as exc:  # noqa: BLE001
            _logger.warning("bf_sign: refusal failed for %s: %s", req_sudo.name, exc)
        return request.render("bf_sign.sign_refused", dict(
            self._lang_ctx(self._page_lang(signer)), req=req_sudo, signer=signer))

    @staticmethod
    def _png_blank(b64, max_b64):
        """Vrai si l'image n'est pas une signature : aucun pixel visible, ou des
        dimensions qu'aucun pad n'atteint (le plus grand fait environ 2 600 × 540
        à une densité de 3). Décodée en mémoire, une image géante coûterait
        des centaines de Mo pour un envoi de quelques Ko.

        Une image illisible ou trop lourde rend Faux : `_validate_signature_png`
        la refuse ensuite avec le bon motif.
        """
        if len(b64) > max_b64:
            return False
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(base64.b64decode(b64, validate=True)))
            if img.width * img.height > 4_000_000:
                return True
            if img.mode in ("RGBA", "LA"):
                return img.getchannel("A").getbbox() is None
            return img.convert("RGBA").getchannel("A").getbbox() is None
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _strip_data_url(value):
        if value and "," in value:
            return value.split(",", 1)[1]
        return value or ""

    # ── Confirmation page ──────────────────────────────────────────────────────
    @route("/sign/<int:request_id>/<access_token>/done", type="http",
           auth="public", methods=["GET"], csrf=False)
    def sign_done(self, request_id, access_token, **kw):
        req_sudo, signer = self._resolve_signer(request_id, access_token)
        if not signer:
            return request.not_found()
        lang = self._page_lang(signer)
        L = i18n.strings(lang)
        before, _sep, after = L["done_thanks"].partition("{when}")
        return request.render("bf_sign.sign_done", {
            **self._lang_ctx(lang),
            "req": req_sudo, "signer": signer, "access_token": access_token,
            # UTC à la seconde : le navigateur l'affiche à l'heure locale du
            # signataire, et le texte UTC reste en repli sans script.
            "signed_on_iso": signer.signed_on and (
                signer.signed_on.strftime("%Y-%m-%dT%H:%M:%SZ")) or "",
            "signed_on_utc": signer.signed_on and (
                signer.signed_on.strftime("%Y-%m-%d %H:%M UTC")) or "",
            "download_url": self._with_lang(
                "/sign/%s/%s/download" % (req_sudo.id, access_token), lang),
            "switch_url": self._with_lang(
                "/sign/%s/%s/done" % (req_sudo.id, access_token), L["lang_other_code"]),
            "store_key": "bf_sign:%s:%s" % (req_sudo.id, signer.id),
            "thanks_before": before.replace("{name}", signer.name or ""),
            "thanks_after": after.replace("{name}", signer.name or ""),
            "waiting_text": L["done_waiting"].format(
                signed=req_sudo.signed_count, total=req_sudo.signer_count),
        })

    # ── Download the signed bundle (only once fully signed) ────────────────────
    @route("/sign/<int:request_id>/<access_token>/download", type="http",
           auth="public", methods=["GET"], csrf=False)
    def sign_download(self, request_id, access_token, **kw):
        req_sudo, signer = self._resolve_signer(request_id, access_token)
        if not signer or req_sudo.state != "signed" or not req_sudo.signed_attachment_id:
            return request.not_found()
        att = req_sudo.signed_attachment_id
        pdf = base64.b64decode(att.datas)
        try:
            req_sudo.env["bf.sign.log"]._append(
                req_sudo, "downloaded", actor=signer.email,
                ip_address=_client_ip(), user_agent=_user_agent(),
                identity_method="email_link_token")
        except Exception:  # noqa: BLE001
            pass
        return request.make_response(pdf, headers=[
            ("Content-Type", "application/pdf"),
            ("Content-Disposition", http.content_disposition(att.name)),
            ("Content-Length", len(pdf))])
