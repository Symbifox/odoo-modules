import base64
import binascii
import hashlib
import io
import logging
import math
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

import babel.dates
import pytz
from markupsafe import Markup, escape

from odoo import SUPERUSER_ID, api, fields, models, _
from odoo.exceptions import AccessError, UserError
from odoo.tools import email_normalize, email_split
from odoo.tools.pdf import merge_pdf

from .bf_sign_field import VALUE_TYPES
from .mail_layout import dress_mail_body


def _b64_bytes(value):
    """Un Binary tel qu'un onchange le voit (str ou bytes), ramené en octets."""
    if not value:
        return b""
    return value.encode() if isinstance(value, str) else value

_logger = logging.getLogger(__name__)

CERTIFICATE_REPORT = "bf_sign.action_report_sign_certificate"
# Fuseau de l'heure locale imprimée sous l'heure UTC du certificat, quand le
# paramètre bf_sign.certificate_tz n'est pas posé (« UTC » : UTC seul).
CERT_DEFAULT_TZ = "America/Toronto"
# Alias que babel ne nomme pas (« -0400 ») : le nom court se prend sur la zone de
# référence, l'heure reste celle de l'alias (mêmes règles).
_CERT_TZ_ABBR_ALIAS = {"America/Montreal": "America/Toronto"}

# Magic header of a PNG file — the only image format the signing canvas produces.
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

# Deliberately permissive: this guards against typos on the signing page, it is
# not an address-validity oracle.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Whitespace a signer may paste inside a number (thin, non-breaking, regular).
_NUM_SPACES = (" ", " ", " ", " ")


# L'état et la preuve d'une demande ne s'écrivent que par son
# parcours. L'envoi, l'annulation et la remise en brouillon les écrivent en sudo
# après leurs propres contrôles ; la signature et le scellement passent par le
# contrôleur public (sudo), l'échéance par un cron. Hors administrateur, un
# write direct forgeait un « Signé » que /sign/verify déclarait authentique, ou
# une remise en brouillon qui gardait signatures, codes et liens.
_FLOW_FIELDS = {
    "state": "draft", "hash_original": False, "hash_signed": False,
    "hash_stamped": False, "signed_on": False, "tsa_token": False, "tsa_url": False,
    "tsa_timestamp": False, "tsa_gentime": False, "sealed": False,
    "verify_token": False, "signed_attachment_id": False,
    "certificate_attachment_id": False, "cert_times_utc": False,
}
# Ce que les signataires ont reçu : figé dès l'envoi, hors administrateur. Le
# scellement appose le document tel qu'il est au dernier signataire.
_SENT_FROZEN_FIELDS = frozenset({
    "document_file", "document_filename", "consent_text", "signing_order",
    "signature_method", "require_signer_otp", "field_template_id",
    "document_template_id", "verify_qr", "verify_qr_position", "verify_qr_pages",
    "append_certificate",
})


class BfSignRequest(models.Model):
    """A request to electronically sign a PDF (simple electronic signature).

    Supports multiple signers (parallel or sequential) and visually placed
    signature pads (``bf.sign.field``). When the last signer signs, the placed
    pads are stamped onto the document, a completion certificate is sealed to
    it, SHA-256 imprints are computed, the audit trail is chained, and an
    optional RFC 3161 trusted timestamp is obtained.
    """

    _name = "bf.sign.request"
    _description = "Demande de signature électronique"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "create_date desc, id desc"

    name = fields.Char(
        string="Référence", required=True, copy=False, readonly=True,
        default=lambda self: _("Nouvelle"), index=True,
    )
    title = fields.Char(
        string="Titre", copy=False, tracking=True,
        help="Nom convivial pour repérer le document dans la liste. "
             "La référence unique (séquence) reste inchangée.",
    )

    @api.depends("name", "title")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = (
                "%s (%s)" % (rec.title, rec.name) if rec.title else (rec.name or "")
            )

    state = fields.Selection(
        selection=[
            ("draft", "Brouillon"),
            ("sent", "Envoyée"),
            ("in_progress", "En cours"),
            ("signed", "Signée"),
            ("refused", "Refusée"),
            ("expired", "Expirée"),
            ("cancelled", "Annulée"),
        ],
        string="État", default="draft", required=True, tracking=True, copy=False,
    )
    signature_method = fields.Selection(
        selection=[
            ("native_ses", "Native — signature simple (SES)"),
        ],
        string="Méthode de signature", default="native_ses", required=True,
        help="Le module produit une signature électronique simple (SES). "
             "Un palier avancé (AES) ajouterait une valeur ici ; tant qu'il "
             "n'est pas implémenté, la sélection n'en offre pas.",
    )
    signing_order = fields.Selection(
        selection=[("parallel", "En parallèle"), ("sequential", "Séquentiel")],
        string="Ordre de signature", default="parallel", required=True,
        help="Parallèle : tous les signataires reçoivent le lien en même temps. "
             "Séquentiel : chaque signataire est invité à son tour, dans l'ordre.",
    )

    # ── Document ────────────────────────────────────────────────────────────
    document_file = fields.Binary(string="Document (PDF)", attachment=True, copy=False)
    document_filename = fields.Char(string="Nom du fichier")
    # Partir d'un modèle plutôt que d'un PDF local. Le modèle
    # apporte son document (s'il en a un et que la demande n'en a pas) et sa
    # disposition, posée une seule fois, dès que les signataires sont au
    # complet : avant, les rangs du modèle n'auraient personne à qui se donner.
    field_template_id = fields.Many2one(
        "bf.sign.field.template", string="Partir d'un modèle", copy=False,
        domain="[('company_id', 'in', [company_id, False])]",
        help="Reprend le document du modèle et, dès que ses signataires sont "
             "tous ajoutés, la disposition de ses pavés.")
    field_template_pending = fields.Boolean(copy=False)
    # Le modèle d'où vient le PDF actuel, vide s'il a été téléversé à la main.
    # C'est ce qui permet de changer de modèle sans garder le formulaire du
    # premier, sans jamais toucher à un PDF que la personne a choisi elle-même.
    document_template_id = fields.Many2one(
        "bf.sign.field.template", string="Document apporté par", copy=False)
    field_template_signer_count = fields.Integer(
        related="field_template_id.signer_count", string="Rangs du modèle")
    signed_attachment_id = fields.Many2one(
        "ir.attachment", string="Document signé", readonly=True, copy=False)
    certificate_attachment_id = fields.Many2one(
        "ir.attachment", string="Certificat de signature", readonly=True, copy=False)

    # ── Signers & placed fields ─────────────────────────────────────────────
    signer_ids = fields.One2many("bf.sign.signer", "request_id", string="Signataires", copy=True)
    field_ids = fields.One2many("bf.sign.field", "request_id", string="Pavés de signature", copy=True)
    signer_count = fields.Integer(compute="_compute_progress")
    signed_count = fields.Integer(compute="_compute_progress")
    progress = fields.Float(compute="_compute_progress", string="Progression (%)")
    viewed_count = fields.Integer(
        compute="_compute_viewed", string="Ouvert par", store=True)
    last_viewed_on = fields.Datetime(
        compute="_compute_viewed", string="Dernière ouverture", store=True)
    view_status = fields.Selection(
        selection=[
            ("none", "Pas encore ouvert"),
            ("partial", "Ouvert en partie"),
            ("all", "Ouvert par tous"),
        ],
        compute="_compute_viewed", string="Consultation", store=True,
        help="Qui a ouvert le document, sans avoir à parcourir la piste de "
             "vérification. Un signataire ayant signé compte comme ayant ouvert.")

    # ── Consent ─────────────────────────────────────────────────────────────
    consent_text = fields.Text(
        string="Texte de consentement",
        default=lambda self: self._default_consent_text(),
    )

    # ── Integrity / proof ───────────────────────────────────────────────────
    hash_original = fields.Char(string="Empreinte SHA-256 (original)", readonly=True, copy=False)
    hash_signed = fields.Char(string="Empreinte SHA-256 (document scellé)", readonly=True, copy=False)
    hash_stamped = fields.Char(
        string="Empreinte SHA-256 (contenu horodaté)", readonly=True, copy=False,
        help="Empreinte du document estampé (original + signatures), c.-à-d. le contenu "
             "couvert par le jeton d'horodatage RFC 3161.")
    signed_on = fields.Datetime(string="Finalisé le", readonly=True, copy=False)
    tsa_token = fields.Binary(string="Jeton d'horodatage RFC 3161", readonly=True, copy=False)
    tsa_url = fields.Char(string="Autorité d'horodatage (TSA)", readonly=True, copy=False)
    tsa_timestamp = fields.Datetime(string="Horodatage obtenu le", readonly=True, copy=False)
    tsa_gentime = fields.Datetime(
        string="Heure attestée (TSA)", readonly=True, copy=False,
        help="Heure attestée par l'autorité d'horodatage (genTime du jeton RFC 3161).")
    cert_times_utc = fields.Boolean(
        string="Certificat aux heures UTC", readonly=True, copy=False,
        help="Vrai pour un certificat rendu depuis 18.0.3.29.0 : ses heures sont en UTC, "
             "suivies de l'heure locale avec son fuseau, et « Finalisé le » est rempli. "
             "Faux pour un certificat plus ancien, dont les tableaux pouvaient porter "
             "l'heure de la session qui l'a scellé sous l'étiquette « (UTC) ».")
    sealed = fields.Boolean(
        string="Scellé numériquement (PAdES)", readonly=True, copy=False,
        help="Une signature numérique a été apposée sur le document scellé.")

    # ── Lifecycle ───────────────────────────────────────────────────────────
    expiry_date = fields.Datetime(string="Échéance", copy=False)
    company_id = fields.Many2one(
        "res.company", string="Société", required=True,
        # Prefer the creator's MAIN company over the session's active company, so
        # a signature request is branded by the user's primary org even when
        # another company is selected in the multi-company switcher (the field
        # stays editable in draft if a different company is ever needed).
        default=lambda self: self.env.user.company_id)

    res_model = fields.Char(string="Modèle source")
    res_id = fields.Integer(string="ID source")

    # ── Public verification ─────────────────────────────────────────────────
    # Deliberately NOT a signer token: it opens a read-only proof page and can
    # never sign anything. It is printed on the document when the QR is on, so
    # anyone holding the PDF holds the token — which is the point, and why the
    # page discloses no email address and never serves the document itself.
    verify_token = fields.Char(readonly=True, copy=False, index=True)
    verify_url = fields.Char(compute="_compute_verify_url", string="Lien de vérification")
    verify_qr = fields.Boolean(
        string="Code QR de vérification sur le document",
        default=lambda self: self._default_verify_qr(),
        help="Appose un code QR menant à une page publique attestant que ce "
             "document a bien été signé ici. ⚠️ Il est imprimé PAR-DESSUS le "
             "contenu : choisissez un coin libre.")
    verify_qr_position = fields.Selection(
        selection=[
            ("bl", "Bas gauche"), ("br", "Bas droite"),
            ("tl", "Haut gauche"), ("tr", "Haut droite"),
        ],
        string="Position du code QR", default="br", required=True)
    verify_qr_pages = fields.Selection(
        selection=[
            ("last", "Dernière page"), ("first", "Première page"), ("all", "Toutes les pages"),
        ],
        string="Pages du code QR", default="last", required=True)

    @api.depends("verify_token")
    def _compute_verify_url(self):
        for rec in self:
            rec.verify_url = rec._verify_url() if rec.verify_token else False

    @api.model
    def _default_verify_qr(self):
        return self.env["ir.config_parameter"].sudo().get_param(
            "bf_sign.verify_qr", "False") in ("1", "True", "true")

    def _ensure_verify_token(self):
        """Mint the verification token once, at finalize time."""
        self.ensure_one()
        if not self.verify_token:
            self.sudo().verify_token = str(uuid.uuid4())
        return self.verify_token

    def _verify_url(self):
        self.ensure_one()
        return "%s/sign/verify/%s/%s" % (
            self._get_base_url(), self.id, self.verify_token or "")

    # ── Heures du certificat ────────────────────────────────────
    # Le certificat est une pièce de preuve : ses heures ne doivent pas dépendre
    # de la session qui le rend. Un t-field convertit un Datetime dans le fuseau
    # du contexte, soit celui du dernier signataire connecté à Odoo, soit celui
    # de la personne qui réimprime, sous une étiquette qui promettait « UTC ».
    # Les heures se formatent donc ici : UTC d'abord, puis un fuseau nommé fixe.
    def _cert_tz(self):
        """Fuseau de l'heure locale du certificat, ou None pour l'UTC seul."""
        name = (self.env["ir.config_parameter"].sudo().get_param(
            "bf_sign.certificate_tz") or CERT_DEFAULT_TZ).strip()
        if not name or name.upper() == "UTC":
            return None
        try:
            tz = pytz.timezone(name)
        except pytz.UnknownTimeZoneError:
            _logger.warning("bf_sign: fuseau du certificat inconnu %r, UTC seul", name)
            return None
        # Etc/UTC, GMT, Zulu… : une ligne « locale » qui répète l'UTC n'apprend rien.
        if tz.utcoffset(datetime(2026, 1, 1)) == tz.utcoffset(datetime(2026, 7, 1)) \
                and not tz.utcoffset(datetime(2026, 1, 1)):
            return None
        return tz

    def _cert_time_parts(self, value):
        """Un Datetime (naïf, en UTC) en deux textes : l'heure UTC, qui fait foi,
        et l'heure locale avec son fuseau (vide si le certificat est en UTC seul)."""
        if not value:
            return "", ""
        utc = (value.replace(tzinfo=timezone.utc) if value.tzinfo is None
               else value.astimezone(timezone.utc))
        utc_txt = utc.strftime("%Y-%m-%d %H:%M:%S") + " UTC"
        tz = self._cert_tz()
        if tz is None:
            return utc_txt, ""
        loc = utc.astimezone(tz)
        off = loc.strftime("%z")
        off_txt = "UTC%s%s:%s" % ("−" if off[0] == "-" else "+", off[1:3], off[3:5])
        abbr_tz = pytz.timezone(_CERT_TZ_ABBR_ALIAS.get(tz.zone, tz.zone))
        abbr = babel.dates.format_datetime(loc, "z", tzinfo=abbr_tz, locale="fr_CA")
        local_txt = loc.strftime("%Y-%m-%d %H:%M:%S")
        # Sans nom court français, babel rend « +1300 » ou « UTC+13 » : le
        # décalage entre parenthèses suffit alors.
        if abbr and not abbr.startswith(("UTC", "GMT", "+", "-")):
            return utc_txt, "%s %s (%s)" % (local_txt, abbr, off_txt)
        return utc_txt, "%s (%s)" % (local_txt, off_txt)

    def verify_qr_data_uri(self, px=132):
        """The verification URL as an inline PNG QR, for the certificate.

        Public because the certificate is rendered through QWeb; it discloses
        nothing a user who can read the record cannot already read off
        ``verify_token``. Returned as a ``data:`` URI rather than a
        ``/report/barcode`` URL so the render does not depend on wkhtmltopdf
        being able to call back into the server over HTTP.

        Returns False rather than raising: a certificate is evidence, and a
        broken QR generator must not be the reason one fails to render.
        """
        self.ensure_one()
        if not self.verify_token:
            return False
        try:
            from reportlab.graphics.barcode import createBarcodeDrawing
            drawing = createBarcodeDrawing(
                "QR", value=self._verify_url(), width=px, height=px,
                humanReadable=False)
            return "data:image/png;base64,%s" % base64.b64encode(
                drawing.asString("png")).decode()
        except Exception as exc:  # noqa: BLE001
            _logger.warning("bf_sign: certificate QR failed for %s: %s", self.name, exc)
            return False

    require_signer_otp = fields.Boolean(
        string="Vérification par code (OTP)",
        default=lambda self: self._default_require_otp(), copy=False,
        help="Le signataire doit saisir un code envoyé à son courriel avant de "
             "pouvoir consulter et signer le document.")
    reminder_enabled = fields.Boolean(
        string="Relances automatiques",
        default=lambda self: self._default_reminder_enabled(),
        help="Relancer par courriel les signataires qui n'ont pas signé, selon "
             "la cadence réglée dans les Paramètres. Le signataire courant "
             "seulement en signature séquentielle.")
    append_certificate = fields.Boolean(
        string="Joindre le certificat au document",
        default=lambda self: self._default_append_certificate(),
        help="Décoché : le document signé reste seul (scellé de la même façon) "
             "et le certificat de signature demeure disponible en pièce "
             "distincte. La valeur probante est inchangée : le certificat est "
             "produit et conservé dans les deux cas.")

    log_ids = fields.One2many("bf.sign.log", "request_id", string="Piste de vérification")
    log_count = fields.Integer(compute="_compute_log_count")

    # ── Defaults / computes ──────────────────────────────────────────────────
    @api.model
    def _default_require_otp(self):
        return (self.env["ir.config_parameter"].sudo().get_param(
            "bf_sign.require_signer_otp") or "") in ("1", "True", "true")

    @api.model
    def _default_reminder_enabled(self):
        return self.env["ir.config_parameter"].sudo().get_param(
            "bf_sign.reminder_enabled", "True") in ("1", "True", "true")

    @api.model
    def _default_append_certificate(self):
        # Defaults to True — including when the parameter was never set, which
        # is why the fallback is passed to get_param: it returns False, not
        # None, for a missing key, and reading that as "do not append" would
        # silently change what every existing deployment's documents contain.
        return self.env["ir.config_parameter"].sudo().get_param(
            "bf_sign.append_certificate", "True") in ("1", "True", "true")

    @api.model
    def _default_consent_text(self):
        param = self.env["ir.config_parameter"].sudo().get_param("bf_sign.default_consent_text")
        return param or _(
            "Je consens à signer ce document par voie électronique et je reconnais "
            "que ma signature électronique a la même valeur qu'une signature manuscrite."
        )

    @api.depends("log_ids")
    def _compute_log_count(self):
        for rec in self:
            rec.log_count = len(rec.log_ids)

    @api.depends("signer_ids", "signer_ids.state")
    def _compute_progress(self):
        for rec in self:
            total = len(rec.signer_ids)
            signed = len(rec.signer_ids.filtered(lambda s: s.state == "signed"))
            rec.signer_count = total
            rec.signed_count = signed
            rec.progress = (signed / total * 100.0) if total else 0.0

    @api.depends("signer_ids.has_viewed", "signer_ids.last_viewed_on")
    def _compute_viewed(self):
        """Roll the per-signer opening up to the request.

        Counted on ``first_viewed_on``, not on ``state``: a signer who has
        signed left the ``viewed`` state behind, and would otherwise read as
        never having opened the document.
        """
        for rec in self:
            viewed = rec.signer_ids.filtered("has_viewed")
            rec.viewed_count = len(viewed)
            dates = viewed.mapped("last_viewed_on")
            rec.last_viewed_on = max(dates) if dates else False
            if not rec.signer_ids:
                rec.view_status = "none"
            elif not viewed:
                rec.view_status = "none"
            elif len(viewed) < len(rec.signer_ids):
                rec.view_status = "partial"
            else:
                rec.view_status = "all"

    # ── Creation ─────────────────────────────────────────────────────────────
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_system():
            # Imposées, pas retirées : un défaut de contexte ou un ir.default
            # personnel les reposerait sinon.
            vals_list = [dict(vals, **_FLOW_FIELDS) for vals in vals_list]
        for vals in vals_list:
            if vals.get("name", _("Nouvelle")) == _("Nouvelle"):
                vals["name"] = self.env["ir.sequence"].next_by_code("bf.sign.request") or _("Nouvelle")
            if vals.get("field_template_id"):
                self._check_template_readable(vals["field_template_id"])
                # Forcé, pas `setdefault` : le formulaire envoie le champ
                # invisible à sa valeur par défaut (False), et la pose n'aurait
                # jamais lieu. Mesuré au banc navigateur, invisible aux essais
                # qui appellent `create` sans cette clé.
                vals["field_template_pending"] = True
                self._take_template_document(vals)
        records = super().create(vals_list)
        for rec in records:
            self.env["bf.sign.log"]._append(
                rec, "created", actor=self.env.user.name, identity_method="internal_user")
        records._apply_pending_field_template()
        return records

    def write(self, vals):
        if not self.env.is_system():
            if set(vals) & set(_FLOW_FIELDS):
                raise AccessError(_(
                    "L'état et la preuve d'une demande de signature ne s'écrivent que "
                    "par son parcours : envoi, annulation, remise en brouillon, signature."))
            if set(vals) & _SENT_FROZEN_FIELDS and self.filtered(lambda r: r.state != "draft"):
                raise UserError(_(
                    "Le document et ses conditions sont figés dès l'envoi. Remettez la "
                    "demande en brouillon pour les modifier."))
        if "field_template_id" in vals and len(self) > 1:
            # Le document se décide demande par demande (d'où vient le sien ?).
            for rec in self:
                rec.write(vals)
            return True
        if "field_template_id" in vals:
            if vals["field_template_id"]:
                self._check_template_readable(vals["field_template_id"])
            vals = dict(vals, field_template_pending=bool(vals["field_template_id"]))
            self._take_template_document(vals, current=self)
        elif "document_file" in vals and "document_template_id" not in vals:
            # Un PDF posé hors du formulaire n'est plus celui d'un modèle.
            vals = dict(vals, document_template_id=False)
        res = super().write(vals)
        self._apply_pending_field_template()
        return res

    # ── Modèle de départ ─────────────────────────────────────────────────────
    @api.onchange("field_template_id")
    def _onchange_field_template_id(self):
        # Montrer le document dès le choix, avant l'enregistrement : c'est lui
        # qu'on vérifie d'un coup d'œil. Un PDF déjà téléversé n'est JAMAIS
        # remplacé : le modèle ne vient alors que pour ses pavés.
        vals = {"field_template_pending": bool(self.field_template_id)}
        self._take_template_document(vals, current=self)
        self.update(vals)

    @api.onchange("document_file")
    def _onchange_document_file(self):
        # Un PDF téléversé par-dessus celui du modèle devient le sien : le choix
        # d'un autre modèle ne le remplacera plus.
        tmpl = self.document_template_id
        if tmpl and _b64_bytes(self.document_file) != _b64_bytes(
                tmpl.with_context(bin_size=False).document_file):
            self.document_template_id = False

    def _check_template_readable(self, template_id):
        """Le modèle choisi doit être lisible par l'appelant.

        Sans quoi l'id d'un modèle d'une autre société s'enregistrerait sur
        une demande qui a déjà son document, et la fiche en afficherait le nom
        et le nombre de rangs (lus en sudo pour l'affichage).
        """
        self.env["bf.sign.field.template"].browse(template_id).check_access("read")

    def _take_template_document(self, vals, current=None):
        """Complète ``vals`` avec le document du modèle qu'elles désignent.

        Le document d'un modèle ne remplace que l'absence de document, ou le
        document qu'un AUTRE modèle avait apporté (``document_template_id``) :
        un PDF téléversé à la main n'est jamais touché. Changer de modèle
        change donc de PDF, sans quoi les pavés de l'un se poseraient sur le
        formulaire de l'autre ; retirer le modèle reprend le PDF qu'il avait
        apporté. Lu avec ``bin_size=False`` : le client web lit les binaires en
        taille (« 182.4 Ko »), et c'est cette chaîne, pas le PDF, qui serait
        sinon recopiée sur la demande.
        """
        if vals.get("document_file"):
            return
        if "field_template_id" in vals:
            tmpl_id = vals["field_template_id"]
        else:
            tmpl_id = current.field_template_id.id if current else False
        apporte = current.document_template_id if current else self.env["bf.sign.field.template"]
        if current and current.document_file and not apporte:
            return  # PDF téléversé à la main
        if apporte and apporte.id == tmpl_id:
            return  # déjà le PDF de ce modèle
        tmpl = self.env["bf.sign.field.template"].browse(tmpl_id).with_context(bin_size=False)
        if tmpl_id and tmpl.exists() and tmpl.document_file:
            vals.update(
                document_file=tmpl.document_file,
                document_filename=tmpl.document_filename or "%s.pdf" % tmpl.name,
                document_template_id=tmpl.id)
        elif apporte:
            vals.update(document_file=False, document_filename=False,
                        document_template_id=False)

    def _apply_pending_field_template(self):
        """Pose la disposition du modèle choisi, une fois, dès qu'elle le peut.

        Attend que la demande compte au moins autant de signataires que le
        modèle a de rangs : posé plus tôt, un pavé du rang 2 serait écarté
        sans retour possible. Qui veut moins de signataires que le modèle
        clique « Appliquer » dans l'onglet des pavés, qui écarte et le dit.
        """
        for rec in self.filtered(lambda r: r.field_template_pending and r.state == "draft"):
            tmpl = rec.field_template_id
            if not tmpl:
                rec.field_template_pending = False
            elif rec.signer_ids and len(rec.signer_ids) >= tmpl.signer_count:
                rec.apply_field_template(tmpl.id)

    @api.model
    def create_from_record(self, record, report_ref=None, document_file=None,
                           document_filename=None, signers=None, field_template=None,
                           send=False, vals=None):
        """Create a signature request from any source record.

        Used by the ``bf.sign.mixin`` so other modules (Sales, Purchase, HR…) can
        send their document for signature.
        - ``record``: the single source recordset → linked via res_model/res_id.
        - ``report_ref``: report xmlid (or record) rendered to PDF when
          ``document_file`` is not supplied.
        - ``document_file``: base64 PDF (alternative to ``report_ref``).
        - ``signers``: list of dicts ``[{'name','email','partner_id'}, …]``.
        - ``field_template``: a ``bf.sign.field.template`` (record or id) to apply.
        - ``send``: when True, also call ``action_send()``.
        """
        record.ensure_one()
        if not document_file:
            if not report_ref:
                raise UserError(_("Aucun document ni rapport fourni pour la signature."))
            report_id = report_ref if isinstance(report_ref, str) else report_ref.report_name
            pdf_bytes, _ext = self.env["ir.actions.report"]._render_qweb_pdf(
                report_id, record.ids)
            document_file = base64.b64encode(pdf_bytes)
        create_vals = {
            "document_file": document_file,
            "document_filename": document_filename or ("%s.pdf" % (
                record.display_name or record._name).replace("/", "-")),
            "res_model": record._name,
            "res_id": record.id,
        }
        if signers:
            missing = [s.get("name") or _("(sans nom)")
                       for s in signers if not (s.get("email") or "").strip()]
            if missing:
                if len(missing) == 1:
                    raise UserError(_(
                        "Le signataire « %s » n'a pas de courriel. Ajoutez un "
                        "courriel à sa fiche contact avant de lancer la "
                        "signature.") % missing[0])
                raise UserError(_(
                    "Les signataires suivants n'ont pas de courriel : %s. "
                    "Ajoutez un courriel à leur fiche contact avant de lancer "
                    "la signature.") % ", ".join(missing))
            create_vals["signer_ids"] = [(0, 0, s) for s in signers]
        if vals:
            create_vals.update(vals)
        request = self.create(create_vals)
        if field_template:
            tmpl_id = field_template if isinstance(field_template, int) else field_template.id
            request.apply_field_template(tmpl_id)
        if send:
            request.action_send()
        return request

    # ── Helpers ──────────────────────────────────────────────────────────────
    def _get_base_url(self):
        return (
            self.env["ir.config_parameter"].sudo().get_param("web.base.url")
            or self.get_base_url()
        )

    def _document_intact(self):
        """Le document courant est-il celui dont l'empreinte a été prise à l'envoi ?"""
        self.ensure_one()
        if not self.hash_original:
            return True  # rien à comparer (demande reprise, ou jamais envoyée)
        doc = self.sudo().with_context(bin_size=False).document_file
        return bool(doc) and self._sha256_hex(base64.b64decode(doc)) == self.hash_original

    @staticmethod
    def _sha256_hex(data_bytes):
        return hashlib.sha256(data_bytes).hexdigest()

    # ── Input validation (defensive — public, untrusted submissions) ─────────
    def _max_signature_bytes(self):
        kb = int(self.env["ir.config_parameter"].sudo().get_param(
            "bf_sign.max_signature_kb", "5120") or 5120)
        return max(kb, 1) * 1024

    def _max_document_bytes(self):
        mb = int(self.env["ir.config_parameter"].sudo().get_param(
            "bf_sign.max_document_mb", "25") or 25)
        return max(mb, 1) * 1024 * 1024

    def _validate_signature_png(self, b64, label):
        """Validate a base64 PNG drawn pad before it is stored or stamped.

        Rejects oversize payloads, non-PNG data and corrupt images up front, so
        a bad submission fails cleanly on the signing page instead of crashing
        the finalize step (reportlab ImageReader) after the signer was already
        marked as signed. Returns the decoded bytes.
        """
        if not b64:
            raise UserError(_("La %s est requise.") % label)
        max_bytes = self._max_signature_bytes()
        # Cheap guard on the base64 string before allocating the decoded buffer.
        if len(b64) > max_bytes // 3 * 4 + 8:
            raise UserError(_("L'image de %s dépasse la taille maximale autorisée.") % label)
        try:
            raw = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            raise UserError(_("L'image de %s est illisible (encodage invalide).") % label)
        if len(raw) > max_bytes:
            raise UserError(_("L'image de %s dépasse la taille maximale autorisée.") % label)
        if not raw.startswith(_PNG_MAGIC):
            raise UserError(_("L'image de %s doit être au format PNG.") % label)
        try:
            from PIL import Image
            Image.open(io.BytesIO(raw)).verify()
        except UserError:
            raise
        except Exception:
            raise UserError(_("L'image de %s est corrompue ou illisible.") % label)
        return raw

    def _validate_document_pdf(self, b64):
        """Validate the uploaded document is a readable, unencrypted PDF.

        Run on send (before computing ``hash_original``) so a non-PDF, oversize
        or encrypted file is rejected before it can break the placement widget
        or the stamping engine. Returns the decoded bytes.
        """
        if not b64:
            raise UserError(_("Veuillez joindre un document PDF avant l'envoi."))
        max_bytes = self._max_document_bytes()
        try:
            raw = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            raise UserError(_("Le document est illisible (encodage invalide)."))
        if len(raw) > max_bytes:
            raise UserError(_("Le document PDF dépasse la taille maximale autorisée."))
        if not raw.startswith(b"%PDF-"):
            raise UserError(_("Le document doit être un fichier PDF."))
        try:
            from PyPDF2 import PdfReader
            reader = PdfReader(io.BytesIO(raw))
            if reader.is_encrypted:
                raise UserError(_(
                    "Le PDF est protégé (chiffré) et ne peut être signé. "
                    "Veuillez fournir un PDF non protégé."))
            if len(reader.pages) < 1:
                raise UserError(_("Le PDF ne contient aucune page."))
        except UserError:
            raise
        except Exception:
            raise UserError(_("Le PDF est illisible ou endommagé."))
        return raw

    def _document_page_count(self):
        """Number of pages in the attached document, or None if unreadable.

        Never raises: this is used to place pads, and a placement helper that
        blows up on a malformed document would block the whole request over a
        detail the signer never sees. ``_validate_document_pdf`` is the place
        that refuses a bad PDF, and it runs at send time.
        """
        self.ensure_one()
        if not self.document_file:
            return None
        try:
            # 🔴 Le plafond de taille est une GARDE, pas une ligne morte. Je
            # l'avais retirée le 2026-09-21 en lisant une mutation survivante
            # comme « cette ligne ne sert à rien » : c'était l'inverse, un
            # mutant qui survit demande un essai de plus, pas une défense de
            # moins. Sans elle, n'importe quel pavé joint fait analyser un
            # tampon arbitrairement gros par PyPDF2 à chaque application de
            # gabarit, là où `_validate_document_pdf` refuse le même fichier.
            from PyPDF2 import PdfReader
            raw = base64.b64decode(self.document_file)
            if len(raw) > self._max_document_bytes():
                return None
            return len(PdfReader(io.BytesIO(raw)).pages) or None
        except Exception:
            _logger.warning(
                "bf_sign: page count unreadable on request %s; pads keep their "
                "stored page numbers.", self.name or self.id)
            return None

    def _tsa_enabled(self):
        return self.env["ir.config_parameter"].sudo().get_param("bf_sign.rfc3161_enabled") in (
            "1", "True", "true")

    def _seal_enabled(self):
        # Active as soon as a sealing certificate exists, unless explicitly turned
        # off (the toggle is an off-switch — default on once a cert is present).
        if not self.env["bf.sign.seal"].has_cert():
            return False
        return self.env["ir.config_parameter"].sudo().get_param(
            "bf_sign.pdf_seal_enabled", "1") not in ("0", "False", "false")

    def _current_turn_signer(self):
        """For sequential signing, the signer whose turn it is (lowest order, not signed)."""
        self.ensure_one()
        pending = self.signer_ids.filtered(lambda s: s.state != "signed").sorted("sequence")
        return pending[:1]

    def _signer_can_sign(self, signer):
        """Whether this signer may sign right now (turn gating for sequential)."""
        self.ensure_one()
        if self.state not in ("sent", "in_progress"):
            return False
        if signer.state == "signed":
            return False
        if self.signing_order == "sequential":
            return self._current_turn_signer() == signer
        return True

    # ── Actions ──────────────────────────────────────────────────────────────
    def action_send(self):
        for rec in self:
            if rec.state not in ("draft", "sent", "in_progress"):
                raise UserError(_("Cette demande ne peut être envoyée dans son état actuel."))
            doc_bytes = rec._validate_document_pdf(rec.document_file)
            if not rec.signer_ids:
                raise UserError(_("Ajoutez au moins un signataire."))
            if not all(s.email for s in rec.signer_ids):
                raise UserError(_("Chaque signataire doit avoir un courriel."))
            # A request with no pad at all is legitimate (seal-only). But once
            # pads exist, a signer without one would receive a signing page with
            # nothing to sign and leave no visible mark on the document.
            if rec.field_ids:
                orphans = rec.signer_ids.filtered(lambda s: not s.field_ids)
                if orphans:
                    raise UserError(_(
                        "Ces signataires n'ont aucun pavé sur le document : %s. "
                        "Placez-leur au moins un pavé, ou retirez-les de la demande."
                    ) % ", ".join(orphans.mapped("name")))
                # 🔴 Un pavé dont la page dépasse le document n'est pas apposé,
                # et rien ne le dit : le document partirait signé, scellé,
                # certifié, et SANS marque sur le papier. Le cas s'atteint en
                # remplaçant le PDF après avoir placé les pavés. Les octets sont
                # déjà décodés ci-dessus, le contrôle ne coûte rien.
                from PyPDF2 import PdfReader  # importé localement, comme ailleurs
                nb_pages = len(PdfReader(io.BytesIO(doc_bytes)).pages)
                hors = rec.field_ids.filtered(
                    lambda f: f.page_out_of_range(nb_pages))
                if hors:
                    raise UserError(_(
                        "Le document compte %(n)s page(s), mais ces pavés visent "
                        "une page qui n'existe pas : %(liste)s. Replacez-les, ou "
                        "ancrez-les à la dernière page.",
                        n=nb_pages,
                        liste=", ".join(
                            "%s p.%s" % (f.signer_id.name or "?", f.page)
                            for f in hors),
                    ))
                orphelines, trop_tot, trop_longues = rec._copy_problems()
                if orphelines:
                    raise UserError(_(
                        "Ces recopies n'ont plus de pavé source : %s. Choisissez-leur "
                        "une source, ou passez-les en « Rempli par le signataire ».")
                        % ", ".join("%s p.%s" % (f._marker_label(), f.page)
                                    for f in orphelines))
                if trop_tot:
                    raise UserError(_(
                        "Ces recopies seraient signées avant que leur source soit "
                        "remplie : %s. Le signataire verrait une case vide qui se "
                        "remplirait après sa signature. Donnez la recopie au même "
                        "signataire que sa source, ou faites signer la source avant "
                        "(ordre séquentiel).")
                        % ", ".join("%s p.%s (%s)" % (f._marker_label(), f.page,
                                                      f.signer_id.name or "?")
                                    for f in trop_tot))
                if trop_longues:
                    raise UserError(_(
                        "Ces recopies en cases sont plus courtes que la valeur qu'elles "
                        "reprennent : %s. Elle serait coupée au scellement. Ajoutez des "
                        "cases, ou raccourcissez la valeur ou les choix de la source.")
                        % ", ".join("%s p.%s (%s cases)" % (f._marker_label(), f.page,
                                                            f.cell_count)
                                    for f in trop_longues))
            rec._ensure_signer_partners()
            rec.check_access("write")
            # L'empreinte se prend au PREMIER envoi : un renvoi ne la recalcule
            # pas, sans quoi il maquillerait un document remplacé entre-temps.
            if rec.state == "draft" or not rec.hash_original:
                rec.sudo().hash_original = rec._sha256_hex(doc_bytes)
            if not rec.expiry_date:
                days = int(self.env["ir.config_parameter"].sudo().get_param(
                    "bf_sign.default_expiry_days", "30") or 30)
                rec.expiry_date = fields.Datetime.now() + timedelta(days=days)
            rec.sudo().state = "sent"
            # Envoyée, la demande n'attend plus rien de son modèle : remise en
            # brouillon plus tard, un ajout de signataire n'effacera pas ses pavés.
            if rec.field_template_pending:
                rec.field_template_pending = False
            # Email the right signers depending on the order, then journal the
            # send from who was ACTUALLY mailed. In sequential mode only the
            # signer whose turn it is receives anything, so a note listing every
            # signer would record invitations that never went out — the trail
            # has to be wrong in neither direction to be worth anything.
            invited = rec._current_turn_signer() \
                if rec.signing_order == "sequential" else rec.signer_ids
            for signer in invited:
                rec._email_signer(signer)
            note = _("Envoyée à %s") % (", ".join(invited.mapped("email")) or _("aucun signataire"))
            remaining = len(rec.signer_ids) - len(invited)
            if rec.signing_order == "sequential" and remaining > 0:
                note += _(" (ordre séquentiel : %s signataire(s) restant(s), "
                          "invité(s) chacun à son tour).") % remaining
            self.env["bf.sign.log"]._append(
                rec, "sent", actor=self.env.user.name, identity_method="internal_user",
                hash_before=rec.hash_original, note=note)
        return True

    def _copy_problems(self):
        """Recopies qui ne peuvent pas partir : (sans source, source trop tardive,
        rangée de cases trop courte pour une valeur déjà connue).

        La valeur d'une recopie doit être CONNUE quand son signataire
        signe, sinon la personne signe une case vide que le scellement remplit
        après coup avec une valeur qu'elle n'a jamais vue. Connue : source du
        même signataire (saisie sur la même page), valeur fixe, nom ou courriel
        automatiques, ou source d'un signataire qui signe AVANT en séquentiel.
        """
        self.ensure_one()
        copies = self.field_ids.filtered(lambda f: f.fill_mode == "copy")
        orphelines = copies.filtered(lambda f: not f.copy_from_id)
        rang = {s.id: i for i, s in enumerate(self.signer_ids.sorted("sequence"))}

        def connue(f):
            src = f.copy_from_id
            if src.signer_id == f.signer_id or src.fill_mode == "fixed" or (
                    src.fill_mode == "auto" and src.field_type in ("name", "email")):
                return True
            return (self.signing_order == "sequential"
                    and rang.get(src.signer_id.id, 0) < rang.get(f.signer_id.id, 0))

        trop_tot = (copies - orphelines).filtered(lambda f: not connue(f))

        def plus_longue(src):
            # La valeur la plus longue que la source peut porter, quand elle est
            # connue avant la signature. Une saisie libre se contrôle à la
            # signature (`_apply_field_values`), où la personne peut la corriger ;
            # une valeur fixe, un nom, un courriel ou un choix de liste, non : le
            # signataire n'y peut rien, c'est au préparateur de régler la rangée.
            if src.fill_mode == "fixed":
                return len(src.value_text or "")
            if src.fill_mode == "auto" and src.field_type in ("name", "email"):
                return len(src._auto_value())
            if src.field_type == "select":
                return max((len(o) for o in src._options_list()), default=0)
            return 0

        trop_longues = (copies - orphelines).filtered(
            lambda f: f.field_type == "cells" and f.cell_count > 0
            and plus_longue(f.copy_from_id) > f.cell_count)
        return orphelines, trop_tot, trop_longues

    def _email_signer(self, signer, template_xmlid="bf_sign.mail_template_sign_request",
                      mark_invited=True):
        """Mail one signer. ``mark_invited`` restarts their reminder clock, so
        it is True for a genuine invitation and False for a chase: a reminder
        that reset the clock would keep pushing every later deadline out of
        reach, the unopened alert included."""
        template = self.env.ref(template_xmlid, raise_if_not_found=False)
        if not template:
            return
        # SECURITY: send the invitation as a bare mail.mail (no model/res_id,
        # auto_delete) so the signing token in the body NEVER lands in a
        # document-linked, persisted mail.message — otherwise any sign user able
        # to read bf.sign.signer could recover the token from the message body
        # and sign on the signer's behalf. Rendered under sudo because
        # access_token is manager-only and the sender may be a basic user.
        tmpl = template.sudo()
        body = tmpl._render_field("body_html", signer.ids, compute_lang=True)[signer.id]
        subject = tmpl._render_field("subject", signer.ids, compute_lang=True)[signer.id]
        company = signer.request_id.company_id
        # Comme ``send_mail`` : la mise en page que le gabarit déclare, et aucune
        # s'il n'en déclare pas (un corps refait à la main porte la sienne).
        if tmpl.email_layout_xmlid:
            lang = tmpl._render_lang(signer.ids)[signer.id]
            body = dress_mail_body(self.env, body, company, record=signer, lang=lang,
                                   layout=tmpl.email_layout_xmlid)
        self.env["mail.mail"].sudo().create({
            "subject": subject,
            "email_from": company.email_formatted or self.env.user.email_formatted,
            "email_to": signer.email,
            "body_html": body,
            "auto_delete": True,
        }).send()
        # The reminder clock starts when the invitation actually goes out.
        if mark_invited:
            signer.sudo().invited_on = fields.Datetime.now()

    def _ensure_signer_partners(self):
        """Link each signer to a contact, creating one from name+email if needed."""
        self.ensure_one()
        Partner = self.env["res.partner"]
        for signer in self.signer_ids:
            if signer.partner_id or not signer.email:
                continue
            partner = Partner.search([("email", "=ilike", signer.email)], limit=1)
            if not partner:
                partner = Partner.create({
                    "name": signer.name or signer.email,
                    "email": signer.email,
                })
            elif signer.name and (partner.name or "").strip().lower() == \
                    (partner.email or "").strip().lower():
                # Contact auto-created earlier with email as name → enrich it.
                partner.name = signer.name
            signer.partner_id = partner.id

    # ── Field-layout templates (called from the placement widget) ────────────
    def copy(self, default=None):
        """Duplicate a request, rebuilding the pads against the NEW signers.

        ``field_ids`` and ``signer_ids`` are both copyable, but a pad points at
        a signer by id: copying the two lists side by side leaves every new pad
        attached to the ORIGINAL signers, which ``_check_signer_request``
        rejects outright. Duplicating a request therefore failed with a
        validation error — the standard Duplicate action included.

        So: copy the signers, then re-create the pads against their
        counterparts, paired by position (``copy`` preserves o2m order).
        """
        default = dict(default or {})
        default.setdefault("field_ids", [])
        copies = super().copy(default)
        Field = self.env["bf.sign.field"]
        for source, dup in zip(self, copies):
            if len(source.signer_ids) != len(dup.signer_ids):
                # Defensive: a caller overrode signer_ids in `default`, so the
                # pads have no counterpart to attach to. Better no pad than a
                # pad on the wrong person.
                continue
            by_signer = {
                old.id: new.id for old, new in zip(source.signer_ids, dup.signer_ids)}
            vals_list = []
            for field in source.field_ids:
                vals = field.copy_data()[0]
                vals.update(request_id=dup.id, signer_id=by_signer[field.signer_id.id])
                # La source d'une recopie se rattache après coup, sur
                # le pavé neuf ; laissée telle quelle elle viserait l'ANCIENNE
                # demande, ce que la contrainte refuse.
                if vals.get("fill_mode") == "copy":
                    vals.update(fill_mode="signer", copy_from_id=False)
                vals_list.append(vals)
            if vals_list:
                news = Field.create(vals_list)
                by_field = dict(zip(source.field_ids.ids, news))
                for old, new in zip(source.field_ids, news):
                    if old.fill_mode == "copy" and old.copy_from_id.id in by_field:
                        new.write({"fill_mode": "copy",
                                   "copy_from_id": by_field[old.copy_from_id.id].id})
        return copies

    def get_field_order(self):
        """Pad ids per signer, in the order that signer will be shown them.

        The placement editor numbers its pads from this, instead of re-deriving
        the sort in JavaScript: the numbers a preparer sees while placing then
        cannot drift from the numbers printed on the signing page.
        """
        self.ensure_one()
        return {str(s.id): s._overlay_fields().ids for s in self.signer_ids}

    def save_field_template(self, name, anchor_last_page=True, with_document=False):
        """Save the current pad layout as a reusable template. Returns the id.

        Pads that sit on the document's final page are stored as « dernière
        page » rather than as that absolute number, because the layout is meant
        to be re-applied to documents of other lengths and the final page is
        where the signature block lives. Pass ``anchor_last_page=False`` to keep
        every number absolute.

        ``with_document`` keeps the request's PDF on the template,
        for a form that is sent again as is. Off by default: a signature block
        laid over a different contract each time must not carry the last
        client's contract into the next request.
        """
        self.ensure_one()
        if not self.field_ids:
            raise UserError(_("Aucun pavé à enregistrer."))
        signers = self.signer_ids.sorted("sequence")
        idx = {s.id: i for i, s in enumerate(signers)}
        page_count = self._document_page_count() if anchor_last_page else None
        ordered = list(self.field_ids)
        lines = [(0, 0, {
            "signer_index": idx.get(f.signer_id.id, 0),
            "field_type": f.field_type, "page": f.page,
            # 🔴 `page_count > 1` est la garde qui compte. Sur un document d'UNE
            # page, tout pavé est « sur la dernière page » par accident, et rien
            # ne distingue « ici parce que c'est le bloc de signature » de « ici
            # parce qu'il n'y a qu'une page ». Sans cette garde, le gabarit d'un
            # formulaire d'une page (NDA court, consentement) empilait TOUS ses
            # pavés sur la dernière page du document suivant. Mesuré le
            # 2026-09-21 : 3 pavés de la page 1 atterrissaient page 12.
            # Indécidable ⇒ on n'invente pas, on garde l'absolu.
            "page_mode": (
                "last" if page_count and page_count > 1 and f.page == page_count
                else "absolute"),
            "pos_x": f.pos_x, "pos_y": f.pos_y, "width": f.width, "height": f.height,
            "required": f.required, "value_text": f.value_text,
            "cell_count": f.cell_count, "option_values": f.option_values,
            "sequence": f.sequence,
            # La ligne source n'a pas encore d'identifiant : la recopie naît en
            # saisie et le lien se pose après la création, plus bas.
            "fill_mode": "signer" if f.fill_mode == "copy" else f.fill_mode,
        }) for f in ordered]
        vals = {
            "name": name or _("Modèle — %s") % (self.document_filename or self.name),
            "line_ids": lines,
            # La société de la DEMANDE, pas la société active : sinon une
            # personne multi-sociétés publierait la disposition (et le contrat,
            # s'il est gardé) aux utilisateurs d'une autre société.
            "company_id": self.company_id.id,
        }
        if with_document:
            doc = self.with_context(bin_size=False)
            vals.update(document_file=doc.document_file,
                        document_filename=doc.document_filename)
        tmpl = self.env["bf.sign.field.template"].create(vals)
        # `line_ids` garde l'ordre des commandes (0, 0, …) : la ligne i est le pavé i.
        line_by_field = dict(zip([f.id for f in ordered],
                                 tmpl.line_ids.sorted("id")))
        for f in ordered:
            if f.fill_mode == "copy" and f.copy_from_id.id in line_by_field:
                line_by_field[f.id].write({
                    "fill_mode": "copy",
                    "copy_from_line_id": line_by_field[f.copy_from_id.id].id})
        return tmpl.id

    def apply_field_template(self, template_id, replace=True):
        """Create pads from a template, mapping signer rank → the request's
        signers (by sequence). Returns {'created': n, 'skipped': n}."""
        self.ensure_one()
        tmpl = self.env["bf.sign.field.template"].browse(template_id)
        if not tmpl.exists():
            raise UserError(_("Modèle introuvable."))
        signers = self.signer_ids.sorted("sequence")
        if not signers:
            raise UserError(_("Ajoutez au moins un signataire avant d'appliquer un modèle."))
        if replace and self.field_ids:
            self.field_ids.unlink()
        # Marqué : ces pavés-là viennent du modèle, ils ne règlent pas l'attente
        # comme le ferait une retouche à la main (`bf.sign.field.create`).
        Field = self.env["bf.sign.field"].with_context(bf_sign_template_apply=True)
        # L'ancrage est COPIÉ sur le pavé, pas résolu ici : la résolution
        # appartient au scellement, contre le document réellement apposé
        # (`_stamp_document`). `page_count` ne sert plus qu'à prévenir quand un
        # pavé absolu tombe hors du document visé.
        page_count = self._document_page_count()
        created = skipped = moved = 0
        by_line = {}
        for line in tmpl.line_ids:
            if line.signer_index >= len(signers):
                skipped += 1
                continue
            if page_count and line.page_mode == "absolute" and (line.page or 1) > page_count:
                moved += 1
            by_line[line.id] = Field.create({
                "request_id": self.id, "signer_id": signers[line.signer_index].id,
                "field_type": line.field_type,
                "page": line.page or 1,
                "page_mode": line.page_mode,
                "pos_x": line.pos_x, "pos_y": line.pos_y,
                "width": line.width, "height": line.height,
                # La source d'une recopie n'existe pas encore : posée plus bas.
                "fill_mode": "signer" if line.fill_mode == "copy" else line.fill_mode,
                "required": line.required,
                "value_text": line.value_text, "cell_count": line.cell_count,
                "option_values": line.option_values, "sequence": line.sequence,
            })
            created += 1
        # Une recopie dont la source n'a pas été posée (signataire
        # absent de cette demande) reste une case à remplir, plutôt qu'un pavé
        # qui n'apposerait rien.
        for line in tmpl.line_ids:
            field = by_line.get(line.id)
            source = by_line.get(line.copy_from_line_id.id)
            if field and line.fill_mode == "copy" and source:
                field.write({"fill_mode": "copy", "copy_from_id": source.id})
        # Un modèle appliqué à la main règle aussi l'attente de la pose
        # automatique : sans quoi l'ajout d'un signataire viendrait, plus
        # tard, remplacer les pavés que la personne a déjà ajustés.
        if self.field_template_pending:
            self.field_template_pending = False
        return {"created": created, "skipped": skipped, "moved": moved}

    def action_cancel(self):
        for rec in self:
            if rec.state == "signed":
                raise UserError(_("Un document signé ne peut être annulé."))
            rec.check_access("write")
            rec.sudo().state = "cancelled"
            self.env["bf.sign.log"]._append(rec, "cancelled", actor=self.env.user.name)
        return True

    def action_reset_to_draft(self):
        """Repartir d'une page blanche, consignée à la piste.

        Une demande refusée, expirée ou annulée peut porter déjà des signatures,
        des valeurs saisies et des codes vérifiés. Les garder ferait apposer une
        signature donnée sur un document que la personne n'a peut-être jamais vu
        (le PDF se remplace en brouillon), et laisserait signer sans nouveau code
        avec un lien déjà transmis. Chaque signataire repart donc à zéro, avec un
        NOUVEAU lien : l'ancien cesse de fonctionner. L'historique des signatures
        écartées reste dans la piste, qui ne s'efface jamais.
        """
        for rec in self:
            if rec.state == "signed":
                raise UserError(_("Un document signé ne peut être remis en brouillon."))
            ecartes = rec.signer_ids.filtered(lambda s: s.state == "signed")
            # Brouillon d'abord : signataires et pavés ne s'écrivent qu'en brouillon.
            # Le droit d'écrire la demande est contrôlé ici ; l'état et l'empreinte
            # s'écrivent ensuite en sudo, comme tout le parcours.
            rec.check_access("write")
            vals = {"state": "draft", "hash_original": False}
            # Une échéance déjà passée (demande expirée) serait gardée par l'envoi
            # suivant : la demande ré-expirerait dans l'heure et les nouveaux
            # liens répondraient « expiré ». L'envoi en pose alors une neuve.
            if rec.expiry_date and rec.expiry_date <= fields.Datetime.now():
                vals["expiry_date"] = False
            rec.sudo().write(vals)
            rec.signer_ids.sudo()._reset_for_new_round()
            rec.field_ids.sudo().write({"filled_value": False})
            note = _("Remise en brouillon : signataires remis en attente, nouveaux liens personnels.")
            if ecartes:
                note += " " + _("Signature(s) écartée(s) : %s.") % ", ".join(ecartes.mapped("email"))
            self.env["bf.sign.log"]._append(rec, "reset_draft", actor=self.env.user.name, note=note)
        return True

    def action_download_signed(self):
        self.ensure_one()
        if not self.signed_attachment_id:
            raise UserError(_("Aucun document signé disponible."))
        return {"type": "ir.actions.act_url",
                "url": "/web/content/%s?download=true" % self.signed_attachment_id.id,
                "target": "self"}

    def action_download_certificate(self):
        self.ensure_one()
        if not self.certificate_attachment_id:
            raise UserError(_("Aucun certificat disponible."))
        return {"type": "ir.actions.act_url",
                "url": "/web/content/%s?download=true" % self.certificate_attachment_id.id,
                "target": "self"}

    # ── Integrity verification ───────────────────────────────────────────────
    def _verify_integrity(self):
        """Recompute every integrity proof for a signed request.

        Returns a dict with three checks:
        * ``chain_ok``  — the append-only log hash-chain is intact;
        * ``content_ok``— SHA-256 of the stored signed PDF still equals ``hash_signed``;
        * ``tsa_ok``    — None if no RFC 3161 token, else whether the token's
                          messageImprint matches ``hash_stamped`` and was granted.
        """
        self.ensure_one()
        chain_ok = True
        if self.log_ids:
            chain_ok = self.log_ids[0].verify_chain()
        content_ok = False
        if self.signed_attachment_id and self.hash_signed:
            data = self.signed_attachment_id.datas
            content_ok = bool(data) and self._sha256_hex(
                base64.b64decode(data)) == self.hash_signed
        tsa_ok = None
        if self.tsa_token:
            tsa_ok = False
            try:
                from asn1crypto import tsp
                tsr = tsp.TimeStampResp.load(base64.b64decode(self.tsa_token))
                imprint = self._tsa_message_imprint_hex(tsr)
                status = tsr["status"]["status"].native
                tsa_ok = (
                    bool(imprint)
                    and imprint == (self.hash_stamped or "")
                    and status in ("granted", "granted_with_mods"))
            except Exception:  # noqa: BLE001
                tsa_ok = False
        seal_ok = None
        if self.sealed and self.signed_attachment_id and self.signed_attachment_id.datas:
            seal_ok = self.env["bf.sign.seal"].verify_pdf(
                base64.b64decode(self.signed_attachment_id.datas))
        return {"chain_ok": chain_ok, "content_ok": content_ok,
                "tsa_ok": tsa_ok, "seal_ok": seal_ok}

    def action_share_verify_link(self):
        """Open a composer prefilled with the verification link.

        Deliberately does **not** mint a token on the fly. A request finalized
        before the verification page existed carries none, and creating one here
        would quietly alter a signed record to make a button work. The document
        and its proof are unaffected either way — they are verified from the
        form, through "Vérifier l'intégrité" — so the honest move is to say so.
        """
        self.ensure_one()
        if self.state != "signed":
            raise UserError(_("La vérification n'est disponible que pour une demande signée."))
        if not self.verify_token:
            raise UserError(_(
                "Ce document a été scellé avant l'existence de la page de "
                "vérification publique : il ne porte donc pas de lien à partager. "
                "Sa preuve reste entière et se contrôle ici même, par « Vérifier "
                "l'intégrité »."))
        url = self._verify_url()
        body = Markup(
            "<p>Bonjour,</p>"
            "<p>Vous pouvez vérifier vous-même l'origine et l'intégrité du document "
            "<strong>%(name)s</strong> à l'adresse suivante&nbsp;:</p>"
            "<p><a href=\"%(url)s\">%(url)s</a></p>"
            "<p>La page rejoue les contrôles à chaque visite. Vous pouvez aussi y "
            "déposer votre propre exemplaire pour le comparer&nbsp;: le fichier est "
            "vérifié dans votre navigateur et n'est ni transmis, ni conservé.</p>"
        ) % {"name": escape(self.name or ""), "url": escape(url)}
        return {
            "type": "ir.actions.act_window",
            "name": _("Partager le lien de vérification"),
            "res_model": "mail.compose.message",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_model": self._name,
                "default_res_ids": self.ids,
                "default_composition_mode": "comment",
                "default_subject": _("Vérification du document %s") % self.name,
                "default_body": body,
            },
        }

    def action_verify_integrity(self):
        self.ensure_one()
        if self.state != "signed":
            raise UserError(_("La vérification n'est disponible que pour une demande signée."))
        res = self._verify_integrity()
        ok = (res["chain_ok"] and res["content_ok"]
              and res["tsa_ok"] is not False and res["seal_ok"] is not False)
        lines = [
            _("Chaîne du journal : %s") % (_("intacte") if res["chain_ok"] else _("ALTÉRÉE")),
            _("Document scellé : %s") % (_("conforme") if res["content_ok"] else _("ALTÉRÉ")),
        ]
        if res["tsa_ok"] is None:
            lines.append(_("Horodatage RFC 3161 : non utilisé"))
        else:
            # We check the timestamp's messageImprint matches hash_stamped and the
            # request was granted — not the TSA's CMS signature chain (palier 2).
            lines.append(_("Horodatage RFC 3161 : %s") % (
                _("empreinte concordante") if res["tsa_ok"] else _("NON CONCORDANTE")))
        if res["seal_ok"] is None:
            lines.append(_("Sceau numérique : non utilisé"))
        else:
            lines.append(_("Sceau numérique (PAdES) : %s") % (
                _("valide") if res["seal_ok"] else _("INVALIDE")))
        title = _("Intégrité confirmée") if ok else _("Problème d'intégrité")
        # Un `str` passé à `message_post` est du TEXTE pour Odoo 18,
        # qui l'échappe — le fil montrait les balises. `Markup % …` et
        # `Markup.join` échappent chaque morceau, et rien d'autre.
        self.message_post(body=Markup("<strong>%s</strong><br/>%s") % (
            title, Markup("<br/>").join(lines)))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": title,
                "message": " · ".join(lines),
                "type": "success" if ok else "danger",
                "sticky": True,
            },
        }

    # ── Signing flow (called from the public controller, per signer) ─────────
    def register_signer_view(self, signer, ip=None, user_agent=None):
        self.ensure_one()
        now = fields.Datetime.now()
        vals = {"last_viewed_on": now, "view_count": (signer.view_count or 0) + 1}
        if not signer.first_viewed_on:
            vals["first_viewed_on"] = now
        if signer.state == "pending":
            vals["state"] = "viewed"
        signer.sudo().write(vals)
        self.env["bf.sign.log"].sudo()._append(
            self, "viewed", actor=signer.email, ip_address=ip, user_agent=user_agent,
            identity_method=signer._identity_method(), note=_("Signataire : %s") % signer.name)

    def _apply_field_values(self, signer, field_values):
        """Validate and store the values a signer typed into their fillable pads.

        ``field_values`` maps str(field_id) -> value (from the public form).
        Only the signer's own ``fill_mode='signer'`` fields are considered.
        """
        self.ensure_one()
        max_len = int(self.env["ir.config_parameter"].sudo().get_param(
            "bf_sign.max_field_chars", "200") or 200)
        for f in signer.field_ids.filtered(
                lambda x: x.field_type in VALUE_TYPES and x.fill_mode == "signer"):
            raw = (field_values.get(str(f.id)) or "").strip()
            if f.field_type == "checkbox":
                # An unchecked box posts nothing at all, so absence is the value.
                checked = raw.lower() in ("1", "on", "true", "oui", "yes")
                if f.required and not checked:
                    raise UserError(_("Veuillez cocher toutes les cases obligatoires."))
                f.filled_value = "on" if checked else ""
                continue
            if not raw:
                if f.required:
                    raise UserError(_("Veuillez remplir tous les champs obligatoires."))
                f.filled_value = ""
                continue
            if len(raw) > max_len:
                raise UserError(_("Une valeur saisie dépasse la longueur maximale."))
            if f.field_type == "date":
                try:
                    fields.Date.to_date(raw)
                except (ValueError, TypeError):
                    raise UserError(_("Format de date invalide (attendu AAAA-MM-JJ)."))
            elif f.field_type == "number":
                cleaned = raw.replace(",", ".")
                for space in _NUM_SPACES:
                    cleaned = cleaned.replace(space, "")
                try:
                    float(cleaned)
                except (ValueError, TypeError):
                    raise UserError(_("Valeur numérique invalide : %s") % raw)
            elif f.field_type == "email" and not EMAIL_RE.match(raw):
                raise UserError(_("Adresse courriel invalide : %s") % raw)
            elif f.field_type == "select":
                # The pad exists to constrain the answer; accepting anything
                # else would make the constraint decorative.
                if raw not in f._options_list():
                    raise UserError(_("Choix invalide pour « %s » : %s")
                                    % (f._marker_label(), raw))
            elif f.field_type == "cells" and f.cell_count > 0 \
                    and len(raw) > f.cell_count:
                raise UserError(_(
                    "« %s » compte %s cases, la valeur en demande %s.")
                    % (f._marker_label(), f.cell_count, len(raw)))
            # La valeur est aussi apposée par ses recopies. Une rangée de cases
            # plus courte la tronquerait au scellement (« H0H 0H0 » dans 6 cases
            # donnait « H0H 0H ») : refusée ici, où la personne la corrige.
            for cible in f.copy_target_ids.filtered(
                    lambda t: t.field_type == "cells" and t.cell_count > 0):
                if len(raw) > cible.cell_count:
                    raise UserError(_(
                        "« %(champ)s » est repris dans %(n)s cases (page %(page)s), la "
                        "valeur en demande %(long)s. Raccourcissez-la (sans espace, "
                        "par exemple).",
                        champ=f._marker_label(), n=cible.cell_count,
                        page=cible.page, long=len(raw)))
            f.filled_value = raw

    def register_signer_signature(self, signer, signature_b64, initials_b64,
                                  consent, ip=None, user_agent=None, field_values=None):
        """Record one signer's signature. Triggers finalize when all have signed."""
        self.ensure_one()
        if not self._signer_can_sign(signer):
            raise UserError(_("Vous ne pouvez pas signer cette demande pour le moment."))
        # Avant toute écriture. Le contrôleur rend ce refus sur la page
        # et valide la transaction : refuser plus loin (au scellement) laisserait
        # un signataire « Signé » sur un document qui ne sera jamais scellé.
        if not self._document_intact():
            raise UserError(_(
                "Le document a changé depuis son envoi : la signature est refusée. "
                "Prévenez l'expéditeur, qui doit remettre la demande en brouillon "
                "et la renvoyer."))
        if not consent:
            raise UserError(_("Le consentement est requis pour signer."))
        # Validate the drawn images BEFORE marking the signer as signed, so a
        # malformed payload fails on the signing page rather than crashing
        # finalize after the fact.
        self._validate_signature_png(signature_b64, _("signature"))
        if initials_b64:
            self._validate_signature_png(initials_b64, _("paraphe"))
        # Validate + store the values the signer typed into their fillable fields.
        self._apply_field_values(signer, field_values or {})
        if self.expiry_date and self.expiry_date < fields.Datetime.now():
            self.state = "expired"
            self.env["bf.sign.log"]._append(self, "expired", actor=signer.email, ip_address=ip)
            raise UserError(_("Ce lien de signature a expiré."))

        now = fields.Datetime.now()
        vals = {
            "signature_image": signature_b64,
            "consent_given": True,
            "consent_timestamp": now,
            "signed_on": now,
            "signer_ip": ip,
            "signer_user_agent": user_agent,
            "state": "signed",
        }
        if initials_b64:
            vals["initials_image"] = initials_b64
        signer.write(vals)

        Log = self.env["bf.sign.log"]
        identity = signer._identity_method()
        Log._append(self, "consented", actor=signer.email, ip_address=ip,
                    user_agent=user_agent, identity_method=identity,
                    note=self.consent_text)
        Log._append(self, "signed", actor=signer.email, ip_address=ip,
                    user_agent=user_agent, identity_method=identity,
                    hash_before=self.hash_original,
                    note=_("Signataire : %s") % signer.name)
        self._post_sign_progress()
        return True

    def register_signer_refusal(self, signer, reason=None, ip=None, user_agent=None):
        """Record a signer declining to sign — the whole request is refused."""
        self.ensure_one()
        if self.state not in ("sent", "in_progress"):
            raise UserError(_("Cette demande ne peut être refusée dans son état actuel."))
        if signer.state == "signed":
            raise UserError(_("Vous avez déjà signé cette demande."))
        signer.write({"state": "refused"})
        self.state = "refused"
        note = (_("Refusé par %s. Motif : %s") % (signer.name, reason)) if reason \
            else _("Refusé par %s.") % signer.name
        self.env["bf.sign.log"]._append(
            self, "refused", actor=signer.email, ip_address=ip, user_agent=user_agent,
            identity_method="email_link_token", note=note)
        # L'`email_to` du gabarit ne nomme que le créateur, et une
        # demande née d'un parcours public est créée par l'usager public, qui
        # n'a pas d'adresse — le refus ne partait alors à personne. Même choix
        # de destinataires que l'avis de signature, et dans la langue de
        # chacun. Un envoi qui échoue ne doit pas défaire le refus lui-même.
        try:
            with self.env.cr.savepoint():
                self._notify_internal("bf_sign.mail_template_sign_refused")
        except Exception as exc:  # noqa: BLE001
            _logger.warning(
                "bf_sign: avis interne de refus non parti pour %s : %s",
                self.name, exc)
        self._sign_call_source_hook("_sign_on_refused", signer, reason)
        return True

    def _post_sign_progress(self):
        self.ensure_one()
        if all(s.state == "signed" for s in self.signer_ids):
            self._finalize()
        else:
            self.state = "in_progress"
            if self.signing_order == "sequential":
                nxt = self._current_turn_signer()
                if nxt:
                    self._email_signer(nxt)
                    # The hand-off is a real outbound invitation and belongs in
                    # the trail like any other. Without it the journal shows a
                    # signature followed by nothing, and the only trace that the
                    # next signer was ever reached is their `invited_on` stamp —
                    # a field, not an entry in the chained, immutable trail.
                    self.env["bf.sign.log"]._append(
                        self, "sent", actor="system", identity_method="system",
                        note=_("Invitation envoyée à %s (%s) : son tour de signer "
                               "(ordre séquentiel).") % (nxt.name, nxt.email))

    def _finalize(self):
        """Seal the document once all signers have signed."""
        self.ensure_one()
        if self.state == "signed":
            return
        # Serialize concurrent "last signer" submissions (parallel signing): take
        # a row lock and re-read the authoritative state from the cursor (not the
        # ORM cache) so the document is finalized exactly once — no double
        # attachments, no double completion email.
        self.env.cr.execute(
            "SELECT state FROM bf_sign_request WHERE id = %s FOR UPDATE", (self.id,))
        row = self.env.cr.fetchone()
        if row and row[0] == "signed":
            return

        original_bytes = base64.b64decode(self.document_file)
        self.invalidate_recordset(["signer_ids", "field_ids", "log_ids"])

        # Every signed document gets a verification link, whether or not a QR is
        # printed on it: the preparer can share the URL, and the Proof tab shows
        # it. The QR only makes the same link scannable off paper.
        self._ensure_verify_token()
        # The QR is stamped by the same pass, so a request with no pad at all
        # still goes through it when the QR is on.
        stamped_bytes = (
            self._stamp_document(original_bytes)
            if (self.field_ids or self.verify_qr) else original_bytes)
        hash_stamped = self._sha256_hex(stamped_bytes)

        # Trusted timestamp BEFORE rendering the certificate, so the certificate
        # (which gets baked into the sealed PDF) can actually display the RFC 3161
        # stamp. The token covers the stamped content (hash_stamped), not the
        # final bundle — a certificate embedded in a PDF cannot timestamp that
        # same PDF. ``hash_signed`` (logged + re-derivable) covers the assembly.
        self.hash_stamped = hash_stamped
        if self._tsa_enabled():
            self._request_tsa_timestamp(stamped_bytes)

        # La date de scellement s'écrivait après le rendu du
        # certificat, qui sortait donc avec « Finalisé le » vide (tous les
        # certificats scellés jusque-là). Elle s'écrit avant, une seule fois.
        finalized_on = fields.Datetime.now()
        self.write({"signed_on": finalized_on, "cert_times_utc": True})

        # The certificate is always produced and kept as its own attachment.
        # ``append_certificate`` only decides whether it is also bound into the
        # signed document, so turning it off costs nothing in evidence.
        try:
            cert_pdf, _ext = self.env["ir.actions.report"]._render_qweb_pdf(
                CERTIFICATE_REPORT, self.ids)
        except Exception:
            # Le contrôleur rend l'erreur sans annuler la transaction : une demande
            # non scellée ne doit pas garder une date de scellement.
            self.write({"signed_on": False, "cert_times_utc": False})
            raise
        signed_pdf = merge_pdf([stamped_bytes, cert_pdf]) \
            if self.append_certificate else stamped_bytes

        # Digital seal (PAdES/PKCS#7) — DocuSeal-style tamper-proof signature.
        # Done last so it covers the whole sealed bundle; the TSA timestamp (if
        # enabled) is embedded inside the signature.
        sealed = False
        if self._seal_enabled():
            try:
                tsa = self.env["ir.config_parameter"].sudo().get_param(
                    "bf_sign.tsa_url") if self._tsa_enabled() else None
                signed_pdf = self.env["bf.sign.seal"].seal_pdf(
                    signed_pdf,
                    reason=_("Document signé via %s") % (self.company_id.name or ""),
                    location=self.company_id.name or "",
                    tsa_url=tsa)
                sealed = True
            except Exception as exc:  # noqa: BLE001
                _logger.warning("bf_sign: PDF seal failed for %s: %s", self.name, exc)
        hash_signed = self._sha256_hex(signed_pdf)

        signed_name = self._signed_filename()
        # res_field et public explicites : le contrôleur tourne en sudo avec l'uid
        # du dernier signataire, dont les défauts personnels s'appliqueraient sinon.
        att_signed = self.env["ir.attachment"].create({
            "name": signed_name, "datas": base64.b64encode(signed_pdf),
            "res_model": self._name, "res_id": self.id, "mimetype": "application/pdf",
            "res_field": False, "public": False})
        att_cert = self.env["ir.attachment"].create({
            "name": "Certificat - %s.pdf" % self.name, "datas": base64.b64encode(cert_pdf),
            "res_model": self._name, "res_id": self.id, "mimetype": "application/pdf",
            "res_field": False, "public": False})
        self.write({
            "signed_attachment_id": att_signed.id,
            "certificate_attachment_id": att_cert.id,
            "hash_signed": hash_signed,
            "signed_on": finalized_on,
            "state": "signed",
            "sealed": sealed,
        })

        self.env["bf.sign.log"]._append(
            self, "finalized", actor="system",
            hash_before=self.hash_original, hash_after=hash_signed,
            note=_("Document scellé (%d signataire(s) + certificat).") % len(self.signer_ids))

        self.message_post(
            body=_("Document signé par tous les signataires. Empreinte SHA-256 : %s") % hash_signed,
            attachment_ids=[att_signed.id, att_cert.id])
        template = self.env.ref("bf_sign.mail_template_sign_completed", raise_if_not_found=False)
        # La copie se calcule ICI et surcharge celle du gabarit.
        # Elle n'est pas écrite DANS le gabarit : `noupdate` fait survivre une
        # valeur de données à tout retour arrière du code, et un `email_cc` qui
        # appellerait une méthode du module ferait alors échouer le rendu, donc
        # `send_mail`, donc `_finalize` — plus un seul courriel de signature,
        # ni aux signataires ni à l'interne, et une erreur au signataire sur une
        # signature pourtant scellée.
        copie = self._notice_completion_cc()
        if template:
            template.send_mail(self.id, force_send=True, email_values={
                "attachment_ids": [(6, 0, [att_signed.id, att_cert.id])],
                "email_cc": copie})
        self._notify_source_signed()
        # Le message ci-dessus est une note interne (aucun abonné
        # notifié), et le gabarit « Document signé » n'atteint que les
        # signataires et qui son `email_cc` nomme, lu et non supposé.
        # Une demande née d'un parcours public est créée par l'usager public :
        # personne à l'interne n'apprenait alors que le document était signé.
        # Comme `_notify_source_signed`, un avis ne doit jamais faire tomber
        # une signature déjà scellée.
        try:
            with self.env.cr.savepoint():
                self._notify_internal(
                    "bf_sign.mail_template_sign_completed_internal",
                    attachment_ids=[att_signed.id, att_cert.id],
                    deja=self._notice_already_served(template, email_cc=copie))
        except Exception as exc:  # noqa: BLE001
            _logger.warning(
                "bf_sign: avis interne de signature non parti pour %s : %s",
                self.name, exc)

    def _sign_source_record(self):
        """Resolve the source record (res_model/res_id) this request was created
        from, or ``None``. res_model/res_id are user-settable via RPC, so the
        record is only returned when the request creator could actually write it
        — never let a sudo finalize touch an arbitrary record."""
        self.ensure_one()
        source = self._sign_source_model()
        if source is None:
            return None
        record = source.sudo().browse(self.res_id).exists()
        if not record:
            return None
        try:
            record.with_user(self.create_uid).check_access("write")
        except Exception:  # noqa: BLE001 — fail closed on any access error
            return None
        return record

    # ── Avis aux personnes internes ─────────────────────────────────────────
    @staticmethod
    def _notice_email_key(adresse):
        """Une adresse ramenée à ce qui permet de dire « c'est la même ».

        Elle arrive parfois habillée : sur une base réelle, le contact de
        `__system__` porte littéralement `"Nom" <adresse>` dans son champ
        `email`. Comparer les
        chaînes brutes ferait passer deux fois la même personne.
        """
        return email_normalize(adresse or "") or (adresse or "").strip().lower()

    def _notice_completion_cc(self):
        """L'adresse en copie du courriel « Document signé ».

        Le créateur, QUAND c'est une personne interne joignable. `__system__`
        n'en est pas une, et son contact porte souvent l'adresse
        générique des soumissions de formulaire : une demande créée par un cron,
        par un assistant ou par un script copiait donc une boîte collective,
        et cette copie passait pour « le demandeur est averti ». Qui n'est pas
        en copie ici reçoit l'avis interne, qui sait à qui écrire.

        ⚠️ Appelée depuis `_finalize`, jamais depuis le gabarit : voir le
        commentaire de l'appel, et `data/bf_sign_mail_template.xml`.
        """
        self.ensure_one()
        joignable = self._notice_user_reachable(self.sudo().create_uid)
        return ",".join(joignable.mapped("partner_id.email"))

    def _notice_already_served(self, template, email_cc=None):
        """Les adresses que ``template`` atteint pour cette demande.

        **Rendues, pas supposées**, pour tout ce que le locataire maîtrise :
        `email_to` est une expression du gabarit, et les gabarits sont
        `noupdate`, donc une montée ne la réécrit jamais et elle peut avoir été
        changée. Écrire ici « le gabarit écrit aux signataires » serait vrai
        chez nous et faux chez qui l'a redirigé.

        ``email_cc`` nomme la copie RÉELLEMENT posée à l'envoi quand l'appelant
        la surcharge (`_notice_completion_cc`) : c'est elle qui part, pas celle
        du gabarit.
        """
        self.ensure_one()
        if not template:
            # 🔴 Un gabarit qui n'existe pas n'atteint PERSONNE, donc rien n'est
            # « déjà servi ». Rendre la copie calculée ici écartait le créateur
            # d'un avis que rien ne lui avait envoyé : `_finalize` n'envoie le
            # courriel « Document signé » que `if template`. Mesuré, gabarit
            # supprimé et créateur interne joignable : zéro courriel, personne
            # d'avisé. C'est le défaut d'origine rejoué par son correctif.
            return []
        adresses = []
        champs = ["email_to"] if email_cc is not None else ["email_to", "email_cc"]
        for champ in champs:
            try:
                rendu = template.sudo()._render_field(champ, self.ids)[self.id]
            except Exception as exc:  # noqa: BLE001 (au pire, un avis en double)
                _logger.warning(
                    "bf_sign: %s du gabarit %s illisible pour %s : %s",
                    champ, template.id, self.name, exc)
                continue
            adresses.extend(email_split(rendu or ""))
        if email_cc is not None:
            adresses.extend(email_split(email_cc or ""))
        return adresses

    def _notice_signers_label(self):
        """Les signataires, tels qu'un avis interne les nomme.

        Le nom et l'adresse, et l'adresse SEULE quand le nom n'est que
        l'adresse : le parcours public nomme souvent un signataire par son
        courriel, et l'avis répétait alors deux fois la même chaîne.
        """
        self.ensure_one()
        noms = []
        for signer in self.signer_ids:
            nom = (signer.name or "").strip()
            courriel = (signer.email or "").strip()
            if nom and courriel and nom.lower() != courriel.lower():
                noms.append(f"{nom} ({courriel})")
            elif nom or courriel:
                noms.append(nom or courriel)
        return ", ".join(noms)

    def _notice_source_label(self):
        """L'enregistrement d'où vient la demande, nommé, ou une chaîne vide.

        Le modèle source peut se nommer autrement que par son `display_name` :
        l'entente d'un transfert sécurisé est portée par la ligne d'audience,
        dont le nom affiché est l'identité du VISITEUR, pas ce qui attend la
        signature. Un modèle qui déclare `_sign_notice_label` tranche lui-même.

        Lu en sudo : l'avis part depuis le parcours public, dont la session
        n'a le droit de lire ni un devis ni un transfert.
        """
        self.ensure_one()
        source = self._sign_source_record_for_notice()
        if source is None:
            return ""
        try:
            if hasattr(source, "_sign_notice_label"):
                return source._sign_notice_label(self) or ""
            return source.display_name or ""
        except Exception:  # noqa: BLE001 (un nom manquant ne retient pas l'avis)
            return ""

    def _sign_source_record_for_notice(self):
        """La source, lue en sudo, dans le seul but de NOMMER qui aviser.

        ``_sign_source_record`` exige en plus un droit d'écriture au nom du
        créateur : une demande née d'un parcours public est créée par l'usager
        public, qui n'écrit nulle part, et la source y est donc toujours
        ``None``. C'est précisément le cas où personne à l'interne n'apprenait
        qu'un document avait été signé.

        Ici on ne fait que LIRE, et le seul usage de ce qu'on lit est d'appeler
        ``_sign_notice_users`` : ``res_model``/``res_id`` s'écrivent par RPC,
        donc un modèle qui ne déclare pas ce crochet ne désigne personne, et
        pointer une demande sur un enregistrement quelconque ne peut pas faire
        partir un avis, ni ses pièces, vers le responsable de celui-là.
        """
        self.ensure_one()
        source = self._sign_source_model()
        if source is None:
            return None
        return source.sudo().browse(self.res_id).exists() or None

    def _sign_source_model(self):
        """Le modèle que `res_model` nomme, s'il a une table, sinon ``None``.

        `res_model` est du texte libre qu'un usager de la signature peut écrire
        par RPC. Un modèle ABSTRAIT ou TRANSITOIRE y passe le simple test
        d'existence, puis la première lecture lève `UndefinedTable` (mesuré :
        `relation "mail_thread" does not exist`). Cette erreur-là est une erreur
        de BASE : elle empoisonne le curseur, donc elle emporterait la signature
        scellée, qui est écrite avant.
        """
        self.ensure_one()
        if not (self.res_model and self.res_id) or self.res_model not in self.env:
            return None
        modele = self.env[self.res_model]
        if modele._abstract or modele._transient:
            return None
        return modele

    @api.model
    def _notice_user_reachable(self, users):
        """Les personnes internes joignables parmi ``users``.

        Écartés : les comptes de partage (portail, usager public), les comptes
        désactivés, ceux dont le contact n'a pas d'adresse, et `__system__`
        (uid 1), qui n'est pas quelqu'un. Ce dernier compte porte souvent
        l'adresse générique des soumissions de formulaire : le retenir ferait
        partir l'avis vers une boîte collective et, pire, il court-circuiterait
        la question posée à l'enregistrement source.
        """
        return users.filtered(
            lambda u: u.id != SUPERUSER_ID and u.active and not u.share
            and u.partner_id.email)

    def _internal_notice_users(self):
        """Les personnes internes qui répondent de cette demande.

        Le créateur quand c'est une personne interne joignable ; sinon le
        responsable que l'enregistrement source désigne lui-même.
        """
        self.ensure_one()
        interne = self._notice_user_reachable
        users = interne(self.sudo().create_uid)
        if users:
            return users
        source = self._sign_source_record_for_notice()
        if source is None or not hasattr(source, "_sign_notice_users"):
            return self.env["res.users"]
        try:
            with self.env.cr.savepoint():
                return interne(source._sign_notice_users(self))
        except Exception as exc:  # noqa: BLE001 (un avis ne casse pas une signature)
            _logger.warning(
                "bf_sign: _sign_notice_users a échoué pour %s (%s,%s) : %s",
                self.name, self.res_model, self.res_id, exc)
            return self.env["res.users"]

    def _notify_internal(self, template_xmlid, attachment_ids=(), deja=()):
        """Avise par courriel, nominativement, les personnes internes.

        Un courriel ADRESSÉ, et non une notification du fil : le message posé
        au fil à la finalisation est une note interne, qui ne notifie aucun
        abonné, et le passer en commentaire ne tiendrait pas davantage :
        un avis de fil ne part par courriel que si le destinataire a réglé ses
        notifications sur « courriel », et les usagers internes
        sont souvent tous à « cloche ». Le courriel adressé
        part dans tous les cas.

        ``deja`` nomme les adresses que le gabarit de l'événement atteint déjà
        (les signataires, le créateur en copie) : elles ne reçoivent pas un
        second avis. ``auto_delete`` reste faux : un échec SMTP doit rester
        lisible, pas disparaître avec le message.
        """
        self.ensure_one()
        template = self.env.ref(template_xmlid, raise_if_not_found=False)
        if not template:
            return self.env["res.users"]
        servis = {self._notice_email_key(e) for e in deja} - {"", False}
        users = self._internal_notice_users().filtered(
            lambda u: self._notice_email_key(u.partner_id.email) not in servis)
        if not users:
            return users
        tmpl = template.sudo()
        company = self.company_id or self.env.company
        pieces = [(6, 0, [a for a in attachment_ids if a])]
        for user in users:
            lang = user.lang or self.env.context.get("lang") or "fr_CA"
            body = tmpl._render_field("body_html", self.ids, set_lang=lang)[self.id]
            subject = tmpl._render_field("subject", self.ids, set_lang=lang)[self.id]
            if tmpl.email_layout_xmlid:
                body = dress_mail_body(self.env, body, company, record=self, lang=lang,
                                       layout=tmpl.email_layout_xmlid)
            # RENDU, comme le ferait `send_mail` : `tmpl.email_from` est une
            # expression, et la poser telle quelle ferait partir un courriel
            # dont l'expéditeur est littéralement « {{ … }} ».
            expediteur = tmpl._render_field("email_from", self.ids,
                                            set_lang=lang)[self.id]
            vals = {
                "subject": subject,
                "email_to": user.partner_id.email_formatted,
                # `body` AUSSI : `mail.mail` hérite de `mail.message`, et
                # `send_mail_batch` recopie `body_html` dans `body`. Sans lui,
                # l'avis est bien rattaché à la demande mais son entrée au fil
                # est BLANCHE (mesuré : 0 caractère contre 9 005 pour le
                # courriel « Document signé » du même scellement).
                "body": body,
                "body_html": body,
                "model": self._name,
                "res_id": self.id,
                "attachment_ids": pieces,
                "auto_delete": False,
            }
            # Posée seulement si le gabarit en rend une, exactement comme
            # `send_mail_batch`, qui RETIRE la clé quand elle est vide. Deux
            # raisons de ne pas inventer de repli ici, mesurées à l'essai :
            # `email_from: False` écrit explicitement EMPÊCHE `mail.mail` de
            # chercher l'adresse lui-même (clé absente : « Nom
            # <adresse@…> » ; clé à False : False), et
            # `company.email_formatted` n'est jamais vide — une société sans
            # adresse rend `"Nom" <>`, une adresse sans adresse.
            if expediteur:
                vals["email_from"] = expediteur
            self.env["mail.mail"].sudo().create(vals).send()
        return users

    def _sign_call_source_hook(self, hook, *args):
        """Call a ``bf.sign.mixin`` lifecycle hook on the source record.

        Wrapped in a savepoint: these hooks run inside the signature transaction
        (``_finalize`` holds a row lock), so an override raising a database error
        would otherwise poison the cursor and roll back the sealed document
        itself. A failure is reported in the source's chatter, not just the log —
        a quotation silently left in draft after a valid signature is exactly the
        failure nobody notices."""
        self.ensure_one()
        record = self._sign_source_record()
        if not record or not hasattr(record, hook):
            return
        try:
            with self.env.cr.savepoint():
                getattr(record, hook)(self, *args)
        except Exception as exc:  # noqa: BLE001
            _logger.warning(
                "bf_sign: source hook %s failed for %s (%s,%s): %s",
                hook, self.name, self.res_model, self.res_id, exc)
            try:
                with self.env.cr.savepoint():
                    record.message_post(body=_(
                        "Signature %(ref)s : le suivi automatique de ce document a "
                        "échoué (%(hook)s). La signature elle-même est valide et "
                        "conservée ; l'état de ce document n'a pas été mis à jour et "
                        "demande une intervention manuelle. Détail : %(err)s",
                        ref=self.name, hook=hook, err=exc))
            except Exception:  # noqa: BLE001
                pass

    def _notify_source_signed(self):
        """Post the signed document back to the source record (res_model/res_id),
        when the request was created from one. Attaches the signed PDF +
        certificate and a chatter note, then calls the model's ``_sign_on_signed``
        hook (a no-op unless the model opts in). Failures are logged, never raised
        (must not break finalization)."""
        self.ensure_one()
        if not (self.res_model and self.res_id and self.signed_attachment_id):
            return
        try:
            record = self._sign_source_record()
            if not record or not hasattr(record, "message_post"):
                return
            new_atts = self.env["ir.attachment"].sudo()
            for att in (self.signed_attachment_id, self.certificate_attachment_id):
                if att:
                    new_atts |= att.sudo().copy({
                        "res_model": record._name, "res_id": record.id})
            record.message_post(
                body=_("Document signé électroniquement (%(n)s signataire(s)) — "
                       "empreinte SHA-256 : %(h)s",
                       n=len(self.signer_ids), h=self.hash_signed or ""),
                attachment_ids=new_atts.ids)
            self._sign_call_source_hook("_sign_on_signed")
        except Exception as exc:  # noqa: BLE001
            _logger.warning(
                "bf_sign: source notify failed for %s (%s,%s): %s",
                self.name, self.res_model, self.res_id, exc)

    def _signed_filename(self):
        base = (self.document_filename or self.name or "document")
        if base.lower().endswith(".pdf"):
            base = base[:-4]
        return "%s - signé.pdf" % base

    # ── Stamping engine ──────────────────────────────────────────────────────
    def _stamp_document(self, original_bytes, only_fields=None, with_qr=True):
        """Overlay each placed field onto the document at its page/coordinates.

        Coordinates are fractions of the page from the top-left; we convert to
        PDF's bottom-left origin per page using each page's media box.

        ``only_fields`` restricts the marks to those pads and ``with_qr=False``
        leaves the verification QR off: both serve the signing preview
        (`_signing_preview`), which is never sealed nor stored.
        """
        self.ensure_one()
        from PyPDF2 import PdfReader, PdfWriter
        from reportlab.pdfgen import canvas
        from reportlab.lib.utils import ImageReader

        reader = PdfReader(io.BytesIO(original_bytes))
        writer = PdfWriter()
        # 🔴 La page se résout ICI, contre le document réellement apposé, comme
        # `_qr_pages_for` juste en dessous. Lire `f.page` en direct laissait un
        # pavé hors document n'être JAMAIS atteint par la boucle des pages :
        # aucune marque sur le papier, aucune erreur, aucune trace. Mesuré le
        # 2026-09-21 : un pavé page 12 sur un document de 3 pages apposait
        # 0 image là où un pavé valide en appose 1.
        nb_pages = len(reader.pages)
        fields_by_page = {}
        for f in (self.field_ids if only_fields is None else only_fields):
            fields_by_page.setdefault(f.effective_page(nb_pages), []).append(f)

        qr_pages = set()
        if self.verify_qr and with_qr:
            self._ensure_verify_token()
            qr_pages = self._qr_pages_for(len(reader.pages))

        for idx, page in enumerate(reader.pages, start=1):
            page_fields = fields_by_page.get(idx)
            wants_qr = idx in qr_pages
            if page_fields or wants_qr:
                pw = float(page.mediabox.width)
                ph = float(page.mediabox.height)
                buf = io.BytesIO()
                c = canvas.Canvas(buf, pagesize=(pw, ph))
                for f in page_fields or ():
                    x = f.pos_x * pw
                    w = max(f.width * pw, 1.0)
                    h = max(f.height * ph, 1.0)
                    y = ph - (f.pos_y * ph) - h  # top-origin → bottom-origin
                    self._draw_field(c, f, x, y, w, h, ImageReader)
                if wants_qr:
                    self._draw_verify_qr(c, pw, ph)
                c.save()
                buf.seek(0)
                page.merge_page(PdfReader(buf).pages[0])
            writer.add_page(page)

        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()

    def _signing_preview_fields(self, signer):
        """Pads already settled by the OTHER signers, as ``signer`` should see them.

        En ordre séquentiel, la page de signature servait le PDF d'origine. Ce
        que le premier signataire avait saisi (un organisme remplit la page 1
        d'un formulaire, la personne concernée signe la page 2) n'apparaissait
        qu'au document final : la personne signait sans voir ce qu'elle signait.

        Retenus, en ordre SÉQUENTIEL seulement : les pavés des signataires qui
        précèdent ``signer`` et ont signé, plus les siens s'il a déjà signé (la
        personne qui revient relit ses propres marques). Une saisie en cours n'est
        pas encore une valeur. En ordre parallèle, rien : personne ne précède
        personne, et un signataire n'a pas à lire ce qu'un autre a saisi (un NAS)
        avant que tous aient signé, ni s'il refuse ensuite.
        """
        self.ensure_one()
        if self.signing_order != "sequential":
            return self.env["bf.sign.field"]
        ordre = self.signer_ids.sorted("sequence")
        rang = {s.id: i for i, s in enumerate(ordre)}
        moi = rang.get(signer.id, -1)
        vus = ordre.filtered(lambda s: s.state == "signed" and (
            rang[s.id] < moi or s == signer))
        return self.field_ids.filtered(lambda f: f.signer_id in vus)

    def _signing_preview(self, signer):
        """Bytes of the document ``signer`` reviews on the signing page.

        The original when nobody else has signed yet; otherwise the original
        with the other signers' marks, without the verification QR (the
        document is not sealed). Built on request, never stored: the integrity
        check keeps comparing the ORIGINAL document with ``hash_original``.
        """
        self.ensure_one()
        original = base64.b64decode(self.document_file)
        settled = self._signing_preview_fields(signer)
        if not settled:
            return original
        try:
            return self._stamp_document(original, only_fields=settled, with_qr=False)
        except Exception:  # noqa: BLE001 — l'aperçu ne doit pas fermer la page
            # Le document reste signable : on sert l'original et on le dit au
            # journal, plutôt que d'empêcher la personne de lire ce qu'elle signe.
            _logger.exception("bf_sign: aperçu rempli impossible pour la demande %s",
                              self.id)
            return original

    @api.model
    def _public_l10n(self, lang="fr"):
        """Libellés des pages publiques, pour un rendu hors du contrôleur."""
        from ..controllers import i18n
        return {"page_lang": i18n.normalize(lang) or "fr", "L": i18n.strings(lang),
                "i18n_js": i18n.js_payload(lang), "vjs": i18n.js_payload(lang, "vjs")}

    @api.model
    def _watermark_pdf(self, pdf_bytes, main_text, band_text):
        """Chaque page marquée en travers (``main_text``) et d'un bandeau (``band_text``).

        Sert la copie de consultation : ce n'est pas une garantie
        cryptographique (un PDF se retouche), c'est ce qui empêche une copie de
        lecture de passer, de bonne foi, pour un exemplaire signé. Ce n'est
        jamais le document qu'on signe ni celui qu'on scelle.
        """
        from PyPDF2 import PdfReader, PdfWriter
        from reportlab.pdfgen import canvas

        reader = PdfReader(io.BytesIO(pdf_bytes))
        writer = PdfWriter()
        for page in reader.pages:
            # Ce que le lecteur voit : la zone de rognage (un scan rogné garde
            # sa mediabox entière), tournée selon /Rotate. On dessine dans ce
            # repère-là, pour que la marque et le bandeau soient droits et en bas
            # de la page affichée, pas d'une page couchée.
            media, box = page.mediabox, page.cropbox
            x0, y0 = float(box.left), float(box.bottom)
            bw, bh = float(box.width), float(box.height)
            rot = int(page.rotation or 0) % 360
            pw, ph = (bh, bw) if rot in (90, 270) else (bw, bh)
            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=(max(float(media.right), x0 + bw),
                                             max(float(media.top), y0 + bh)))
            c.translate(x0, y0)
            if rot == 90:
                c.translate(bw, 0)
                c.rotate(90)
            elif rot == 180:
                c.translate(bw, bh)
                c.rotate(180)
            elif rot == 270:
                c.translate(0, bh)
                c.rotate(270)
            # En travers, centré, à la taille qui tient dans la diagonale.
            c.saveState()
            c.setFillColorRGB(0.70, 0.15, 0.12)
            c.setFillAlpha(0.18)
            diag = (pw ** 2 + ph ** 2) ** 0.5
            size = 60.0
            while size > 14 and c.stringWidth(main_text, "Helvetica-Bold", size) > diag * 0.78:
                size -= 2
            c.translate(pw / 2.0, ph / 2.0)
            c.rotate(math.degrees(math.atan2(ph, pw)))
            c.setFont("Helvetica-Bold", size)
            c.drawCentredString(0, -size / 3.0, main_text)
            c.restoreState()
            # Bandeau lisible au bas de la page, même imprimée en gris.
            c.saveState()
            band_h = 18.0
            c.setFillColorRGB(1, 1, 1)
            c.setFillAlpha(0.85)
            c.rect(0, 0, pw, band_h, stroke=0, fill=1)
            c.setFillAlpha(1)
            c.setFillColorRGB(0.70, 0.15, 0.12)
            fsize = 8.0
            while fsize > 4 and c.stringWidth(band_text, "Helvetica-Bold", fsize) > pw - 16:
                fsize -= 0.5
            c.setFont("Helvetica-Bold", fsize)
            c.drawCentredString(pw / 2.0, (band_h - fsize) / 2.0 + 1, band_text)
            c.restoreState()
            c.save()
            buf.seek(0)
            page.merge_page(PdfReader(buf).pages[0])
            writer.add_page(page)
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()

    def _draw_field(self, c, field, x, y, w, h, ImageReader):
        signer = field.signer_id
        if field.field_type in ("signature", "initials"):
            data = signer.signature_image
            if field.field_type == "initials":
                data = signer.initials_image or signer.signature_image
            if data:
                img = ImageReader(io.BytesIO(base64.b64decode(data)))
                c.drawImage(img, x, y, width=w, height=h, mask="auto",
                            preserveAspectRatio=True, anchor="sw")
        elif field.field_type == "checkbox":
            self._draw_checkbox(c, field, x, y, w, h)
        elif field.field_type == "cells" and field.cell_count > 0:
            self._draw_cells(c, field, x, y, w, h)
        elif field.field_type in VALUE_TYPES:
            val = field._display_value()
            if val:
                self._draw_text(c, val, x, y, w, h)

    # Text is fitted to the pad instead of being drawn at a fixed 9 pt: a pad
    # resized in the placement editor now actually changes the stamped size, and
    # a value too long for its box is shortened rather than bleeding across the
    # page.
    _TEXT_FONT = "Helvetica"
    _TEXT_MIN_SIZE = 5.0
    _TEXT_MAX_SIZE = 14.0

    def _draw_text(self, c, value, x, y, w, h, padding=2.0):
        avail_w = max(w - 2 * padding, 1.0)
        size = min(max(h * 0.62, self._TEXT_MIN_SIZE), self._TEXT_MAX_SIZE)
        while size > self._TEXT_MIN_SIZE and \
                c.stringWidth(value, self._TEXT_FONT, size) > avail_w:
            size -= 0.5
        if c.stringWidth(value, self._TEXT_FONT, size) > avail_w:
            value = self._ellipsize(c, value, avail_w, size)
        c.setFont(self._TEXT_FONT, size)
        # Vertically centred on the pad, on the text baseline.
        c.drawString(x + padding, y + (h - size * 0.72) / 2.0, value)

    def _ellipsize(self, c, value, avail_w, size):
        ell = "…"
        if c.stringWidth(ell, self._TEXT_FONT, size) > avail_w:
            return ""
        while value and c.stringWidth(value + ell, self._TEXT_FONT, size) > avail_w:
            value = value[:-1]
        return value + ell if value else ell

    # ── Verification QR stamped on the document itself ────────────────────────
    # Drawn as vector geometry, not a rasterised image: a QR printed from a PNG
    # at PDF scale blurs at the module edges, which is exactly what makes a
    # scanner give up on a printed page.
    _QR_SIZE_PT = 52.0      # ≈18 mm, comfortably scannable on paper
    _QR_MARGIN_PT = 18.0
    _QR_CAPTION_PT = 5.5

    def _qr_pages_for(self, page_count):
        self.ensure_one()
        if self.verify_qr_pages == "all":
            return set(range(1, page_count + 1))
        if self.verify_qr_pages == "first":
            return {1}
        return {page_count}

    def _draw_verify_qr(self, c, page_w, page_h):
        """Stamp the verification QR in the configured corner of one page."""
        self.ensure_one()
        from reportlab.graphics import renderPDF
        from reportlab.graphics.barcode import qr
        from reportlab.graphics.shapes import Drawing

        url = self._verify_url()
        size = self._QR_SIZE_PT
        margin = self._QR_MARGIN_PT
        caption_h = self._QR_CAPTION_PT + 3.0
        left = self.verify_qr_position in ("bl", "tl")
        bottom = self.verify_qr_position in ("bl", "br")
        x = margin if left else page_w - margin - size
        y = (margin + caption_h) if bottom else page_h - margin - size

        # An opaque backing so the code stays scannable over existing content.
        pad = 3.0
        c.saveState()
        c.setFillColorRGB(1, 1, 1)
        c.setStrokeColorRGB(0.85, 0.86, 0.87)
        c.setLineWidth(0.5)
        c.rect(x - pad, y - caption_h, size + 2 * pad, size + caption_h + pad,
               stroke=1, fill=1)

        widget = qr.QrCodeWidget(url)
        bounds = widget.getBounds()
        w = bounds[2] - bounds[0]
        h = bounds[3] - bounds[1]
        drawing = Drawing(size, size, transform=[size / w, 0, 0, size / h, 0, 0])
        drawing.add(widget)
        renderPDF.draw(drawing, c, x, y)

        c.setFillColorRGB(0.35, 0.37, 0.38)
        c.setFont("Helvetica", self._QR_CAPTION_PT)
        c.drawCentredString(x + size / 2.0, y - caption_h + 2.0, "Vérifier l'authenticité")

        # The same target as the QR, as a clickable area covering the whole
        # card: on screen the document is read far more often than it is
        # printed, and holding a phone up to a monitor to scan a code you could
        # have clicked is a poor way to check a signature. reportlab's link
        # annotation is carried through PyPDF2's ``merge_page`` (verified), so
        # it needs no reconstruction on the destination page.
        c.linkURL(url, (x - pad, y - caption_h, x + size + pad, y + size + pad),
                  relative=0, thickness=0)
        c.restoreState()

    def _draw_cells(self, c, field, x, y, w, h):
        """One character per pre-printed box, centred in its own box.

        No box outlines are drawn: on an imported form the row of boxes is
        already printed on the page underneath, and stamping a second grid on
        top of it is what makes a converted document look forged rather than
        filled. The pad only contributes the characters.

        A value longer than the row is cut at the last box rather than spilling
        past it; the signing form already refuses one, so this only guards a
        fixed value typed by the preparer.
        """
        value = field._display_value()
        if not value:
            return
        n = field.cell_count
        value = value[:n]
        cw = w / float(n)
        size = min(max(min(h * 0.62, cw * 0.95), self._TEXT_MIN_SIZE),
                   self._TEXT_MAX_SIZE)
        c.setFont(self._TEXT_FONT, size)
        baseline = y + (h - size * 0.72) / 2.0
        for i, ch in enumerate(value):
            cx = x + i * cw + (cw - c.stringWidth(ch, self._TEXT_FONT, size)) / 2.0
            c.drawString(cx, baseline, ch)

    def _draw_checkbox(self, c, field, x, y, w, h):
        """A square box, sized to the pad, ticked when the pad reads as checked."""
        side = max(min(w, h) * 0.8, 4.0)
        bx = x + (w - side) / 2.0
        by = y + (h - side) / 2.0
        c.setLineWidth(max(side * 0.06, 0.6))
        c.rect(bx, by, side, side, stroke=1, fill=0)
        if field._is_checked():
            c.setLineWidth(max(side * 0.12, 0.8))
            c.line(bx + side * 0.20, by + side * 0.52,
                   bx + side * 0.42, by + side * 0.24)
            c.line(bx + side * 0.42, by + side * 0.24,
                   bx + side * 0.80, by + side * 0.76)

    # ── RFC 3161 trusted timestamp (optional, defensive) ─────────────────────
    def _request_tsa_timestamp(self, data_bytes):
        self.ensure_one()
        url = self.env["ir.config_parameter"].sudo().get_param(
            "bf_sign.tsa_url", "https://freetsa.org/tsr")
        try:
            import requests
            from asn1crypto import tsp, algos, core

            digest = hashlib.sha256(data_bytes).digest()
            req = tsp.TimeStampReq({
                "version": "v1",
                "message_imprint": tsp.MessageImprint({
                    "hash_algorithm": algos.DigestAlgorithm({"algorithm": "sha256"}),
                    "hashed_message": digest,
                }),
                "nonce": core.Integer(int.from_bytes(os.urandom(8), "big")),
                "cert_req": True,
            })
            resp = requests.post(url, data=req.dump(),
                                 headers={"Content-Type": "application/timestamp-query"},
                                 timeout=10)
            resp.raise_for_status()
            tsr = tsp.TimeStampResp.load(resp.content)
            if tsr["status"]["status"].native not in ("granted", "granted_with_mods"):
                return False
            self.write({
                "tsa_token": base64.b64encode(resp.content),
                "tsa_url": url,
                "tsa_timestamp": fields.Datetime.now(),
                "tsa_gentime": self._tsa_gentime(tsr),
            })
            self.env["bf.sign.log"]._append(
                self, "tsa_stamped", actor="system", identity_method="rfc3161",
                note=_("Horodatage RFC 3161 obtenu de %s") % url,
                hash_after=self._sha256_hex(data_bytes))
            return True
        except Exception as exc:  # noqa: BLE001
            _logger.warning("RFC 3161 timestamp failed for %s: %s", self.name, exc)
            return False

    @staticmethod
    def _tsa_tst_info(tsr):
        """Extract the TSTInfo structure from a parsed RFC 3161 TimeStampResp.

        Importing ``asn1crypto.tsp`` registers the id-ct-TSTInfo OID, so the
        encapsulated content auto-parses: ``.parsed`` yields the TSTInfo object
        (``.native`` would be an already-decoded dict, not byte string).
        """
        from asn1crypto import tsp  # noqa: F401  (registers TSTInfo OID)
        return tsr["time_stamp_token"]["content"]["encap_content_info"]["content"].parsed

    @api.model
    def _tsa_gentime(self, tsr):
        """The authoritative time attested by the TSA (genTime), as naive UTC."""
        try:
            gen = self._tsa_tst_info(tsr)["gen_time"].native
            if not gen:
                return False
            if gen.tzinfo is not None:
                gen = gen.astimezone(timezone.utc).replace(tzinfo=None)
            return gen
        except Exception:  # noqa: BLE001
            return False

    @api.model
    def _tsa_message_imprint_hex(self, tsr):
        """Hex of the digest the TSA actually timestamped (messageImprint)."""
        try:
            return self._tsa_tst_info(tsr)["message_imprint"]["hashed_message"].native.hex()
        except Exception:  # noqa: BLE001
            return ""

    # ── Cron ──────────────────────────────────────────────────────────────────
    @api.model
    def _cron_expire_requests(self):
        now = fields.Datetime.now()
        stale = self.search([
            ("state", "in", ("sent", "in_progress")),
            ("expiry_date", "!=", False), ("expiry_date", "<", now)])
        for rec in stale:
            rec.state = "expired"
            self.env["bf.sign.log"]._append(rec, "expired", actor="system")
        return True

    # ── Reminders ─────────────────────────────────────────────────────────────
    @api.model
    def _reminder_settings(self):
        ICP = self.env["ir.config_parameter"].sudo()

        def _int(key, fallback):
            try:
                return int(ICP.get_param(key, fallback) or fallback)
            except (TypeError, ValueError):
                return int(fallback)

        raw = ICP.get_param("bf_sign.reminder_days", "3,7") or "3,7"
        days = []
        for chunk in str(raw).replace(";", ",").split(","):
            chunk = chunk.strip()
            if chunk.isdigit() and int(chunk) > 0:
                days.append(int(chunk))
        return {
            "days": sorted(set(days)),
            "before_expiry_hours": _int("bf_sign.reminder_before_expiry_hours", 48),
            "max": _int("bf_sign.reminder_max", 3),
            "unopened_alert_days": _int("bf_sign.unopened_alert_days", 5),
        }

    def _reminder_due(self, signer, now, cfg):
        """Whether this signer is due for a reminder right now, and why.

        Returns a short reason string (used in the journal) or False. The rules
        are deliberately conservative: a signature request that nags is worse
        than one that is forgotten.
        """
        if not signer.invited_on:
            return False
        if signer.reminder_count >= cfg["max"]:
            return False
        # At most one reminder per signer per day, whatever the schedule says.
        if signer.last_reminder_on and (now - signer.last_reminder_on) < timedelta(hours=20):
            return False
        # Last call before the link dies takes precedence over the day offsets.
        if self.expiry_date and cfg["before_expiry_hours"]:
            window_opens = self.expiry_date - timedelta(hours=cfg["before_expiry_hours"])
            if window_opens <= now < self.expiry_date:
                if not signer.last_reminder_on or signer.last_reminder_on < window_opens:
                    return "avant échéance"
        elapsed_days = (now - signer.invited_on).total_seconds() / 86400.0
        for offset in cfg["days"]:
            if elapsed_days < offset:
                continue
            # Only fire an offset that has not already been covered.
            due_at = signer.invited_on + timedelta(days=offset)
            if not signer.last_reminder_on or signer.last_reminder_on < due_at:
                return "J+%s" % offset
        return False

    @api.model
    def _cron_send_reminders(self):
        """Chase signers who have not signed, and flag the ones who never opened.

        Runs after the expiry cron in the same day, so an expired request is
        never chased.
        """
        now = fields.Datetime.now()
        cfg = self._reminder_settings()
        open_requests = self.search([
            ("state", "in", ("sent", "in_progress")),
            ("reminder_enabled", "=", True),
        ])
        sent = 0
        for rec in open_requests:
            if rec.expiry_date and rec.expiry_date <= now:
                continue  # the expiry cron will close it
            for signer in rec.signer_ids:
                if signer.state in ("signed", "refused"):
                    continue
                # Turn gating: a sequential signer whose turn has not come has
                # not been invited, so there is nothing to remind them about.
                if not rec._signer_can_sign(signer):
                    continue
                reason = rec._reminder_due(signer, now, cfg)
                if not reason:
                    continue
                rec._email_signer(signer, "bf_sign.mail_template_sign_reminder",
                                  mark_invited=False)
                signer.sudo().write({
                    "reminder_count": signer.reminder_count + 1,
                    "last_reminder_on": now,
                })
                self.env["bf.sign.log"]._append(
                    rec, "sent", actor="system", identity_method="cron",
                    note=_("Relance %s envoyée à %s (%s)") % (
                        reason, signer.name, signer.email))
                sent += 1
            rec._alert_unopened(now, cfg)
        if sent:
            _logger.info("bf_sign: %s relance(s) envoyée(s).", sent)
        return True

    def _alert_unopened(self, now, cfg):
        """Tell the preparer, once, about a signer who has never even opened.

        A signer who opened and did not sign is hesitating. One who never opened
        usually means the mail did not arrive — a different problem, needing a
        human, not another automated copy of the same message.
        """
        self.ensure_one()
        days = cfg["unopened_alert_days"]
        if not days:
            return
        silent = self.signer_ids.filtered(
            lambda s: not s.has_viewed
            and not s.unopened_alerted
            and s.state not in ("signed", "refused")
            and s.invited_on
            and (now - s.invited_on) >= timedelta(days=days))
        if not silent:
            return
        self.message_post(body=_(
            "Sans nouvelle depuis %(days)s jours : %(names)s n'ont pas encore ouvert le "
            "document. Vérifiez l'adresse courriel ou joignez-les autrement — une "
            "relance de plus ne réglera pas un courriel qui n'arrive pas.",
            days=days,
            names=", ".join("%s (%s)" % (s.name, s.email) for s in silent),
        ))
        silent.sudo().unopened_alerted = True

    def action_remind_pending(self):
        """Manual catch-all: remind every signer who may sign right now."""
        self.ensure_one()
        if self.state not in ("sent", "in_progress"):
            raise UserError(_("La demande doit être envoyée et encore ouverte."))
        now = fields.Datetime.now()
        eligible = self.signer_ids.filtered(
            lambda s: s.state not in ("signed", "refused") and self._signer_can_sign(s))
        # Debounce: a manual reminder stays a human decision, but a double click
        # (or a user hammering the button over RPC) must not mail the same
        # person twice in a row.
        targets = eligible.filtered(
            lambda s: not s.last_reminder_on
            or (now - s.last_reminder_on) >= timedelta(hours=1))
        if not targets:
            if eligible:
                raise UserError(_(
                    "Ces signataires viennent d'être relancés. Réessayez dans une heure."))
            raise UserError(_("Aucun signataire à relancer."))
        for signer in targets:
            self._email_signer(signer, "bf_sign.mail_template_sign_reminder",
                               mark_invited=not signer.invited_on)
            signer.sudo().write({
                "reminder_count": signer.reminder_count + 1,
                "last_reminder_on": now,
            })
            self.env["bf.sign.log"]._append(
                self, "sent", actor=self.env.user.name, identity_method="internal_user",
                note=_("Relance manuelle envoyée à %s (%s)") % (signer.name, signer.email))
        return True

    # ── Guards ────────────────────────────────────────────────────────────────
    def unlink(self):
        if any(rec.state == "signed" for rec in self):
            raise UserError(_("Une demande signée ne peut être supprimée (valeur probante)."))
        return super(BfSignRequest, self.with_context(bf_sign_gc=True)).unlink()
