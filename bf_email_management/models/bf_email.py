import base64
import email as email_mod
import email.message
import email.parser
import email.policy
import email.utils
import html
import imaplib
import logging
import mimetypes
import re
import time
import unicodedata
from datetime import timedelta, timezone
from email.utils import getaddresses, parseaddr

import pytz
from markupsafe import Markup

from odoo import _, api, fields, models, tools
from odoo.exceptions import AccessError, UserError
from odoo.osv import expression

from . import bf_email_image_sender, bf_email_images, bf_email_imap, fil_de_reponse, imip
from .chemin_interne import est_interne
from .subject_utils import dedup_subject_prefix


def _read_watermark(env, key):
    """Filigrane lu en SQL, hors du cache de get_param."""
    env["ir.config_parameter"].flush_model(["key", "value"])
    env.cr.execute("SELECT value FROM ir_config_parameter WHERE key = %s", [key])
    row = env.cr.fetchone()
    return row[0] if row else False


def _write_watermark(env, key, value):
    """Filigrane écrit SANS vider le cache de tous les processus.

    ``set_param`` appelle ``registry.clear_cache()`` : chaque écriture refroidissait
    tous les workers, dont la page suivante coûtait alors 1,7 s de plus. Ce
    filigrane n'est lu que par sa tâche, en SQL : aucun cache ne peut le servir
    périmé.
    """
    env["ir.config_parameter"].flush_model(["key", "value"])
    env.cr.execute(
        """
        INSERT INTO ir_config_parameter (key, value, create_uid, create_date, write_uid, write_date)
        VALUES (%(key)s, %(value)s, %(uid)s, now() AT TIME ZONE 'UTC',
                %(uid)s, now() AT TIME ZONE 'UTC')
        ON CONFLICT (key) DO UPDATE
           SET value = EXCLUDED.value,
               write_uid = EXCLUDED.write_uid,
               write_date = EXCLUDED.write_date
        """,
        {"key": key, "value": value, "uid": env.uid},
    )
    env["ir.config_parameter"].invalidate_model(["value"])


_logger = logging.getLogger(__name__)

# Classe du verrou consultatif du miroir (`pg_try_advisory_xact_lock(classe, compte)`) :
# une passe par boîte à la fois, entre le cron et « Synchroniser maintenant ».
MIRROR_LOCK_CLASS = 0x4D49

# Objets que les clients d'agenda posent sur une invitation ou sa réponse, en
# français comme en anglais. Relevé sur le corpus BF : 14 « Invitation: », 66
# « Accepted: », 13 « Declined: », plus les formes « mise à jour » et
# « annulée ». Sert de repli quand la partie MIME n'a pas été vue.
_INVITATION_SUBJECT_RE = re.compile(
    r"^\s*(re\s*:\s*|tr\s*:\s*|fwd?\s*:\s*)*"
    r"(invitation|invit\.|accepted|acceptée?|accepte|declined|refusée?|refuse"
    r"|tentative|provisoire|annulée?|canceled|cancelled|updated invitation"
    r"|invitation mise à jour|nouvelle invitation)\b",
    re.IGNORECASE,
)

# Une image distante dans un courriel reçu est un pisteur jusqu'à preuve du
# contraire : la charger dit à l'expéditeur que le message est lu, à quelle
# heure et depuis quelle adresse IP. Le téléphone parque ces images depuis
# ; le poste les chargeait encore. Mesuré sur BF le 2026-09-13 : 7 189
# reçus portent une image distante et 172 des 250 plus récents portent une
# image de 1 pixel.
# Le parcage lui-même vit dans `bf_email_images` : il parcourt l'arbre HTML au
# lieu d'y appliquer une expression régulière, qui ratait `srcset`, `poster`,
# `https:\\hôte` et les fonds CSS, et qui, étendue aux fonds, avalait du texte
# jusqu'à la prochaine parenthèse.


def dmarc_failed_in(headers):
    """Vrai si NOTRE serveur de réception a noté ``dmarc=fail``.

    ``headers`` : un ``email.message.Message``, ou le texte des en-têtes
    (``raw_headers``). Même règle que l'iMIP : seul le PREMIER
    ``Authentication-Results`` compte, les suivants ont voyagé avec le message
    et se forgent.
    """
    if not headers:
        return False
    if isinstance(headers, str):
        headers = email_mod.parser.HeaderParser(
            policy=email.policy.compat32).parsestr(headers)
    return imip.dmarc_failed(headers)

# Marque posée sur les ``ir.attachment`` extraites du RFC 2822 d'une ligne
# IMAP. Une ligne née du chatter porte ses pièces sur son ``mail.message`` ;
# une ligne IMAP n'a que les octets de ``raw_rfc822``, qu'on ne matérialise
# qu'à la demande. La marque sépare ces pièces des AUTRES fichiers accrochés
# à la même fiche — l'export .eml, ou une pièce postée dans son chatter —
# qui ne sont pas des pièces jointes du courriel.
ATTACHMENT_PART_MARKER = "bf.email:part"


def split_address_list(raw):
    """Découpe un en-tête To:/Cc: brut en paires ``(nom affiché, adresse)``.

    ⚠️ Un ``split(",")`` naïf coupe en deux ``"Tremblay, Noémie" <n@x.ca>``
    et produit deux destinataires dont aucun n'existe. ``getaddresses``
    respecte les guillemets.

    ⚠️ On rend des PAIRES, pas des chaînes reformatées. Repasser par
    ``formataddr`` puis ``parseaddr`` encode le nom en RFC 2047 dès qu'il
    porte un accent, et le partenaire créé à la volée s'appelle alors
    ``=?utf-8?b?VHJlbWJsYX…?=``. Attrapé au banc, sur ce même nom.
    """
    if not raw:
        return []
    out = []
    for display_name, addr in getaddresses([raw]):
        addr = (addr or "").strip()
        if addr:
            out.append(((display_name or "").strip(), addr))
    return out


def _human_bytes(size):
    """Taille lisible, sans d\u00e9pendre d'une API Odoo qui bouge de version en
    version."""
    if size < 1024:
        return "%s o" % size
    if size < 1024 * 1024:
        return "%.1f ko" % (size / 1024.0)
    return "%.1f Mo" % (size / (1024.0 * 1024.0))


def _taille_partie_mime(part):
    """Taille d\u00e9cod\u00e9e d'une partie MIME, sans la d\u00e9coder quand c'est du base64.

    Le base64 porte les gros fichiers, et sa taille se calcule exactement
    depuis la charge encod\u00e9e. D\u00e9coder vingt m\u00e9gaoctets pour en prendre une
    longueur, \u00e0 chaque ouverture de fiche, ne se justifie pas. Les autres
    encodages restent d\u00e9cod\u00e9s : ils portent des pi\u00e8ces courtes.
    """
    cte = str(part.get("Content-Transfer-Encoding", "")).strip().lower()
    if cte == "base64":
        brut = re.sub(r"\s", "", part.get_payload(decode=False) or "")
        return max(len(brut) * 3 // 4 - brut.count("="), 0)
    return len(part.get_payload(decode=True) or b"")


# Canal de rafraîchissement de la boîte. Un tick, jamais de contenu — voir
# ``_notify_inbox_changed``.
BUS_CHANNEL = "bf_email/changed"
# Les champs qui déplacent une ligne d'un dossier à l'autre. Ticker sur le
# reste réveillerait chaque fenêtre ouverte pour rien.
BUS_TICK_FIELDS = frozenset(
    {"is_handled", "status", "snoozed_until", "active", "category", "user_id"}
)

# La boîte n'est pas un dossier. Ancrer un fil sur une rangée ``bf.email``
# l'en sort pour de bon : le Message-ID part chez le correspondant, et la
# passerelle le relira à chaque réponse. Voir ``_is_filing_model``.
_NON_FILING_MODELS = frozenset({
    "bf.email", "mail.thread", "discuss.channel", "mail.channel",
})
# Une réponse peut être ancrée sur une réponse. On remonte la chaîne, mais
# bornée : une boucle en base ne doit pas faire tourner la passerelle.
_MAX_ANCHOR_HOPS = 5
# ``References`` se replie sur plusieurs lignes ; on capture la valeur entière,
# lignes de continuation comprises, avant d'en extraire les Message-ID.
# La marque d'une description que NOUS avons ecrite sur un
# evenement ne d'une invitation. Une relance de l'organisateur ne
# reecrit le corps que s'il la porte encore (voir
# `_imip_description_est_la_notre`).
#
# 🔴 Cette chaine reste NON traduite, et ce n'est pas un oubli : tout le
# reste de la description passe par `_()`, celle-ci jamais. Une marque
# traduite changerait avec la langue du processus qui ecrit la description —
# le cron de collecte, une rejouee a la main, un locataire anglophone — et la
# reconnaissance ci-dessous se casserait a la premiere traduction. Une
# relance effacerait alors les notes qu'elle pretend preserver. C'est une
# phrase francaise visible chez un locataire anglophone : le prix d'une
# marque qui ne bouge pas.
IMIP_MARQUE = (
    "Ajout\u00e9e automatiquement depuis une invitation re\u00e7ue par courriel"
)
# 🔴 La reconnaissance se fait sur ce NOYAU, pas sur la marque entiere.
# L'historique ne dit pas « Ajoutee » : les descriptions posees avant ce lot
# disent « Ajoute automatiquement depuis une invitation recue par courriel
# (a confirmer). », au masculin. Sur une base reelle, presque tous les
# evenements nes d'une invitation portent le noyau, et ZERO portait la marque
# entiere — donc aucune relance n'aurait jamais rafraichi une seule des
# descriptions deja posees.
IMIP_MARQUE_NOYAU = "automatiquement depuis une invitation re\u00e7ue par courriel"

_REFERENCES_RE = re.compile(r"^References:[ \t]*(.*(?:\n[ \t]+.*)*)$", re.MULTILINE | re.IGNORECASE)
_MESSAGE_ID_RE = re.compile(r"<[^>]+>")
_IN_REPLY_TO_RE = re.compile(r"^In-Reply-To:[ \t]*(.*(?:\n[ \t]+.*)*)$", re.MULTILINE | re.IGNORECASE)

_DIRECTION_LABELS = {
    "in": "\u2190",
    "out": "\u2192",
    # L'avis automatique, envoyé par Odoo lui-même.
    "notice": "\u21e2",
}

# Heuristic signals \u2014 see README \u00a7Research for citations.
_QUESTION_RE = re.compile(r"\?")
_ACTION_REQUEST_RE = re.compile(
    r"\b(could you|can you|would you|please|kindly|"
    r"pouvez-vous|pourriez-vous|pourrais-tu|peux-tu|merci de|svp|s\.v\.p\.|"
    r"besoin de|j'ai besoin)\b",
    re.IGNORECASE,
)
_BULK_DOMAINS = (
    "mailchimp", "sendgrid", "constantcontact", "campaignmonitor",
    "amazonses", "mandrillapp", "substack", "convertkit", "klaviyo",
    "hubspot", "marketo", "eloqua", "salesforce", "intercom",
)


class BfEmail(models.Model):
    _name = "bf.email"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = "Email"
    _order = "date desc, id desc"
    _rec_name = "subject"

    # ------------------------------------------------------------------
    # Core fields
    # ------------------------------------------------------------------
    date = fields.Datetime(
        string="Date",
        required=True,
        index=True,
    )
    email_from = fields.Char(
        string="From",
        index=True,
    )
    email_to = fields.Char(
        string="To",
    )
    email_cc = fields.Char(
        string="CC",
    )
    subject = fields.Char(
        string="Subject",
        index=True,
    )
    body_preview = fields.Char(
        string="Preview",
        size=300,
        compute="_compute_body_preview",
        store=True,
    )
    body_text = fields.Text(
        string="Message text",
        compute="_compute_body_text",
        store=True,
        index="trigram",
        help="The body as plain text, without tags. This is what the "
             "search reads: `body_preview` stops at 300 characters, and "
             "92.5 percent of the bodies measured on a real mailbox exceed it — so "
             "only 11.2 percent of the text was actually indexed.\n\n⚠️ "
             "The trigram index is only created if the `pg_trgm` "
             "extension exists in the database; otherwise Odoo skips it "
             "and the search stays correct, just slower.",
    )
    body_html = fields.Html(
        string="Body",
        compute="_compute_body_html",
        store=True,
        readonly=True,
        sanitize=False,
        help="HTML body of the email, in this order: mail.message.body "
             "when Odoo's internal copy has a body; otherwise "
             "mail.mail.body_html (a send with no document leaves the "
             "message empty); otherwise raw_rfc822. Never cleared by a "
             "recompute.",
    )
    body_html_reading = fields.Html(
        string="Body (reading)",
        compute="_compute_body_html_reading",
        sanitize=False,
        readonly=True,
        help="What the form shows: the sanitized version, with remote "
             "images parked until the reader asks for them.",
    )
    blocked_image_count = fields.Integer(
        string="Blocked images",
        compute="_compute_body_html_reading",
    )
    # Ce qui a décidé, pour la bannière. Calculés avec le corps, pour
    # le LECTEUR (préférence et liste sont les siennes, pas celles du
    # propriétaire de la boîte).
    remote_image_count = fields.Integer(
        string="Remote images",
        compute="_compute_body_html_reading",
    )
    remote_images_reason = fields.Char(
        string="Images shown because",
        compute="_compute_body_html_reading",
    )
    remote_images_sender = fields.Char(
        string="Sender (images)",
        compute="_compute_body_html_reading",
    )
    remote_images_domain = fields.Char(
        string="Domain (images)",
        compute="_compute_body_html_reading",
    )
    remote_images_domain_allowed = fields.Boolean(
        string="Domain that can be allowed",
        compute="_compute_body_html_reading",
    )
    remote_images_refused = fields.Char(
        string="Sender allowed, but not verifiable",
        compute="_compute_body_html_reading",
        help="\"dmarc\": our receiving server recorded a DMARC failure. "
             "\"headers\": the email does not have its original headers.",
    )
    body_html_display = fields.Html(
        string="Body (display)",
        compute="_compute_body_html_display",
        sanitize=False,
        readonly=True,
        help="Sanitized version of body_html, rendered in the form. The "
             "raw HTML of an incoming email is never displayed as is "
             "(anti-XSS defence); body_html stays raw for the "
             "reply/forward builders, which sanitize as needed.",
    )
    direction = fields.Selection(
        selection=[
            ("in", "Received"),
            ("out", "Sent"),
        ],
        string="Direction",
        required=True,
        index=True,
    )
    source = fields.Selection(
        selection=[
            ("gateway", "Email gateway"),
            ("chatter", "Chatter"),
            ("imap", "IMAP direct"),
        ],
        string="Source",
        index=True,
        help="Origin of the message: incoming/outgoing email gateway, "
             "comment posted through the chatter and notified by email, "
             "or direct IMAP ingestion (orphan with no Odoo chatter).",
    )
    message_id_header = fields.Char(
        string="Message-ID",
        index=True,
        help="RFC 2822 Message-ID for deduplication",
    )
    in_reply_to = fields.Char(
        string="In-Reply-To",
        index=True,
    )
    thread_root_id = fields.Char(
        string="Thread root",
        index=True,
        help="Root Message-ID of the RFC 2822 thread (first message). "
             "Used to group the whole conversation.",
    )
    thread_count = fields.Integer(
        string="Messages in thread",
        compute="_compute_thread_count",
    )

    # ------------------------------------------------------------------
    # IMAP-direct ingestion (orphan rows without mail.message)
    # ------------------------------------------------------------------
    imap_uid = fields.Char(
        string="IMAP UID",
        index=True,
        help="IMAP UID of the message in its original folder.",
    )
    imap_folder = fields.Char(
        string="IMAP folder",
        help="Source IMAP folder (INBOX, Sent, Archives/2026, etc.).",
    )
    raw_rfc822 = fields.Binary(
        string="Raw RFC 2822",
        attachment=True,
        help="Full RFC 2822 message (raw). Kept to allow re-routing to an "
             "Odoo chatter, and as the body source when Odoo's internal "
             "copy has none.",
    )

    # ------------------------------------------------------------------
    # Links to source
    # ------------------------------------------------------------------
    mail_message_id = fields.Many2one(
        comodel_name="mail.message",
        string="Source message",
        ondelete="set null",
        index=True,
    )
    res_model = fields.Char(
        string="Linked model",
        index=True,
    )
    res_id = fields.Many2oneReference(
        string="Linked record",
        model_field="res_model",
    )
    record_name = fields.Char(
        string="Record",
        help="Name of the linked record (denormalized for performance)",
    )

    # ------------------------------------------------------------------
    # Partners
    # ------------------------------------------------------------------
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Contact",
        index=True,
        help="Main contact (sender for inbound, recipient for outbound)",
    )
    author_id = fields.Many2one(
        comodel_name="res.partner",
        string="Author",
    )

    # ------------------------------------------------------------------
    # Enrichment
    # ------------------------------------------------------------------
    category = fields.Selection(
        selection=[
            ("client", "Client"),
            ("internal", "Internal"),
            ("vendor", "Vendor"),
            ("notification", "Notification"),
            # Alertes et rapports de supervision (sondes, pages
            # d'état, sauvegardes, hébergement). Posée par règle seulement.
            ("monitoring", "Monitoring"),
            ("marketing", "Marketing"),
        ],
        string="Category",
        compute="_compute_category",
        store=True,
        readonly=False,
    )
    priority = fields.Selection(
        selection=[
            ("0", "Normal"),
            ("1", "Low"),
            ("2", "High"),
            ("3", "Urgent"),
        ],
        string="Priority",
        default="0",
    )
    status = fields.Selection(
        selection=[
            ("new", "New"),
            ("read", "Read"),
            ("replied", "Replied"),
            ("archived", "Archived"),
        ],
        string="Status",
        default="new",
        required=True,
        index=True,
    )
    response_time_hours = fields.Float(
        string="Response time (h)",
        compute="_compute_response_time",
        store=True,
        help="Hours between receipt and the first reply",
    )
    has_attachments = fields.Boolean(
        string="Attachments",
        default=False,
    )
    attachment_count = fields.Integer(
        string="Attachment count",
        default=0,
    )
    attachment_ids = fields.Many2many(
        comodel_name="ir.attachment",
        string="Attached files",
        compute="_compute_attachment_ids",
        readonly=True,
    )
    raw_attachment_summary = fields.Html(
        string="Raw message parts",
        compute="_compute_raw_attachment_summary",
        sanitize=False,
        readonly=True,
    )

    @api.depends("mail_message_id.attachment_ids")
    def _compute_attachment_ids(self):
        """Les fichiers \u00e0 montrer dans l'onglet « Pi\u00e8ces jointes ».

        Une ligne n\u00e9e du chatter porte ses pi\u00e8ces sur son ``mail.message``.
        Une ligne IMAP n'en a pas : ses octets dorment dans ``raw_rfc822`` et
        ne deviennent des ``ir.attachment`` que sur demande — transfert, ou le
        bouton d'extraction. On ne liste alors que les pi\u00e8ces PORTANT LA
        MARQUE : un export .eml ou une pi\u00e8ce post\u00e9e dans le chatter est
        accroch\u00e9 \u00e0 la m\u00eame fiche sans \u00eatre une pi\u00e8ce jointe du courriel.
        """
        marked = {}
        orphans = self.filtered(
            lambda r: not r.mail_message_id and isinstance(r.id, int)
        )
        if orphans:
            found = self.env["ir.attachment"].sudo().search([
                ("res_model", "=", self._name),
                ("res_id", "in", orphans.ids),
                ("description", "=", ATTACHMENT_PART_MARKER),
            ])
            for att in found:
                marked.setdefault(att.res_id, []).append(att.id)
        for rec in self:
            if rec.mail_message_id:
                # ⚠️ ``sudo`` restitue ce que le ``related`` faisait tout seul :
                # ``related_sudo`` vaut True par défaut. Sans lui, un
                # ``mail.message`` accroché à un enregistrement que le lecteur ne
                # peut pas voir lève une ``AccessError`` — et comme le champ est
                # dans le formulaire, ce n'est plus un onglet vide, c'est la
                # fiche qui refuse de s'ouvrir.
                rec.attachment_ids = rec.mail_message_id.sudo().attachment_ids
            else:
                rec.attachment_ids = [(6, 0, marked.get(rec.id, []))]

    @api.depends("raw_rfc822", "has_attachments", "mail_message_id",
                 "attachment_ids")
    def _compute_raw_attachment_summary(self):
        """Ce que le message brut contient, avant toute mat\u00e9rialisation.

        Sans \u00e7a, une ligne IMAP annonce « 1 pi\u00e8ce jointe » et montre une
        liste vide : le compteur vient de l'analyse MIME faite \u00e0 la collecte,
        la liste vient d'``ir.attachment``, et les deux ne parlent pas encore
        de la m\u00eame chose. Rendu vide d\u00e8s que les pi\u00e8ces sont extraites.
        """
        for rec in self:
            rec.raw_attachment_summary = False
            if rec.mail_message_id or not rec.has_attachments:
                continue
            if not rec.raw_rfc822 or rec.attachment_ids:
                continue
            parts = rec._raw_attachment_listing()
            if not parts:
                continue
            rows = Markup("").join(
                Markup('<li><strong>%s</strong> '
                       '<span class="text-muted">\u2014 %s, %s</span></li>')
                % (name, mimetype, _human_bytes(size))
                for name, mimetype, size in parts
            )
            rec.raw_attachment_summary = Markup(
                '<div class="alert alert-info mb-0" role="status">'
                '<p class="mb-2">%s</p><ul class="mb-0">%s</ul></div>'
            ) % (_("This email comes straight from IMAP: its attachments live "
                   "in the raw message and are not Odoo files yet."), rows)

    def _raw_attachment_listing(self):
        """[(nom, type MIME, taille)] tir\u00e9 de ``raw_rfc822``, sans les octets.

        ``_raw_attachment_parts`` rend les charges utiles, ce dont l'onglet n'a
        pas besoin : il n'affiche qu'un nom et une taille. Rend une liste vide
        plut\u00f4t que de lever \u2014 le champ est dans le formulaire, un message
        illisible ne doit pas emp\u00eacher la fiche de s'ouvrir.
        """
        self.ensure_one()
        # ⚠️ Le client web lit la fiche avec ``bin_size=True`` : ``raw_rfc822``
        # y vaut alors sa TAILLE (« 156.46 Kb »), pas le base64. Décodée telle
        # quelle, elle levait ; l'encadré restait vide et le bouton « Extraire »
        # disparaissait avec lui, sur toute ligne IMAP, dans le navigateur
        # seulement. Le cache d'un Binary dépend de ``bin_size`` : relire sans
        # lui rend bien les octets.
        raw_b64 = self.with_context(bin_size=False).raw_rfc822
        if not raw_b64:
            return []
        try:
            raw = base64.b64decode(raw_b64)
            parsed = email_mod.message_from_bytes(raw, policy=email.policy.default)
        except Exception:
            _logger.warning(
                "bf.email #%s: message brut illisible pour le listing des "
                "pi\u00e8ces jointes", self.id, exc_info=True,
            )
            return []
        out = []
        for part in parsed.walk():
            if "attachment" not in str(part.get("Content-Disposition", "")):
                continue
            nom = part.get_filename()
            if not nom:
                continue
            nom = str(nom)
            out.append((
                nom,
                mimetypes.guess_type(nom)[0] or "application/octet-stream",
                _taille_partie_mime(part),
            ))
        return out

    def action_extract_attachments(self):
        """Mat\u00e9rialiser les pi\u00e8ces du message brut en ``ir.attachment``.

        Geste explicite : la plupart des lignes IMAP ne seront jamais
        ouvertes, et ouvrir un courriel ne doit pas semer des pi\u00e8ces
        jointes dans ``ir.attachment``.
        """
        for rec in self:
            rec._extract_orphan_attachments()
        self.invalidate_recordset(["attachment_ids", "raw_attachment_summary"])
        return True

    # ------------------------------------------------------------------
    # Operational
    # ------------------------------------------------------------------
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
        index=True,
    )
    user_id = fields.Many2one(
        comodel_name="res.users",
        string="Owner",
        required=True,
        index=True,
        default=lambda self: self.env.user,
        ondelete="restrict",
        help="User who owns this row. The access rule filters on this "
             "field — no other user sees it.",
    )
    account_id = fields.Many2one(
        comodel_name="bf.email.account",
        string="IMAP account",
        index=True,
        ondelete="set null",
        help="IMAP account the email was ingested from. Empty for "
             "chatter/gateway rows.",
    )
    active = fields.Boolean(
        string="Active",
        default=True,
    )

    is_foreign_owner = fields.Boolean(
        string="Owned by another user",
        compute="_compute_is_foreign_owner",
        help="True when the row belongs to a user other than the current "
             "user. Drives the banner and the colouring of the admin area "
             "(read-only).",
    )

    # Optional cross-app availability — drives the "Nouveau ▾" dropdown items.
    # Non-stored: no DB column, recomputed at load. See README §Création.
    has_helpdesk = fields.Boolean(
        string="Helpdesk installed",
        compute="_compute_optional_apps",
    )
    has_expense = fields.Boolean(
        string="Expenses installed",
        compute="_compute_optional_apps",
    )
    has_crm = fields.Boolean(
        string="CRM installed",
        compute="_compute_optional_apps",
    )

    # ------------------------------------------------------------------
    # Inbox-Zero workflow (decoupled from status)
    # ------------------------------------------------------------------
    is_muted = fields.Boolean(
        string="Muted thread",
        default=False,
        index=True,
        help="The thread has been muted: its messages no longer enter the "
             "inbox, but nothing is thrown away or marked read. Set by "
             "`bf.email.thread.mute`, including on messages that arrive "
             "AFTER muting.",
    )
    is_handled = fields.Boolean(
        string="Handled",
        default=False,
        index=True,
        help="Out of the inbox. Independent of the status (read/replied "
             "preserved). Undo with \"Back to inbox\".",
    )
    handled_at = fields.Datetime(
        string="Handled on",
        readonly=True,
    )
    snoozed_until = fields.Datetime(
        string="Snoozed until",
        index=True,
        help="Hidden from the inbox until this date. The wake-up cron "
             "flips is_handled to False when it falls due.",
    )

    imap_in_inbox = fields.Boolean(
        string="In IMAP INBOX",
        default=False,
        index=True,
        help="Reflects the real IMAP state: True if the message is still "
             "in INBOX according to the last scan. Updated by "
             "_cron_imap_mirror every 5 minutes. False by default: only "
             "rows ingested from an IMAP folder set it (see "
             "_ingest_rfc822); chatter/gateway rows have no IMAP "
             "counterpart and enter the inbox through their `source`, not "
             "through this flag.",
    )

    raw_headers = fields.Text(
        string="RFC 2822 headers",
        help="Full headers (extracted from raw_rfc822 for IMAP rows, or "
             "from mail.message for the chatter). Used for bulk detection "
             "via List-Unsubscribe.",
    )

    # ------------------------------------------------------------------
    # Heuristic signals (evidence-based — see README §Research)
    # ------------------------------------------------------------------
    is_short = fields.Boolean(
        string="Short",
        compute="_compute_signals",
        store=True,
        help="Preview < 280 characters. Whittaker & Sidner 1996 — short "
             "emails get answered quickly.",
    )
    is_question = fields.Boolean(
        string="Question asked",
        compute="_compute_signals",
        store=True,
        help="Question mark in the subject or the last sentence. Dabbish "
             "& Kraut 2006 — questions ~4× more likely to get a reply.",
    )
    is_action_request = fields.Boolean(
        string="Action request",
        compute="_compute_signals",
        store=True,
        help="Modal verb or imperative detected (please/pouvez-vous/merci "
             "de/…). Dabbish & Kraut 2006 — correlated with perceived "
             "priority.",
    )
    is_to_me = fields.Boolean(
        string="To me",
        compute="_compute_signals",
        store=True,
        help="My address in To: (not just CC/BCC). Dabbish & Kraut 2006 — "
             "direct-To ~3× more likely to get a reply vs CC.",
    )
    is_cc_to_me = fields.Boolean(
        string="Cc to me",
        compute="_compute_signals",
        store=True,
        help="My address present in CC: (and not in To:). Weaker signal "
             "than is_to_me — FYI rather than action.",
    )
    is_from_me = fields.Boolean(
        string="From me",
        compute="_compute_signals",
        store=True,
        help="My address in From: (aliases included). Covers sends "
             "through the catchall (bonjour@, info@) where author_id is "
             "not linked to the current user.",
    )
    is_late_night = fields.Boolean(
        string="After hours",
        compute="_compute_signals",
        store=True,
        help="Hour ∉ [8..18] in the owner's timezone, or weekend. Kooti "
             "et al. 2015 — after-hours emails lean towards less urgent.",
    )
    is_likely_thread = fields.Boolean(
        string="Active thread",
        compute="_compute_signals",
        store=True,
        help="More than one message in the thread AND activity < 48h. "
             "Whittaker 2011 — active threads = to be handled in batches.",
    )
    has_calendar_part = fields.Boolean(
        string="Carries an iCalendar",
        default=False,
        help="Set at INGESTION, by walking the MIME parts, like "
             "has_attachments. A computed field cannot do it: the "
             "text/calendar part is inside the multipart, and raw_headers "
             "only keeps the top-level headers.",
    )
    is_invitation = fields.Boolean(
        string="Calendar invitation",
        compute="_compute_signals",
        store=True,
        index=True,
        help="Calendar invitation or reply (iMIP). Recognized by the "
             "text/calendar part when it was seen at fetch time, "
             "otherwise by the subject.",
    )
    is_bulk = fields.Boolean(
        string="Bulk",
        compute="_compute_signals",
        store=True,
        index=True,
        help="List-Unsubscribe present OR known domain (Mailchimp, etc.). "
             "Grbovic et al. 2014 — strongest signal for marketing.",
    )
    external_age_hours = fields.Float(
        string="Waiting age (h)",
        compute="_compute_external_age",
        search="_search_external_age_hours",
        help="Hours from receipt to reply (or now). Inbound only. Kooti "
             "2015 — median reply < 47 min, tail > 24h = real backlog.",
    )
    expected_reply_minutes = fields.Float(
        string="Expected reply (min)",
        help="Rolling median of the response time for this contact (30 "
             "days). Updated by a nightly cron. Kooti 2015 — "
             "per-correspondent baseline > global thresholds.",
    )

    # ------------------------------------------------------------------
    # Constraints
    # ------------------------------------------------------------------
    _sql_constraints = [
        (
            "message_id_header_uniq",
            "UNIQUE(message_id_header, company_id, user_id)",
            "This email already exists (duplicate Message-ID for this person).",
        ),
    ]

    # ------------------------------------------------------------------
    # Display name
    # ------------------------------------------------------------------
    @api.depends("direction", "email_from", "email_to", "subject", "date")
    def _compute_display_name(self):
        for rec in self:
            arrow = _DIRECTION_LABELS.get(rec.direction, "?")
            contact = rec.email_from if rec.direction == "in" else rec.email_to
            contact = (contact or "")[:40]
            subj = (rec.subject or "")[:50]
            rec.display_name = f"{arrow} {contact} \u2014 {subj}"

    # ------------------------------------------------------------------
    # Computed fields
    # ------------------------------------------------------------------
    @api.depends("user_id")
    def _compute_is_foreign_owner(self):
        me = self.env.user
        for rec in self:
            rec.is_foreign_owner = bool(rec.user_id and rec.user_id != me)

    @api.depends_context("uid")
    def _compute_optional_apps(self):
        has_h = "helpdesk.ticket" in self.env
        has_e = "hr.expense" in self.env
        has_c = "crm.lead" in self.env
        for rec in self:
            rec.has_helpdesk = has_h
            rec.has_expense = has_e
            rec.has_crm = has_c

    @staticmethod
    def _scrub_body(text):
        """Strip NUL bytes (PG TEXT refuses 0x00) and normalize."""
        if not text:
            return ""
        # PostgreSQL TEXT columns reject 0x00. Some clients embed them in
        # inline images or quoted-printable artifacts.
        return text.replace("\x00", "")

    @api.depends("mail_message_id.body", "raw_rfc822", "source")
    def _compute_body_html(self):
        """Corps du courriel, par ordre de fidélité décroissante.

        1. ``mail.message.body`` — la copie interne d'Odoo, quand elle a un corps.
        2. ``mail.mail.body_html`` — un envoi créé en ``mail.mail`` DIRECT, sans
           document (soumission du formulaire du site, digests internes), laisse
           ``mail.message.body`` vide : le texte n'a jamais été recopié vers le
           message, il ne vit que sur le ``mail.mail``.
        3. ``raw_rfc822`` — la copie brute du message livré, quand on l'a gardée.
           Le repli n'est plus réservé à ``source == "imap"`` : une rangée promue
           au chatter garde sa copie brute (voir ``_ingest_rfc822``) et c'est
           souvent la seule qui porte encore le texte.

        Rien ne peut EFFACER un corps déjà stocké. Le ``mail.mail`` disparaît dès
        l'envoi réussi quand ``auto_delete`` est vrai ; sans ce garde-fou, un
        simple recalcul rendrait la rangée muette une deuxième fois, et pour de
        bon.
        """
        # Liste, pas union de recordsets : un `|=` par tour serait quadratique
        # sur un recalcul de masse.
        pending = []
        for rec in self:
            body = rec.mail_message_id.body if rec.mail_message_id else ""
            if body:
                rec.body_html = self._scrub_body(body)
            else:
                rec.body_html = ""
                pending.append(rec)
        if not pending:
            return

        missing = self.browse([rec.id for rec in pending])
        mail_bodies = missing._mail_mail_bodies()
        stored = missing._stored_body_html()
        for rec in missing:
            fallback = mail_bodies.get(rec.mail_message_id.id) or ""
            if not fallback and rec.raw_rfc822:
                fallback = rec._body_html_from_raw()
            rec.body_html = self._scrub_body(fallback) or stored.get(rec.id, "")

    def _mail_mail_bodies(self):
        """``{mail_message_id: body_html}`` des ``mail.mail`` encore vivants.

        Une requête pour tout le lot. ``sudo`` parce que l'ACL de ``mail.mail``
        est réservée à ``base.group_system`` : sans ça le repli ne servirait
        qu'à l'administrateur, c'est-à-dire à personne dans l'usage courant.
        """
        msg_ids = [rec.mail_message_id.id for rec in self if rec.mail_message_id]
        if not msg_ids:
            return {}
        bodies = {}
        for row in self.env["mail.mail"].sudo().search_read(
            [("mail_message_id", "in", msg_ids)],
            ["mail_message_id", "body_html"],
            order="id",
        ):
            mid = row["mail_message_id"] and row["mail_message_id"][0]
            body = row.get("body_html") or ""
            if mid and body and mid not in bodies:
                bodies[mid] = body
        return bodies

    def _stored_body_html(self):
        """``{id: body_html}`` lu à même la colonne.

        Volontairement en SQL brut : repasser par l'ORM pour lire le champ qu'on
        est en train de calculer rappellerait le calcul. On veut exactement ce
        qui est sur le disque, rien d'autre.
        """
        ids = [rec.id for rec in self if isinstance(rec.id, int)]
        if not ids:
            return {}
        self.env.cr.execute(
            "SELECT id, body_html FROM bf_email WHERE id IN %s", (tuple(ids),)
        )
        return {row[0]: row[1] or "" for row in self.env.cr.fetchall()}

    def _body_html_from_raw(self):
        """Corps HTML extrait de ``raw_rfc822``, ou "" si la copie est illisible."""
        self.ensure_one()
        try:
            parsed = bf_email_imap.parse_rfc822(base64.b64decode(self.raw_rfc822))
            body_html, body_plain = bf_email_imap.extract_body(parsed)
        except Exception:
            _logger.warning(
                "bf.email #%s: failed to parse raw_rfc822 for body",
                self.id, exc_info=True,
            )
            return ""
        if body_html:
            return body_html
        if body_plain:
            # Wrap plain text in <pre> for chatter-like rendering.
            escaped = (body_plain
                       .replace("&", "&amp;")
                       .replace("<", "&lt;")
                       .replace(">", "&gt;"))
            return f"<pre style=\"white-space:pre-wrap\">{escaped}</pre>"
        return ""

    @api.depends("body_html")
    def _compute_body_html_display(self):
        """Sanitized view of ``body_html`` for safe rendering in the form.

        Inbound email HTML is stored raw (only NUL-stripped); rendering it
        verbatim in a readonly Html widget would execute attacker-controlled
        markup (e.g. ``<img onerror=…>``) in the owner's Odoo session. We
        sanitize on display while keeping ``body_html`` raw for the reply/
        forward builders (which sanitize at their own use sites).
        """
        for rec in self:
            rec.body_html_display = tools.html_sanitize(rec.body_html or "")

    # ------------------------------------------------------------------
    # Images distantes : le corps rendu, et ce qu'on en retire
    # ------------------------------------------------------------------
    @api.depends("body_html_display", "email_from", "raw_headers")
    @api.depends_context("uid", "bf_load_images")
    def _compute_body_html_reading(self):
        """Le corps tel que le FORMULAIRE le rend, images parquées.

        Le contexte `bf_load_images` le débloque, et c'est le bouton
        « Afficher les images » de l'en-tête qui le pose : un champ calculé lit
        le contexte, donc rouvrir la fiche avec la clé suffit. La préférence
        du lecteur et ses expéditeurs autorisés décident aussi,
        par `_reading_body`, comme la boîte et le téléphone.
        """
        once = self.env.context.get("bf_load_images")
        for rec in self:
            # La clé porte l'id du courriel : posée à `True`, elle restait dans le contexte de l'action, et le courriel
            # SUIVANT du pager s'ouvrait images chargées.
            show_once = once is True or (bool(once) and once == rec.id)
            body, blocked, info = rec._reading_body(load_images=show_once)
            rec.body_html_reading = body
            rec.blocked_image_count = blocked
            rec.remote_image_count = info["remote_images"]
            rec.remote_images_reason = info["images_reason"]
            rec.remote_images_sender = info["images_sender"]
            rec.remote_images_domain = info["images_domain"]
            rec.remote_images_domain_allowed = info["images_domain_allowed"]
            rec.remote_images_refused = info["images_refused"]

    def action_load_remote_images(self):
        """Rouvre la fiche en autorisant les images, pour cette vue seulement."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "current",
            "context": dict(self.env.context, bf_load_images=self.id),
        }

    def _reopen_form(self):
        """Rouvre la fiche SANS la clé « cette fois » : la règle seule décide."""
        context = dict(self.env.context)
        context.pop("bf_load_images", None)
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "current",
            "context": context,
        }

    def action_allow_remote_images_sender(self):
        """« Toujours pour cet expéditeur »."""
        self.ensure_one()
        self.inbox_allow_remote_images(self.id, "sender")
        return self._reopen_form()

    def action_allow_remote_images_domain(self):
        """« Toujours pour ce domaine »."""
        self.ensure_one()
        self.inbox_allow_remote_images(self.id, "domain")
        return self._reopen_form()

    def action_forget_remote_images(self):
        """« Ne plus afficher automatiquement »."""
        self.ensure_one()
        self.inbox_forget_remote_images(self.id)
        return self._reopen_form()

    @api.model
    def inbox_allow_remote_images(self, email_id, kind):
        """Autorise, POUR SOI, les images de l'expéditeur de ce courriel.

        Le courriel doit être lisible par l'appelant : on n'autorise pas
        l'expéditeur d'un message qu'on ne voit pas (et la règle d'accès de
        `bf.email` le refuse à un usager du portail).
        """
        rec = self.browse(int(email_id)).exists()
        if not rec:
            raise UserError(_("Email not found (#%s).", email_id))
        rec.check_access("read")
        self.env["bf.email.image.sender"]._allow_address(
            rec.sudo().email_from, kind)
        return True

    @api.model
    def inbox_forget_remote_images(self, email_id):
        """Retire, POUR SOI, l'expéditeur de ce courriel et ses domaines."""
        rec = self.browse(int(email_id)).exists()
        if not rec:
            raise UserError(_("Email not found (#%s).", email_id))
        rec.check_access("read")
        return self.env["bf.email.image.sender"]._forget_address(
            rec.sudo().email_from)

    # ------------------------------------------------------------------
    # Sourdine
    # ------------------------------------------------------------------
    def _inherit_thread_mute(self):
        """Marque les lignes neuves dont le fil est déjà en sourdine."""
        cibles = self.filtered(
            lambda r: r.thread_root_id and not r.is_muted)
        if not cibles:
            return
        Mute = self.env["bf.email.thread.mute"].sudo()
        paires = Mute.search_read([
            ("user_id", "in", cibles.mapped("user_id").ids),
            ("thread_root_id", "in", cibles.mapped("thread_root_id")),
        ], ["user_id", "thread_root_id"])
        en_sourdine = {(p["user_id"][0], p["thread_root_id"]) for p in paires}
        if not en_sourdine:
            return
        a_marquer = cibles.filtered(
            lambda r: (r.user_id.id, r.thread_root_id) in en_sourdine)
        if a_marquer:
            a_marquer.sudo().write({"is_muted": True})

    def _is_sent_copy(self):
        """La ligne est-elle notre copie IMAP du dossier « Sent » ?"""
        self.ensure_one()
        return (self.source == "imap"
                and (self.imap_folder or "").lower() == bf_email_imap.SENT_FOLDER.lower())

    def _is_our_send(self):
        """Un de nos envois, que rien ne copie jamais dans l'INBOX du serveur.

        La direction « out » (l'expéditeur est l'adresse du compte), ou une
        ligne rangée dans le dossier des envoyés du compte quel que soit son
        nom : un envoi fait depuis un alias y porte la direction « in ».
        ⚠️ Un courriel qu'on s'est envoyé à soi-même porte lui aussi « out » :
        remis en boîte, il revient dans celle d'Odoo sans retourner dans
        l'INBOX du serveur (11.54.1).
        """
        self.ensure_one()
        if self.direction == "out":
            return True
        folder = (self.imap_folder or "").lower()
        return bool(folder and self.account_id
                    and folder in self.account_id._sent_folder_names())

    def _inherit_thread_handled(self):
        """Un envoi dans un fil déjà traité naît traité.

        Une ligne sortante née du chatter ou de la passerelle n'a pas de copie
        IMAP à consulter : la deuxième branche de `_inbox_domain` la met donc
        en boîte. Un merci envoyé dans un fil classé y ramenait le fil, avec
        notre seul message dedans, et sur une boîte réelle cela arrivait des
        centaines de fois. Gmail ne ramène pas un fil archivé sur un envoi ;
        ici non plus.

        Seulement si RIEN de ce qui précède dans le fil, pour le même
        titulaire, n'est encore en boîte, et qu'il y a quelque chose avant. Un
        envoi qui ouvre un fil, ou qui rejoint un fil encore en boîte, reste
        comme avant. Une réponse REÇUE n'est pas concernée : elle doit ramener
        le fil.

        ⚠️ « En boîte » au sens de `_inbox_domain`, pas « non traité » : une
        ligne non traitée hors de la boîte (rangée au serveur, en sourdine)
        aurait bloqué la règle à jamais dans son fil (relecture adverse).

        Notre copie du dossier « Sent » suit la même règle. Envoyer depuis
        un autre client de courriel ou depuis Odoo doit donner la même boîte ;
        avant, la copie IMAP n'entrait jamais en boîte et naissait non traitée
        pour toujours.
        """
        cibles = self.filtered(
            lambda r: r.direction == "out"
            and (r.source in ("chatter", "gateway") or r._is_sent_copy())
            and r.thread_root_id and r.user_id and not r.is_handled)
        if not cibles:
            return
        # Les lignes à la corbeille (inactives) sont traitées : elles comptent.
        Email = self.sudo().with_context(active_test=False)
        a_traiter = self.browse()
        for rec in cibles:
            precedent = [
                ("user_id", "=", rec.user_id.id),
                ("thread_root_id", "=", rec.thread_root_id),
                ("id", "not in", cibles.ids),
            ]
            if rec.date:
                precedent.append(("date", "<=", rec.date))
            if not Email.search_count(precedent, limit=1):
                continue
            if Email.search_count(precedent + self._inbox_domain(), limit=1):
                continue
            a_traiter |= rec
        if a_traiter:
            a_traiter.sudo().write({
                "is_handled": True,
                "handled_at": fields.Datetime.now(),
            })

    def action_mute_thread(self):
        """Met en sourdine le fil de chaque ligne choisie.

        Une ligne sans racine de fil ne peut pas être mise en sourdine : il n'y
        a rien à nommer qui survive au prochain message. On le DIT plutôt que
        de faire semblant, sinon la touche `M` semblerait ne rien faire.
        """
        Mute = self.env["bf.email.thread.mute"]
        sans_fil = self.filtered(lambda r: not r.thread_root_id)
        if sans_fil and len(sans_fil) == len(self):
            raise UserError(_(
                "This message belongs to no thread: there is nothing to "
                "mute. A rule on the sender would do the job."))
        vals = []
        deja = set(Mute._muted_roots())
        for rec in self - sans_fil:
            if rec.thread_root_id in deja:
                continue
            deja.add(rec.thread_root_id)
            vals.append({
                "user_id": rec.user_id.id or self.env.uid,
                "thread_root_id": rec.thread_root_id,
                "subject": rec.subject or "",
            })
        if vals:
            Mute.create(vals)
        return False

    def action_unmute_thread(self):
        """Rend à la boîte les fils des lignes choisies."""
        racines = [r.thread_root_id for r in self if r.thread_root_id]
        if racines:
            self.env["bf.email.thread.mute"].search([
                ("user_id", "=", self.env.uid),
                ("thread_root_id", "in", racines),
            ]).unlink()
        return False

    def _body_html_blocked(self, load_images=False):
        """Corps assaini, images distantes parquées. Rend ``(html, n)``.

        Une seule implémentation pour les trois surfaces : le téléphone
        (``_mobile_body_html``, qui délègue ici depuis), la boîte OWL et
        le formulaire. Écrire la défense deux fois, c'est la voir diverger, et
        c'est exactement ce qui s'était produit : le téléphone protégeait, le
        poste chargeait tout.

        ``cid:`` et ``data:`` ne sont pas touchés : ils ne sortent pas du
        message, donc ils n'annoncent rien à personne.
        """
        self.ensure_one()
        body = self.body_html_display or ""
        if load_images:
            return body, 0
        return bf_email_images.park_remote_images(body)

    # ------------------------------------------------------------------
    # Images distantes : qui décide
    # ------------------------------------------------------------------
    @api.model
    def _remote_images_decision(self, address, headers=None):
        """Pourquoi le LECTEUR (``env.user``) verrait d'office ces images.

        Rend ``(raison, ligne, refus)``. ``raison`` : ``""`` (parquées),
        ``"user"`` (sa préférence « toujours »), ``"instance"`` (Paramètres),
        ``"sender"`` / ``"domain"`` (sa liste). ``refus`` dit pourquoi une
        ligne de la liste n'a PAS joué : ``"dmarc"`` ou ``"headers"``.
        Ordre de décision :

        1. préférence « toujours bloquer » : rien, liste comprise ;
        2. préférence « toujours afficher » : tout, sans regarder DMARC
           (c'est son choix, pas une confiance en l'expéditeur) ;
        3. préférence « selon l'entreprise » et entreprise à « afficher » ;
        4. sa liste, SAUF si le courriel n'a pas ses en-têtes d'origine
           (passerelle sans original, vieux imports : rien ne dit d'où il
           vient), ou si notre MX a noté ``dmarc=fail``.

        ``address`` doit venir de ``strict_sender`` : un ``From`` ambigu
        arrive vide, et ne fait jamais jouer la liste.
        """
        Sender = self.env["bf.email.image.sender"]
        pref = self.env.user.sudo().bf_email_remote_images or "instance"
        if pref == "block":
            return "", Sender, ""
        if pref == "always":
            return "user", Sender, ""
        if not self._block_remote_images_enabled():
            return "instance", Sender, ""
        row = Sender._match(address)
        if not row:
            return "", Sender, ""
        if not headers or (isinstance(headers, str) and not headers.strip()):
            return "", row, "headers"
        if dmarc_failed_in(headers):
            return "", row, "dmarc"
        return row.kind, row, ""

    def _remote_images_info(self, address, reason, refused, body):
        """Les clés `images_*` que les trois surfaces dessinent."""
        domain = address.rsplit("@", 1)[1] if "@" in address else ""
        # « Toujours bloquer » ignore la liste : offrir « Toujours pour… »
        # serait un bouton qui ne change rien à l'écran. Sans expéditeur, les
        # surfaces le masquent ; un expéditeur ambigu n'en a pas non plus.
        listable = (self.env.user.sudo().bf_email_remote_images or "instance") != "block"
        return {
            "images_reason": reason,
            "images_sender": address if listable else "",
            "images_domain": domain,
            "images_domain_allowed": bool(listable and address)
            and bf_email_image_sender.is_listable_domain(domain),
            "images_refused": refused,
            "remote_images": bf_email_images.count_remote_images(body),
        }

    def _reading_body(self, load_images=False):
        """Le corps à servir au lecteur, et de quoi dessiner sa bannière.

        Rend ``(html, bloquées, info)``. Une seule porte pour le formulaire,
        la boîte OWL et le téléphone : une défense écrite deux fois finit par
        diverger.
        """
        self.ensure_one()
        sudo = self.sudo()
        address = bf_email_images.strict_sender(sudo.email_from)
        reason, _row, refused = self._remote_images_decision(
            address, sudo.raw_headers or "")
        if not reason and load_images:
            reason = "once"
        body, blocked = self._body_html_blocked(load_images=bool(reason))
        info = self._remote_images_info(
            address, reason, refused, self.body_html_display)
        return body, blocked, info

    @api.model
    def _imap_browser_reading(self, body, msg, load_images=False):
        """Le corps du navigateur IMAP, sous la même décision que la boîte.

        ⚠️ Ce corps arrive BRUT du serveur IMAP. Il est assaini d'abord, comme
        `body_html_display` : parquer du HTML brut laissait passer `<link>`,
        `@import`, `<object>`, `<iframe>`, des schémas en entités et des
        attributs sans guillemets.
        """
        body = tools.html_sanitize(body or "")
        address = bf_email_images.strict_sender(str(msg.get("From", "")))
        reason, _row, refused = self._remote_images_decision(address, msg)
        if not reason and load_images:
            reason = "once"
        blocked = 0
        if not reason:
            body, blocked = bf_email_images.park_remote_images(body)
        return body, blocked, reason, refused

    def _block_remote_images_enabled(self):
        """L'interrupteur d'instance, à l'état SÛR par défaut.

        ⚠️ Contrairement aux autres réglages du module, l'absence de la clé
        vaut OUI et non NON. Le défaut d'un réglage de protection est la
        protection : une base qui reçoit cette version à son prochain ``-u``
        cesse d'annoncer ses lectures aux expéditeurs, et c'est le changement
        de comportement voulu. Poser la clé à « 0 » rend l'ancien.
        """
        value = self.env["ir.config_parameter"].sudo().get_param(
            "bf_email.block_remote_images", "1")
        return str(value).strip().lower() not in ("0", "false", "no", "non", "")

    # ------------------------------------------------------------------
    # Le fuseau de celui qui écrit
    # ------------------------------------------------------------------
    def _sender_date_header(self):
        """L'en-tête ``Date:`` brut, ou une chaîne vide."""
        self.ensure_one()
        headers = self.raw_headers or ""
        if not headers:
            return ""
        match = re.search(r"^Date:[ \t]*(.+(?:\r?\n[ \t].+)*)", headers,
                          re.IGNORECASE | re.MULTILINE)
        return match.group(1).strip() if match else ""

    def _sender_utc_offset(self):
        """Décalage horaire que l'expéditeur a lui-même écrit, ou ``None``.

        La RFC 5322 veut que ``Date:`` porte l'heure LOCALE de l'expéditeur
        suivie de son décalage. Mesuré sur BF : 400 reçus récents sur 400 ont
        un ``Date:`` lisible, dont 85 en ``-0400`` et 21 en ``-0700``.

        Rend ``None`` quand il n'y a pas d'en-tête, quand il est illisible, ou
        quand le décalage vaut zéro : ``+0000`` est ce qu'écrit une machine, et
        ``-0000`` veut dire « heure locale inconnue » dans la norme elle-même.
        Dans ces cas l'appelant décide, il ne devine pas ici.
        """
        self.ensure_one()
        raw = self._sender_date_header()
        if not raw:
            return None
        try:
            parsed = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
        if parsed is None or parsed.tzinfo is None:
            return None
        offset = parsed.utcoffset()
        if not offset:
            return None
        return offset

    def _sender_clock_is_meaningless(self):
        """Vrai quand l'expéditeur n'a pas d'heure de bureau à qualifier.

        Deux cas : il a daté en UTC (``+0000`` ou ``-0000``), ce que font les
        machines, ou son adresse est celle d'un automate. Un robot n'écrit pas
        « tard le soir », il écrit quand son cron passe.
        """
        self.ensure_one()
        if self.email_from and self._NOTIFICATION_PATTERNS.search(
                self.email_from.strip()):
            return True
        raw = self._sender_date_header()
        if not raw:
            return False
        return bool(re.search(r"[+-]0000\s*(\(|$)", raw))

    @api.depends("body_html")
    def _compute_body_text(self):
        """Le corps entier en texte, pour que la recherche le voie.

        Même extraction que l'aperçu, sans la coupe à 300 caractères. Mesuré
        sur BF le 2026-09-13 : le corpus fait environ 42 Mo de texte pour
        16 108 lignes, soit 2 591 caractères par courriel en moyenne. C'est
        petit, et c'est le prix d'une recherche qui trouve.

        ⚠️ Chercher directement dans `body_html` aurait été plus économique et
        faux : un `ilike` y rencontre les attributs de style, les URL de
        pistage et les images encodées en base64. Le texte est extrait une
        fois, à l'écriture, plutôt que traversé à chaque recherche.
        """
        for rec in self:
            body = rec.body_html or ""
            text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", body,
                          flags=re.IGNORECASE | re.DOTALL)
            text = re.sub(r"<[^>]+>", " ", text)
            text = html.unescape(text)
            rec.body_text = re.sub(r"\s+", " ", text).strip() or False

    @api.depends("body_html")
    def _compute_body_preview(self):
        r"""Aperçu texte du courriel, tel qu'il s'affiche en liste et sur mobile.

        ⚠️ Retirer les balises ne suffit pas : il faut aussi DÉCODER les
        entités. Sans ça, un corps qui commence par ``&#xA0;`` — ce que font
        Outlook et la plupart des infolettres — donne un aperçu qui commence
        littéralement par « &#xA0; ». Mesuré avant correction sur cette
        instance : 3 798 aperçus avec ``&nbsp;``, 499 avec ``&#xA0;``, et
        quelques centaines de ``&amp;``, ``&#39;``, ``&quot;``.

        L'ordre compte. Décoder AVANT de replier les blancs, parce que
        ``&#xA0;`` devient une espace insécable (U+00A0) que ``\s+`` sait
        alors absorber ; l'inverse laisserait une espace invisible en tête.
        """
        for rec in self:
            body = rec.body_html or ""
            text = re.sub(r"<[^>]+>", " ", body)
            text = html.unescape(text)
            text = re.sub(r"\s+", " ", text).strip()
            rec.body_preview = text[:300]

    # ⚠️ Le motif d'origine ne connaissait que six formes, toutes avec leurs
    # traits d'union. Mesuré sur BF le 2026-09-13 : sur 1 357 reçus encore en
    # boîte, il en reconnaissait UN. Ce qui lui échappait n'avait rien
    # d'exotique : `donotreply@` sans traits d'union (234 lignes à lui seul),
    # `donotreply-nepasrepondre@` d'un transporteur (40), `notifications@`
    # d'une autre instance (13). Juste la même idée écrite autrement. Le motif
    # élargi en reconnaît 312.
    #
    # ⚠️ `auto@` tout court est volontairement absent : un concessionnaire
    # automobile, un service « auto » quelconque, et on classe du courrier
    # humain en notification. Les formes retenues sont celles qui ne peuvent
    # rien vouloir dire d'autre.
    _NOTIFICATION_PATTERNS = re.compile(
        r"^("
        r"no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply"
        r"|ne[-_.]?pas[-_.]?repondre|nepasrepondre"
        r"|notifications?|notify|noresponse|no[-_.]?response"
        r"|alerts?|alarm|automated|auto[-_.]?confirm"
        r"|mailer[-_.]?daemon|postmaster|bounces?"
        r")"
        r"(?:[-_.+][^@]*)?@",
        re.IGNORECASE,
    )

    @api.depends("partner_id", "author_id", "email_from")
    def _compute_category(self):
        for rec in self:
            # Detect notification senders by email pattern
            if rec.email_from and self._NOTIFICATION_PATTERNS.search(
                rec.email_from.strip()
            ):
                rec.category = "notification"
                continue

            partner = rec.partner_id or rec.author_id
            if not partner:
                rec.category = False
                continue
            # customer_rank / supplier_rank live on res.partner only when the
            # sale_team / purchase modules are installed. Tenants without
            # those modules would AttributeError otherwise.
            customer_rank = getattr(partner, "customer_rank", 0) or 0
            supplier_rank = getattr(partner, "supplier_rank", 0) or 0
            if partner.user_ids:
                rec.category = "internal"
            elif customer_rank > 0:
                rec.category = "client"
            elif supplier_rank > 0:
                rec.category = "vendor"
            else:
                rec.category = False

    @api.depends("date", "direction", "mail_message_id")
    def _compute_response_time(self):
        # Pre-load originals in one query to avoid N+1
        reply_to_ids = [
            r.in_reply_to for r in self
            if r.direction == "out" and r.in_reply_to
        ]
        originals = {}
        if reply_to_ids:
            # Scope to the owner of each rec — but in batch we can search
            # broadly under sudo and filter per-rec via user_id below.
            candidates = self.sudo().search([
                ("message_id_header", "in", reply_to_ids),
                ("user_id", "in", self.mapped("user_id").ids),
            ])
            for c in candidates:
                originals[(c.user_id.id, c.message_id_header)] = c.date

        for rec in self:
            rec.response_time_hours = 0.0
            if rec.direction != "out" or not rec.in_reply_to:
                continue
            orig_date = originals.get((rec.user_id.id, rec.in_reply_to))
            if orig_date and rec.date:
                delta = rec.date - orig_date
                rec.response_time_hours = round(
                    delta.total_seconds() / 3600, 2
                )

    # ------------------------------------------------------------------
    # Heuristic signal computation (evidence-based — see README §Research)
    # ------------------------------------------------------------------
    def _get_self_addresses(self, user=None):
        """Lowercase set of email addresses owned by ``user``.

        Combines the logins of all active bf.email.account rows owned by
        the user with the user's partner.email. Falls back to ``env.user``
        when no argument is passed (compat for callers without a user
        context).
        """
        target = user or self.env.user
        addrs = set()
        accounts = self.env["bf.email.account"].sudo().search([
            ("user_id", "=", target.id),
            ("active", "=", True),
        ])
        for login in accounts.mapped("login"):
            if login:
                addrs.add(login.strip().lower())
        for alias_blob in accounts.mapped("email_aliases"):
            if not alias_blob:
                continue
            for piece in re.split(r"[,;\s]+", alias_blob):
                piece = piece.strip().lower()
                if piece:
                    addrs.add(piece)
        if target.partner_id and target.partner_id.email:
            addrs.add(target.partner_id.email.strip().lower())
        if target.email:
            addrs.add(target.email.strip().lower())
        return addrs

    def _resolve_user_partner(self, user=None):
        """Return the res.partner row associated with ``user`` (or env.user)."""
        target = user or self.env.user
        return target.partner_id or self.env["res.partner"].browse()

    # ⚠️ ``user_id`` fait partie des dépendances, et il y manquait : la moitié
    # de ces signaux se lisent du point de vue du PROPRIÉTAIRE — ses adresses
    # pour « à moi » et « en copie », son fuseau pour « hors heures » depuis
    #. Re-router une ligne vers quelqu'un d'autre doit donc les
    # recalculer, sinon la ligne garde les réponses de l'ancien propriétaire.
    @api.depends(
        "subject", "body_preview", "email_to", "email_cc", "date",
        "raw_headers", "email_from", "thread_root_id", "user_id",
        "has_calendar_part",
    )
    def _compute_signals(self):
        # Group records by owner so each user's self-address set is fetched
        # once. Owners with no accounts get an empty set.
        addr_cache = {}
        def get_addrs(user):
            if user.id not in addr_cache:
                addr_cache[user.id] = self._get_self_addresses(user=user)
            return addr_cache[user.id]

        # ⚠️ `rec.date` est un datetime NAÏF en UTC. En lire le `.hour`
        # comme une heure de bureau marquait « hors heures » tout ce qui entre
        # après 14 h à Montréal — 08–18 UTC valent 04–14 locales — soit
        # 75,2 % des entrants mesurés sur BF le 2026-09-09. Le fuseau est celui
        # du PROPRIÉTAIRE de la ligne : c'est sa journée de travail qu'on
        # qualifie, pas celle du serveur.
        tz_cache = {}

        def get_tz(user):
            key = user.tz or ""
            if key not in tz_cache:
                try:
                    tz_cache[key] = pytz.timezone(key or "America/Montreal")
                except pytz.UnknownTimeZoneError:
                    tz_cache[key] = pytz.timezone("America/Montreal")
            return tz_cache[key]
        for rec in self:
            self_addrs = get_addrs(rec.user_id or self.env.user)
            preview = (rec.body_preview or "").strip()
            subject = (rec.subject or "").strip()

            rec.is_short = bool(preview) and len(preview) < 280

            last_sentence = preview.rsplit(".", 1)[-1] if preview else ""
            rec.is_question = bool(
                _QUESTION_RE.search(subject) or _QUESTION_RE.search(last_sentence)
            )

            rec.is_action_request = bool(
                _ACTION_REQUEST_RE.search(subject)
                or _ACTION_REQUEST_RE.search(preview)
            )

            to_addrs = (rec.email_to or "").lower()
            cc_addrs = (rec.email_cc or "").lower()
            from_addrs = (rec.email_from or "").lower()
            rec.is_to_me = any(addr in to_addrs for addr in self_addrs)
            rec.is_cc_to_me = (
                not rec.is_to_me
                and any(addr in cc_addrs for addr in self_addrs)
            )
            rec.is_from_me = any(addr in from_addrs for addr in self_addrs)

            if rec.date:
                # ⚠️ Le fuseau du PROPRIÉTAIRE était déjà un progrès sur
                # l'heure UTC, et c'est encore le mauvais fuseau.
                # Kooti et al. 2015 mesure l'heure locale de CELUI QUI ÉCRIT :
                # un client de Montréal qui écrit à 10 h écrit en heures de
                # bureau, que je le lise de Montréal ou d'Auckland. Mesuré sur
                # BF le 2026-09-13 : 10 570 lignes sur 16 178 portaient le
                # drapeau, parce que le fuseau Odoo du propriétaire est
                # `Pacific/Auckland` et que les heures de bureau du Québec y
                # tombent la nuit.
                offset = rec._sender_utc_offset()
                if offset is not None:
                    local = rec.date + offset
                    rec.is_late_night = (
                        local.hour < 8
                        or local.hour >= 18
                        or local.weekday() >= 5
                    )
                elif rec._sender_clock_is_meaningless():
                    # Une machine qui date en UTC ne dit rien de son heure de
                    # bureau : elle n'en a pas. Mieux vaut pas de signal qu'un
                    # signal qui parle du serveur.
                    rec.is_late_night = False
                else:
                    local = pytz.utc.localize(rec.date).astimezone(
                        get_tz(rec.user_id or self.env.user))
                    rec.is_late_night = (
                        local.hour < 8
                        or local.hour >= 18
                        or local.weekday() >= 5
                    )
            else:
                rec.is_late_night = False

            rec.is_likely_thread = False  # set below by SQL recomputation

            headers = (rec.raw_headers or "").lower()
            email_from = (rec.email_from or "").lower()

            # 🔴 La recette « calendar » du catalogue cherchait l'en-tête
            # Content-Type contenant text/calendar. Elle ne pouvait JAMAIS se
            # déclencher : `raw_headers` ne garde que les en-têtes de PREMIER
            # NIVEAU, et une invitation est un multipart/* dont une PARTIE est
            # text/calendar. Mesuré sur BF le 2026-09-13 : 8 432 lignes portent
            # un Content-Type, 7 383 disent multipart, ZÉRO dit text/calendar.
            # C'est le miroir de la garde « une règle sans condition ne se
            # déclenche jamais » : ici la condition existe et ne rencontre
            # rien.
            rec.is_invitation = bool(
                rec.has_calendar_part
                or "text/calendar" in headers
                or _INVITATION_SUBJECT_RE.search(subject)
            )
            sender_domain = email_from.split("@")[-1] if "@" in email_from else ""
            rec.is_bulk = (
                "list-unsubscribe" in headers
                or any(d in sender_domain for d in _BULK_DOMAINS)
                or bool(self._NOTIFICATION_PATTERNS.search(email_from))
            )

        # is_likely_thread: per-thread sibling count + most-recent activity.
        roots = [r.thread_root_id for r in self if r.thread_root_id]
        if roots:
            self.env.cr.execute(
                """
                SELECT thread_root_id, COUNT(*) AS cnt, MAX(date) AS last_date
                FROM bf_email
                WHERE thread_root_id = ANY(%s)
                  AND active = TRUE
                GROUP BY thread_root_id
                """,
                [roots],
            )
            stats = {row[0]: (row[1], row[2]) for row in self.env.cr.fetchall()}
            cutoff = fields.Datetime.now() - timedelta(hours=48)
            for rec in self:
                if not rec.thread_root_id:
                    continue
                cnt, last_date = stats.get(rec.thread_root_id, (1, None))
                rec.is_likely_thread = cnt > 1 and last_date and last_date >= cutoff

    @api.depends("date", "direction", "status")
    def _compute_external_age(self):
        now = fields.Datetime.now()
        for rec in self:
            if rec.direction != "in" or not rec.date:
                rec.external_age_hours = 0.0
                continue
            if rec.status == "replied":
                rec.external_age_hours = rec.response_time_hours or 0.0
            else:
                delta = now - rec.date
                rec.external_age_hours = round(delta.total_seconds() / 3600, 2)

    # Un champ calculé non stocké n'est pas cherchable : sans cette méthode,
    # `("external_age_hours", ">=", 24)` fait journaliser « Non-stored field
    # bf.email.external_age_hours cannot be searched » et le domaine ne ramène
    # RIEN — la tuile « En attente de réponse » comptait donc zéro en silence.
    # Le stocker serait faux : sa valeur dépend de `now` et serait périmée dès
    # l'écriture. On traduit plutôt vers les champs stockés qui la portent.
    _OPERATEURS_AGE = {
        "=": lambda a, b: a == b,
        "!=": lambda a, b: a != b,
        "<": lambda a, b: a < b,
        "<=": lambda a, b: a <= b,
        ">": lambda a, b: a > b,
        ">=": lambda a, b: a >= b,
    }

    def _search_external_age_hours(self, operator, value):
        """Traduit une recherche sur l'âge vers `date` et `response_time_hours`.

        Trois cas, exactement ceux de `_compute_external_age` : répondu → la
        valeur EST `response_time_hours`, qui est stocké ; non répondu → l'âge
        se lit sur `date`, donc l'opérateur se RENVERSE (plus vieux = date plus
        petite) ; ni entrant ni daté → la valeur vaut 0.0.
        """
        compare = self._OPERATEURS_AGE.get(operator)
        if compare is None:
            raise NotImplementedError(
                _("Operator %s is not supported on \"Waiting age\".", operator)
            )
        seuil = fields.Datetime.now() - timedelta(hours=value)
        renverse = {"<": ">", "<=": ">=", ">": "<", ">=": "<=",
                    "=": "=", "!=": "!="}[operator]
        domaine = [
            "|",
            "&", "&", "&",
            ("direction", "=", "in"), ("date", "!=", False),
            ("status", "=", "replied"),
            ("response_time_hours", operator, value),
            "&", "&", "&",
            ("direction", "=", "in"), ("date", "!=", False),
            ("status", "!=", "replied"),
            ("date", renverse, seuil),
        ]
        # Sortants et sans-date valent 0.0 : ils n'entrent que si 0 satisfait
        # la comparaison demandée.
        if compare(0.0, value):
            domaine = ["|"] + domaine + [
                "|", ("direction", "!=", "in"), ("date", "=", False),
            ]
        return domaine

    # ------------------------------------------------------------------
    # Nightly cron: recompute expected_reply_minutes per partner
    # ------------------------------------------------------------------
    @api.model
    def _cron_recompute_expected_reply(self):
        """Update expected_reply_minutes per partner via 30d rolling median.

        Lightweight: one SQL aggregating reply times by partner_id, written
        back to all matching bf.email rows. Runs once daily.
        """
        cutoff = fields.Datetime.now() - timedelta(days=30)
        self.env.cr.execute(
            """
            WITH medians AS (
                SELECT partner_id,
                       PERCENTILE_CONT(0.5) WITHIN GROUP (
                           ORDER BY response_time_hours
                       ) * 60 AS median_minutes
                  FROM bf_email
                 WHERE response_time_hours > 0
                   AND date >= %s
                   AND partner_id IS NOT NULL
                 GROUP BY partner_id
            )
            UPDATE bf_email be
               SET expected_reply_minutes = m.median_minutes
              FROM medians m
             WHERE be.partner_id = m.partner_id
            """,
            [cutoff],
        )
        _logger.info(
            "bf.email expected_reply_minutes: %s rows updated", self.env.cr.rowcount,
        )

    # ------------------------------------------------------------------
    # Auto-link orphans cron: associate IMAP rows to partners' open task
    # ------------------------------------------------------------------
    @api.model
    def _cron_auto_link_orphans(self):
        """Auto-link IMAP orphan emails to a partner's single open task/ticket.

        Conservative: only links if exactly one open project.task (or
        helpdesk.ticket if installed) belongs to the partner — never if
        ambiguous. Lookup window controlled by
        ``bf_email.auto_link_threshold_days`` (default 14).

        Does not post on the target chatter — it's a soft link only. The
        user can still rerouter to push the body via the wizard.

        Per-account: the threshold lives on bf.email.account.auto_link_threshold_days.
        Falls back to 14d for chatter-only rows (no account_id).
        """
        now = fields.Datetime.now()
        Account = self.env["bf.email.account"].sudo()
        # Per-account cutoffs — pick the most permissive (oldest cutoff) and
        # filter again per-row below.
        accounts = Account.search([("active", "=", True)])
        default_threshold = 14
        max_threshold = max(
            [a.auto_link_threshold_days or default_threshold for a in accounts],
            default=default_threshold,
        )
        cutoff_max = now - timedelta(days=max_threshold)
        orphans = self.sudo().search([
            ("source", "=", "imap"),
            ("res_model", "=", False),
            ("partner_id", "!=", False),
            ("date", ">=", cutoff_max),
            ("is_handled", "=", False),
            ("category", "in", ["client", "vendor"]),
        ], limit=200)
        # Filter to each row's own per-account threshold.
        def within_threshold(rec):
            t = (rec.account_id.auto_link_threshold_days
                 if rec.account_id else default_threshold) or default_threshold
            return rec.date >= now - timedelta(days=t)
        orphans = orphans.filtered(within_threshold)
        linked = 0
        for email in orphans:
            # Chercher sous le propriétaire de la ligne. En
            # superutilisateur, B recevait le nom d'une tâche d'un projet
            # privé de A (même client), et la passerelle y classait la suite.
            owner = email.user_id
            if not owner or owner._is_superuser():
                continue
            Task = self.env["project.task"].with_user(owner)
            Ticket = (self.env["helpdesk.ticket"].with_user(owner)
                      if "helpdesk.ticket" in self.env else None)
            partner_id = email.partner_id.id
            target = None
            tasks = Task.search([
                ("partner_id", "=", partner_id),
                ("state", "in", ["01_in_progress", "02_changes_requested"]),
                ("active", "=", True),
            ], limit=2)
            if len(tasks) == 1:
                target = tasks
            elif Ticket is not None:
                tickets = Ticket.search([
                    ("partner_id", "=", partner_id),
                    ("closed", "=", False),
                ], limit=2)
                if len(tickets) == 1:
                    target = tickets
            if target:
                email.write({
                    "res_model": target._name,
                    "res_id": target.id,
                    "record_name": (target.sudo().display_name or "")[:200],
                })
                linked += 1
        _logger.info(
            "bf.email auto-link orphans: %s/%s rows linked",
            linked, len(orphans),
        )

    @api.depends("thread_root_id", "user_id")
    def _compute_thread_count(self):
        for rec in self:
            if not rec.thread_root_id:
                rec.thread_count = 1
                continue
            rec.thread_count = self.with_context(active_test=False).search_count([
                ("thread_root_id", "=", rec.thread_root_id),
                ("user_id", "=", rec.user_id.id),
            ])

    # ------------------------------------------------------------------
    # Needaction (menu badge for unread count)
    # ------------------------------------------------------------------
    @api.model
    def _needaction_domain_get(self):
        return [("status", "=", "new")]

    # ------------------------------------------------------------------
    # Auto mark-as-read on form open
    # ------------------------------------------------------------------
    @api.model
    @api.readonly
    def web_search_read(self, domain, specification, offset=0, limit=None,
                        order=None, count_limit=None):
        """Afficher une LISTE ne marque rien comme lu.

        Odoo implémente ``web_search_read`` en ``records.web_read(...)``
        (``addons/web/models/models.py``), donc tout rendu de liste, de kanban
        ou de tableau de bord passait par le marquage ci-dessous et basculait à
        ``read`` chaque ligne ``new`` retournée. Deux conséquences mesurées :
        le compteur de non-lus et le filtre ``new`` se vidaient avant que
        quiconque ait ouvert le message, et chaque client ouvert écrivait la
        même ligne au même instant — six écritures concurrentes par courriel
        entrant, donc autant d'échecs de sérialisation rejoués par Odoo.


        Le drapeau de contexte réserve le marquage au chargement d'un vrai
        formulaire, qui appelle ``web_read`` directement.

        ``@api.readonly`` est repris de la méthode de base : maintenant que ce
        chemin n'écrit plus, l'annotation redevient exacte et une lecture de
        liste reste dirigeable vers un réplica. Sans réplica configuré ici, le
        curseur « readonly » est un curseur normal et le décorateur est inerte.
        """
        return super(
            BfEmail, self.with_context(bf_email_reading_list=True)
        ).web_search_read(
            domain, specification, offset=offset, limit=limit,
            order=order, count_limit=count_limit,
        )

    def web_read(self, specification):
        result = super().web_read(specification)
        if self.env.context.get("bf_email_reading_list"):
            return result
        new_recs = self.filtered(lambda r: r.status == "new")
        if new_recs:
            # Only flip rows the current user may actually write. The
            # "admin sees all (read-only)" rule grants read on other people's
            # mail, so any list surfacing a foreign row (thread view, filter
            # cleared) would otherwise raise AccessError for the whole
            # request. Reading someone else's mailbox must not mark it read
            # on their behalf either.
            new_recs._filtered_access("write").write({"status": "read"})
        return result

    # ------------------------------------------------------------------
    # Auto-replied: when an outbound row is created with in_reply_to set,
    # flip the matching inbound row's status to 'replied'.
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        vals_list = self._bf_sans_defauts_sensibles(vals_list)
        self._bf_garde_message_source(vals_list)
        for vals in vals_list:
            self.browse()._bf_garde_lien_et_proprietaire(vals, creation=True)
        records = super().create(vals_list)
        # : un message qui rejoint un fil déjà en sourdine naît en
        # sourdine. Sans ça, mettre un fil en sourdine ne tiendrait que
        # jusqu'au message suivant, c'est-à-dire jusqu'à ce que ça compte.
        records._inherit_thread_mute()
        # Un envoi dans un fil déjà traité naît traité.
        records._inherit_thread_handled()
        for rec in records:
            if rec.direction != "out" or not rec.in_reply_to:
                continue
            parent = self.search([
                ("message_id_header", "=", rec.in_reply_to),
                ("direction", "=", "in"),
                ("status", "in", ("new", "read")),
                ("user_id", "=", rec.user_id.id),
            ], limit=1)
            if parent:
                parent.write({"status": "replied"})
        # Apply user-defined rules (auto-categorization, set_handled, etc.)
        try:
            records._apply_rules()
        except Exception:
            _logger.warning(
                "bf.email: rule engine failed during create()", exc_info=True,
            )
        records._notify_inbox_changed("new")
        return records

    def write(self, vals):
        self._bf_garde_message_source([vals])
        self._bf_garde_lien_et_proprietaire(vals)
        res = super().write(vals)
        # Une copie d'Envoyés promue vers le chatter ou la passerelle
        # entre en boîte par la 2e branche de `_inbox_domain` : même règle
        # qu'à la création.
        if vals.get("source") in ("chatter", "gateway"):
            self._inherit_thread_handled()
        # Only the fields that move a row between folders are worth a tick.
        # Everything else (body recompute, imap_uid bookkeeping) would wake
        # every open window for nothing.
        if BUS_TICK_FIELDS & set(vals):
            self._notify_inbox_changed("state")
        return res

    # Ces champs ne prennent JAMAIS de défaut.
    _BF_CHAMPS_SANS_DEFAUT = ("account_id", "mail_message_id", "res_model", "res_id")
    _BF_CHAMPS_BRUTS = frozenset(("raw_headers", "raw_rfc822"))

    @api.model
    def _bf_sans_defauts_sensibles(self, vals_list):
        """Le compte, le message, le dossier et le propriétaire d'une ligne ne
        viennent que des valeurs données, jamais d'un défaut.

        Odoo ajoute les défauts APRÈS les gardes, qui ne lisaient que les
        valeurs données. Un ``ir.default`` PERSONNEL (que tout interne pose
        pour lui-même) joue pour toute création faite sous son uid, en `sudo`
        compris (`mobile_compose` → `_compose_home` crée la ligne en `sudo`,
        et une création en superutilisateur saute toutes les gardes) : B y
        mettait ``mail_message_id`` (note privée de A, dont le corps se
        calcule en superutilisateur), ``res_model``/``res_id`` ou le compte de
        A. Les ``default_<champ>`` du CONTEXTE, eux, atteignaient une création
        sans `sudo` (Odoo 18 les retire en passant en superutilisateur :
        `clean_context`).

        Aucun code ne se sert d'un tel défaut. Le propriétaire
        absent reste l'usager courant, le défaut du champ, sans contexte.
        """
        propres = []
        for vals in vals_list:
            vals = dict(vals)
            for champ in self._BF_CHAMPS_SANS_DEFAUT:
                vals.setdefault(champ, False)
            vals.setdefault("user_id", self.env.uid)
            propres.append(vals)
        return propres

    def _bf_compte_du_proprietaire(self):
        """Garde à l'effet : le compte de la ligne s'il est une
        boîte de son propriétaire, sinon un compte vide.

        Tout ce qui agit au serveur IMAP depuis une ligne (rangement de
        « Traité », règles, pourriel, remise en boîte, étoile, lecture des
        en-têtes) passe par ici. Une ligne confiée à un collègue (« Confier
        à », relève d'absence) garde le compte de celui qui l'a reçue : elle
        se traite dans Odoo, sa copie reste dans la boîte d'origine
        (choix délibéré). Ferme aussi tout chemin qui
        poserait un compte étranger sans passer par les gardes.
        """
        self.ensure_one()
        compte = self.account_id.sudo()
        if compte and compte.user_id == self.user_id:
            return compte
        return compte.browse()

    @api.model
    def _bf_proprietaire_lit(self, message, owner):
        """``owner`` peut-il lire ``message``, sous SES droits ?

        Jamais en superutilisateur : `with_user` retire le sudo. Un compte sans
        propriétaire ne rattache rien.
        """
        if not owner or not message:
            return False
        try:
            message.with_user(owner).check_access("read")
        except AccessError:
            return False
        return True

    def _bf_garde_lien_et_proprietaire(self, vals, creation=False):
        """Une ligne ne se lie qu'à une fiche
        où l'on peut écrire un message, et ne change pas de propriétaire par
        RPC.

        Odoo ne relit pas la règle d'accès après un `write`. B écrivait sur SA
        ligne `res_model`/`res_id` d'une tâche privée de A : la passerelle y
        classait ensuite toute réponse à cette ligne, en superutilisateur. Et
        `user_id` mettait la ligne dans la boîte d'une autre personne.
        « Confier à » passe par le moteur de règles et la relève d'absence,
        qui écrivent `user_id` en superutilisateur. Même borne que
        `_bf_garde_message_source` : les appels portés par une requête.

        La borne n'est plus `request`. Odoo 18 retire la requête
        de la pile pendant un appel XML-RPC ou `/jsonrpc` (`borrow_request`
        dans `dispatch_rpc`) : un script externe muni de la clé API d'un
        usager passait sans contrôle. Sont exemptés le superutilisateur et les
        chemins internes (crons : `chemin_interne.py`). Le compte
        (`_bf_garde_compte`) est jugé même là : les crons posent toujours le
        compte du propriétaire de la ligne.
        """
        if self.env.su:
            return
        self._bf_garde_compte(vals, creation)
        if est_interne():
            return
        # Les en-têtes et la copie brute décident du désabonnement, du pourriel, de `is_bulk`. Sur une ligne
        # confiée, le collègue y posait un `mailto:` et faisait partir des
        # courriels de l'adresse du titulaire. Seule la relève les écrit.
        if not creation and self._BF_CHAMPS_BRUTS.intersection(vals):
            raise AccessError(_(
                "The original headers and raw copy of an email are written "
                "by the mail fetch only."))
        if "user_id" in vals:
            nouveau = vals["user_id"]
            nouveau = nouveau.id if hasattr(nouveau, "id") else nouveau
            if any(rec.user_id.id != nouveau for rec in self):
                raise AccessError(_("An email does not change owner."))
        if "res_model" in vals or "res_id" in vals:
            for rec in self or [None]:
                model = vals.get("res_model", rec.res_model if rec else False)
                res_id = vals.get("res_id", rec.res_id if rec else False)
                if model and res_id:
                    self._bf_check_link_target(model, res_id)

    def _bf_garde_compte(self, vals, creation=False):
        """Une ligne ne porte qu'une boîte de son propriétaire.

        Le rangement de « Traité » (`_imap_writeback_move`) et l'étoile
        (`_cron_imap_flag_writeback`) agissent, en superutilisateur, dans la
        boîte IMAP de ``account_id``. Odoo ne contrôle pas l'accès à la fiche
        visée par un many2one : B posait sur SA ligne le compte de A, puis
        « Traité » archivait ou l'étoile marquait le courriel de même
        Message-ID dans la boîte de A. Aucune boîte n'est partagée entre
        personnes (sur une base réelle, la seule exception relevée était un
        reste d'essai).

        Seules les lignes dont le compte CHANGE sont jugées : « Confier à » et
        la relève d'absence passent une ligne à un collègue en superutilisateur
        sans toucher au compte, et la ligne confiée reste écrivable.

        À la création, le compte ne vient jamais d'un défaut
        (`_bf_sans_defauts_sensibles`). Pas d'exception pour l'administrateur courriel : il ne
        lit pas les boîtes des autres. Tout appel hors superutilisateur, avec
        ou sans requête : voir `_bf_garde_lien_et_proprietaire`.
        """
        if "account_id" not in vals or (not creation and not self):
            return
        compte = vals["account_id"]
        compte = compte.id if hasattr(compte, "id") else compte
        if not compte:
            return
        if creation:
            proprietaire = vals.get("user_id") or self.env.uid
            proprietaire = proprietaire.id if hasattr(proprietaire, "id") else proprietaire
            proprietaires = self.env["res.users"].browse(proprietaire)
        else:
            proprietaires = self.filtered(
                lambda r: r.account_id.id != compte).mapped("user_id")
            # Propriétaire changé dans le même `write` : juger le nouveau.
            nouveau = vals.get("user_id")
            nouveau = nouveau.id if hasattr(nouveau, "id") else nouveau
            if proprietaires and nouveau:
                proprietaires = self.env["res.users"].browse(nouveau)
        if not proprietaires:
            return
        titulaire = self.env["bf.email.account"].sudo().with_context(
            active_test=False).browse(compte).exists().user_id
        if not titulaire or proprietaires != titulaire:
            raise AccessError(_(
                "An email can only belong to one of its owner's mailboxes."))

    @api.model
    def _bf_check_link_target(self, model, res_id):
        """La fiche visée existe et l'usager courant peut y écrire un message
        (``_mail_post_access`` du modèle, lecture pour une ligne de la boîte)."""
        if model not in self.env or self.env[model]._abstract or self.env[model]._transient:
            raise AccessError(_("Unknown folder: %s", model))
        record = self.env[model].browse(res_id).exists()
        if not record:
            raise AccessError(_("Folder not found."))
        record.check_access(self._bf_post_operation(record))

    @api.model
    def _bf_post_operation(self, record):
        if record._name in _NON_FILING_MODELS:
            return "read"
        return getattr(record, "_mail_post_access", "write") or "write"

    def _bf_garde_message_source(self, vals_list):
        """On ne rattache à sa ligne qu'un message qu'on peut lire.

        `body_html`, `email_to`, les pièces jointes… se calculent depuis
        `mail_message_id` en superutilisateur (calculs stockés). Le rattachement
        doit donc exiger le droit de lire le message visé, sans quoi la ligne
        en exposerait le contenu.

        Les crons de projection et la passerelle, qui créent les lignes au nom
        du propriétaire, ne changent pas de comportement : ils courent sous
        `chemin_interne`. La borne d'avant, `request`, laissait passer
        tout appel XML-RPC ou `/jsonrpc`, qu'Odoo 18 sert sans requête.
        """
        if self.env.su or est_interne():
            return
        ids = {vals.get("mail_message_id") for vals in vals_list if vals.get("mail_message_id")}
        if ids:
            self.env["mail.message"].browse(list(ids)).check_access("read")

    def _notify_inbox_changed(self, reason):
        """Tell each owner's open windows that their inbox moved.

        ⚠️ Sends a tick, never the mail. The payload rides a per-partner
        broadcast channel; who may read a ``bf.email`` row is decided by
        record rules the bus never consults. The client re-queries through the
        ORM, which does. Putting a subject or a sender in here would hand a
        second, unguarded read path to anyone sharing a partner.

        Grouped by owner so one ``create`` of fifty rows costs one message per
        owner rather than fifty. A cron pass calls ``create`` per message
        though, so the client still debounces.

        Sent inside the transaction, like the calendar reminder does: a pass
        that rolls back must not have announced anything.
        """
        partners = self.mapped("user_id.partner_id")
        if not partners:
            return
        Bus = self.env["bus.bus"].sudo()
        for partner in partners:
            try:
                Bus._sendone(partner, BUS_CHANNEL, {"reason": reason})
            except Exception:
                _logger.warning(
                    "bf.email: bus tick failed for partner %s", partner.id,
                    exc_info=True,
                )

    def _rule_owner_context(self, owner):
        """Resolve once per owner what several clauses would each re-query.

        ``_get_self_addresses`` hits ``bf.email.account`` every call; without
        this, a rule set with three address-aware clauses would run that search
        three times per message.
        """
        addresses = self._get_self_addresses(user=owner)
        return {
            "self_addresses": addresses,
            "self_domains": {a.split("@", 1)[1] for a in addresses if "@" in a},
        }

    def _apply_rules(self, allow_outbound=True, rules=None):
        """Run the applicable bf.email.rule definitions over each record.

        Rules are evaluated in (sequence, id) order, personal rules and
        company-wide rules together. The first rule to claim a target wins;
        later rules can still set untouched targets unless an earlier one set
        ``stop_processing``.

        ``allow_outbound=False`` keeps the classification and the filing but
        holds back everything that leaves the building — the forwards AND the
        absence replies. ``action_replay_rules`` passes it: re-running rules
        over an archive must not put months of old mail back on the wire, and
        must certainly not tell three months of correspondents that somebody
        is away.

        ``rules`` narrows the walk to a given recordset instead of everything
        the owner owns. That is what « appliquer cette règle maintenant »
        passes: applying one rule after the fact must not quietly re-file the
        same message through the twelve others as a side effect.
        """
        if not self:
            return
        # L'ajout d'un lot de vieux courriels retenus classe (catégorie,
        # priorité, traité) sans rien faire sortir ni bouger : ni renvoi, ni
        # réponse d'absence, ni déplacement IMAP.
        local_only = bool(self.env.context.get("bf_email_rules_local_only"))
        if local_only:
            allow_outbound = False
        Rule = self.env["bf.email.rule"].sudo()
        # Group records by owner so each user's rule set and address set are
        # resolved once.
        by_user = {}
        for rec in self:
            by_user.setdefault(rec.user_id.id, self.env["bf.email"])
            by_user[rec.user_id.id] |= rec

        auto_handled = self.browse()
        # folder -> recordset, so one IMAP connection serves every move to the
        # same destination instead of one connection per message.
        moves = {}
        forwards = []

        for uid, records in by_user.items():
            if rules is not None:
                # Keep the engine's own ordering even on a hand-picked set:
                # « first rule to claim a target wins » is only meaningful if
                # the walk is still in (sequence, id) order.
                applicable = rules.sudo().filtered(
                    lambda r: not r.user_id or r.user_id.id == uid
                ).sorted(lambda r: (r.sequence, r.id))
            else:
                applicable = Rule.search([
                    "|", ("user_id", "=", uid), ("user_id", "=", False),
                ])
            if not applicable:
                continue
            owner = self.env["res.users"].browse(uid) if uid else self.env.user
            ctx = self._rule_owner_context(owner)
            for rec in records:
                taken = set()
                vals = {}
                extras = {}
                for rule in applicable:
                    if not rule._match(rec, ctx):
                        continue
                    rule_vals, rule_extras = rule._plan_actions(rec, taken)
                    vals.update(rule_vals)
                    if "folder" in rule_extras:
                        extras.setdefault("folder", rule_extras["folder"])
                    for rule_id in rule_extras.get("forward_rules", []):
                        extras.setdefault("forward_rules", []).append(rule_id)
                    if rule.stop_processing:
                        break
                if vals and local_only:
                    # Relecture adverse : « Les ajouter à la boîte »
                    # veut dire en boîte. Une ligne traitée encore dans
                    # l'INBOX du serveur serait rangée dans l'heure par le
                    # balayage : un déplacement promis absent. On classe,
                    # sans traiter, reporter ni confier.
                    for cle in ("is_handled", "handled_at", "snoozed_until",
                                "user_id"):
                        vals.pop(cle, None)
                if vals:
                    # « Confier à » est le seul chemin d'une
                    # ligne vers la boîte d'autrui. `write` le refuse par RPC ;
                    # le moteur le pose en superutilisateur, en DERNIER : après
                    # la passation, l'usager ne peut plus écrire la ligne.
                    route_user = vals.pop("user_id", None)
                    if vals:
                        rec.write(vals)
                    if route_user is not None:
                        rec.sudo().write({"user_id": route_user})
                    if vals.get("is_handled"):
                        auto_handled |= rec
                folder = extras.get("folder")
                if folder:
                    moves.setdefault(folder, self.browse())
                    moves[folder] |= rec
                if allow_outbound and extras.get("forward_rules"):
                    forwards.append((rec, extras["forward_rules"]))

        # An explicit destination folder supersedes the archive writeback: the
        # message must land in one place, not be copied twice and expunged once.
        moved = self.browse()
        for folder, rows in ({} if local_only else moves).items():
            targets = rows.filtered(
                lambda r: r._bf_compte_du_proprietaire().writeback_archive
            )
            # Rows whose account has no writeback are NOT counted as moved:
            # nothing happened to them, so they must still get the archive
            # writeback below if a rule also marked them handled. Saying so
            # out loud — a rule that quietly does nothing is worse than one
            # that fails.
            skipped = rows - targets
            if skipped:
                _logger.info(
                    "bf.email : déplacement vers %r ignoré pour %s ligne(s) "
                    "— compte sans réécriture IMAP (ids %s)",
                    folder, len(skipped), skipped.ids[:20],
                )
            if not targets:
                continue
            moved |= targets
            try:
                targets._imap_writeback_move(folder)
            except Exception:
                _logger.warning(
                    "bf.email: déplacement IMAP vers %r impossible "
                    "(règle)", folder, exc_info=True,
                )

        # Mirror action_archive's bilateral IMAP writeback for rule-driven
        # auto-handles. Skip rows whose account has writeback disabled, and
        # rows a rule already filed somewhere explicit.
        writeback_rows = (auto_handled - moved).filtered(
            lambda r: r._bf_compte_du_proprietaire().writeback_archive
        )
        if writeback_rows and not local_only:
            try:
                writeback_rows._imap_writeback_archive()
            except Exception:
                _logger.warning(
                    "bf.email rule auto-handle IMAP writeback failed",
                    exc_info=True,
                )

        # Forwarding last: everything the rules decided about this message is
        # already written, so a failure here cannot leave the row half-filed.
        for rec, rule_ids in forwards:
            for rule in Rule.browse(rule_ids):
                try:
                    rule._forward(rec)
                except Exception:
                    _logger.warning(
                        "bf.email.rule %s: réacheminement de bf.email %s "
                        "en échec", rule.id, rec.id, exc_info=True,
                    )

        if allow_outbound:
            self._apply_absence()

    def _apply_absence(self):
        """Answer, once, whoever wrote while the owner is away.

        Runs after the rules, deliberately: a rule may have handed the row to
        somebody else or marked it handled, and the absence answer should see
        the message as the rules left it. A rule that files a newsletter out
        of the box also spares it an absence reply, which is the right
        outcome and costs no extra guard.
        """
        if not self:
            return
        Absence = self.env["bf.email.absence"].sudo()
        by_user = {}
        for rec in self:
            if rec.direction != "in" or not rec.user_id:
                continue
            by_user.setdefault(rec.user_id.id, self.browse())
            by_user[rec.user_id.id] |= rec

        for uid, records in by_user.items():
            owner = self.env["res.users"].browse(uid)
            absence = Absence._active_for(owner)
            if not absence:
                continue
            ctx = self._rule_owner_context(owner)
            for rec in records:
                try:
                    absence._send(rec, ctx)
                except Exception:
                    _logger.warning(
                        "bf.email.absence %s: réponse à bf.email %s en échec",
                        absence.id, rec.id, exc_info=True,
                    )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_mark_read(self):
        self.filtered(lambda r: r.status == "new").write({"status": "read"})

    def action_mark_replied(self):
        self.write({"status": "replied"})

    def action_archive(self):
        """Sortir de la boîte de réception sans toucher au statut.

        Préserve `read`/`replied` afin de conserver l'historique. Par défaut,
        déplace aussi le message côté IMAP vers `Archives/{YYYY}` selon
        ``bf.email.account.writeback_archive`` (ON par défaut depuis 18.0.4.0.0).

        Pour un seul enregistrement, ré-ouvre le formulaire avec un flag
        de contexte ``bf_email_just_handled`` afin que le bouton « Remettre »
        agisse comme un undo transitoire (disparaît au rechargement).
        """
        self.write({
            "is_handled": True,
            "handled_at": fields.Datetime.now(),
        })
        # Bilateral IMAP archive: per-account gate. Rows without an account
        # (chatter/gateway) skip naturally; account.writeback_archive=False
        # also skips.
        # Seulement la boîte du propriétaire (ligne confiée : rien
        # au serveur, et plus d'AccessError sur le compte d'un collègue).
        writeback_rows = self.filtered(
            lambda r: r._bf_compte_du_proprietaire().writeback_archive
        )
        if writeback_rows and self.env.context.get("bf_email_defer_writeback"):
            # Depuis la boîte web, l'écriture IMAP (1 à 2 s vers le
            # serveur, mesuré) ne retient plus la réponse. Elle part au cron
            # déclenché à l'instant ; voir `_cron_imap_writeback_pending`.
            # Relecture adverse : seulement ce que l'écriture déplacerait
            # (compte actif, Message-ID, encore en INBOX). Le reste suit le
            # chemin d'avant, synchrone : une ligne d'un compte désactivé
            # reste traitée sans rebondir.
            differees = writeback_rows.filtered(
                lambda r: r.account_id.active and r.message_id_header
                and r.imap_in_inbox)
            if differees:
                differees.write({"imap_writeback_pending": True})
                self.env.ref(
                    "bf_email_management.ir_cron_bf_email_writeback_pending"
                ).sudo()._trigger()
            writeback_rows -= differees
        if writeback_rows:
            try:
                writeback_rows._imap_writeback_archive()
            except Exception:
                _logger.warning(
                    "bf.email IMAP writeback archive failed", exc_info=True,
                )
        # Close the row's own open reminder activities — a treated email
        # shouldn't keep nagging. Only activities carried by the bf.email
        # row itself; task/ticket activities are never touched.
        open_activities = self.activity_ids
        if open_activities:
            try:
                open_activities.action_feedback(
                    feedback=_("Email marked \"Handled\"."),
                )
            except Exception:
                _logger.warning(
                    "bf.email: closing activities on archive failed",
                    exc_info=True,
                )
        # Only re-open the form (with undo context flag) when explicitly
        # asked by the form-header caller. List inline / bulk callers
        # don't pass the flag, so they get None back and the list simply
        # refreshes in place — no navigation.
        if len(self) == 1 and self.env.context.get("with_undo_redirect"):
            return {
                "type": "ir.actions.act_window",
                "res_model": self._name,
                "res_id": self.id,
                "view_mode": "form",
                "views": [[False, "form"]],
                "target": "current",
                "context": {**self.env.context, "bf_email_just_handled": True},
            }

    def action_unhandle(self):
        """Remettre dans la boîte de réception — des DEUX côtés.

        Archiver était bilatéral (le message part vers ``Archives/{YYYY}`` sur
        le serveur IMAP) alors que restaurer ne touchait que les champs Odoo.
        Conséquence : la ligne revenait « en boîte » sans que le message y
        revienne, et comme le cron miroir avait déjà mis ``imap_in_inbox`` à
        faux, elle échouait au filtre de la boîte de réception. Le message
        n'était plus joignable ni depuis l'app, ni depuis la vraie INBOX —
        il fallait aller le rechercher à la main dans le webmail.

        Supportable tant qu'archiver était un clic délibéré sur un formulaire.
        Depuis que c'est un balayage du doigt sur un téléphone, c'est l'erreur
        que tout le monde fait.
        """
        # Une copie du dossier « Sent » revient en boîte par la règle
        # de `_inbox_domain`, sans bouger. La « restaurer » la copierait dans
        # l'INBOX du serveur, où notre propre envoi n'a rien à faire.
        # 11.54.1 : la garde porte sur `_is_our_send` (la direction, ou le
        # dossier des envoyés du compte quel que soit son nom), plus sur le
        # seul nom « Sent ». Un envoi rangé ailleurs (archivé depuis
        # Thunderbird, `[Gmail]/Sent Mail`, `Sent Items`) était copié dans
        # l'INBOX du serveur. Il oublie désormais son emplacement et revient
        # en boîte par la branche « emplacement inconnu », sans bouger au
        # serveur. Une copie encore dans « Sent » aussi : gardé, son UID
        # périmé laissait la passe 3 du miroir la retraiter en cinq minutes.
        # 11.55.0 (relecture adverse) : la corbeille et « Pourriel » déplacent
        # au serveur même sans « Réécriture des archives » ; les annuler doit
        # donc ramener le message dans les mêmes conditions, sinon il restait
        # dans Junk ou Trash, hors de toute liste, jusqu'à la purge du serveur.
        # La boîte du propriétaire seulement ; une
        # ligne confiée se rouvre dans Odoo (lire le compte d'autrui levait).
        restorable = self.filtered(
            lambda r: r.is_handled and r._bf_compte_du_proprietaire()
            and (r._bf_compte_du_proprietaire().writeback_archive or r.report_kind
                 or (not r.active and (r.imap_folder or "") == "Trash"))
            and r.message_id_header
            and not r.imap_in_inbox and not r._is_our_send()
        )
        parked_out = self.filtered(
            lambda r: r.is_handled and r.source == "imap" and r.imap_folder
            and not r.imap_in_inbox and r._is_our_send()
        )
        # 11.55.0 : `active` et `report_kind` aussi. La corbeille et le
        # signalement désactivent la ligne ; « Annuler » (`z`) passait par ici
        # et la remettait « non traitée » mais INVISIBLE, ni en boîte ni
        # ailleurs, pendant que le message, lui, revenait dans l'INBOX.
        self.write({"is_handled": False, "handled_at": False,
                    "snoozed_until": False, "active": True,
                    "report_kind": False, "reported_at": False,
                    # Défait avant le passage du cron, rien à ranger.
                    "imap_writeback_pending": False})
        if parked_out:
            parked_out._imap_forget_location()
        if restorable:
            try:
                restorable._imap_writeback_restore()
            except Exception:
                _logger.warning(
                    "bf.email IMAP writeback restore failed", exc_info=True,
                )

    def _imap_writeback_restore(self):
        """Ramener les messages de leur dossier d'archive vers INBOX.

        Contrepartie de ``_imap_writeback_archive``. La recherche se fait par
        Message-ID et non par ``imap_uid`` : l'archivage y a laissé l'UID que
        le message avait en INBOX, alors que la copie lui en a donné un autre
        dans le dossier d'archive.

        Même discipline que l'archivage : un ``COPY`` refusé laisse le message
        où il est plutôt que de le supprimer d'un côté sans l'avoir posé de
        l'autre.
        """
        candidates = self.filtered(
            lambda r: r.message_id_header and r._bf_compte_du_proprietaire())
        if not candidates:
            return

        by_account = {}
        for rec in candidates:
            by_account.setdefault(rec.account_id, self.env["bf.email"])
            by_account[rec.account_id] |= rec

        for account, recs in by_account.items():
            if not (account.host and account.login and account.password):
                continue
            try:
                conn = account._ouvrir_imap()
            except bf_email_imap.ImapConnectionError as exc:
                _logger.warning(
                    "bf.email IMAP restore (%s): %s", account.display_name, exc,
                )
                continue
            try:
                for rec in recs:
                    source = rec.imap_folder or ""
                    if not source or source.upper() == "INBOX":
                        continue
                    # Jamais nos envois vers l'INBOX (voir
                    # `action_unhandle`), même appelé directement, quel que
                    # soit le dossier où ils sont rangés.
                    if rec._is_our_send():
                        continue
                    if not bf_email_imap.select_folder(conn, source, readonly=False):
                        # Le dossier a été renommé ou supprimé au webmail. Il
                        # n'y a rien à ramener, et la ligne ne doit pas rester
                        # à désigner un endroit qui n'existe plus : sans ce
                        # nettoyage elle quittait « Traités » sans jamais
                        # reparaître dans la boîte — ni là, ni ailleurs.
                        _logger.info(
                            "bf.email IMAP restore: dossier %r introuvable "
                            "pour #%s — lien IMAP marqué inconnu", source, rec.id)
                        rec._imap_forget_location()
                        continue
                    uid = self._imap_find_uid(conn, rec.message_id_header)
                    if not uid:
                        # Le dossier existe, le message n'y est plus (vidé,
                        # déplacé à la main, purgé). Même conclusion.
                        _logger.info(
                            "bf.email IMAP restore: #%s introuvable dans %r "
                            "— lien IMAP marqué inconnu", rec.id, source)
                        rec._imap_forget_location()
                        continue
                    try:
                        uid_tok = bf_email_imap.imap_uid_token(uid)
                        status, resp = conn.uid(
                            "COPY", uid_tok,
                            bf_email_imap.imap_quote_mailbox("INBOX"),
                        )
                        if status != "OK":
                            _logger.warning(
                                "bf.email IMAP restore: COPY vers INBOX refusé "
                                "pour #%s (UID %s): %s — message laissé dans %r",
                                rec.id, uid, resp, source)
                            continue
                        conn.uid("STORE", uid_tok, "+FLAGS", "(\\Deleted)")
                        conn.expunge()
                    except Exception:
                        _logger.warning(
                            "bf.email IMAP restore failed for UID %s", uid,
                            exc_info=True)
                        continue
                    # Le message porte un nouvel UID en INBOX ; le retrouver
                    # évite de laisser la ligne pointer sur un UID périmé.
                    new_uid = None
                    if bf_email_imap.select_folder(conn, "INBOX", readonly=True):
                        new_uid = self._imap_find_uid(conn, rec.message_id_header)
                    # UID introuvable = on efface plutôt que de garder celui
                    # du dossier d'archive : conservé, il désignerait un autre
                    # message (ou rien) dans l'INBOX, et le prochain
                    # archivage s'en servirait pour ne rien déplacer du tout.
                    rec.write({
                        "imap_folder": "INBOX",
                        "imap_in_inbox": True,
                        "imap_uid": str(new_uid) if new_uid else False,
                    })
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass

    def _imap_forget_location(self):
        """« On ne sait plus où est la copie serveur » — dit franchement.

        Vider ``imap_folder`` n'est pas un détail cosmétique : c'est la
        quatrième branche de ``_inbox_domain``. Une ligne non traitée dont
        l'emplacement serveur est inconnu revient dans la boîte de réception,
        au lieu de tomber entre « Traités » qu'elle vient de quitter et
        « Boîte de réception » où ``imap_in_inbox`` faux l'empêchait d'entrer.

        On ne ment pas dans l'autre sens non plus : ``imap_in_inbox`` reste
        faux, parce que le message n'est pas dans l'INBOX du serveur — il
        n'est nulle part que nous sachions.
        """
        self.write({"imap_uid": False, "imap_folder": False,
                    "imap_in_inbox": False})

    @api.model
    def _imap_find_uid(self, conn, message_id):
        """Premier UID du dossier courant portant ce Message-ID, ou None."""
        try:
            status, data = conn.uid(
                "SEARCH", None, "HEADER", "Message-ID",
                bf_email_imap.imap_reject_crlf(message_id, "Message-ID"),
            )
        except Exception:
            _logger.debug("bf.email: recherche Message-ID échouée (%s)",
                          message_id, exc_info=True)
            return None
        if status != "OK" or not data or not data[0]:
            return None
        raw = data[0]
        if isinstance(raw, bytes):
            raw = raw.decode("ascii", errors="ignore")
        found = [x for x in raw.split() if x.isdigit()]
        return found[0] if found else None

    def action_snooze(self):
        """Open snooze wizard for selected emails."""
        return {
            "type": "ir.actions.act_window",
            "name": "Snooze",
            "res_model": "bf.email.snooze",
            "view_mode": "form",
            # Explicit `views`: also reached via orm.call (imap_browser_snooze
            # in the OWL browser), which bypasses clean_action()/generate_views().
            "views": [[False, "form"]],
            "target": "new",
            "context": {"default_bf_email_ids": [(6, 0, self.ids)]},
        }

    def _imap_writeback_archive(self):
        """Move the IMAP copies out of INBOX into the account's archive folder.

        Thin wrapper kept for its callers (``action_archive``, the rule engine's
        auto-handle path): the destination is each account's own
        ``archive_folder`` template.
        """
        return self._imap_writeback_move(None)

    def _imap_writeback_move(self, folder_template, account=None,
                             create_missing=True):
        """Move the corresponding IMAP messages from INBOX to a folder.

        ``folder_template`` may contain ``{YYYY}`` and ``{MM}``, expanded per
        message from its own date. Passing ``None`` falls back to each
        account's ``archive_folder`` (itself a template), which is what
        archiving has always done.

        Per-account: rows are grouped by ``account_id`` and one connection is
        opened per account. Rows without an account_id (chatter/gateway origin)
        are skipped — there's no IMAP server to write to.

        ``account`` forces the mailbox to act in, whatever the rows carry.
        The recovery sweep needs it: one person can own two mailboxes, and an
        address delivered to both leaves a physical copy in each while a
        single ``bf.email`` row tracks one of them. Grouping by
        ``rec.account_id`` then connects to the wrong mailbox, finds nothing,
        and leaves the observed copy in the INBOX **for ever** — silently,
        once an hour. Measured on BF 2026-08-26: three mails handled since
        the day before, still in the other mailbox's INBOX, replayed hourly
        with no effect and no warning. Task.

        ``create_missing=False`` never CREATEs the destination: a refused COPY
        leaves the message in the INBOX. The spam gesture passes it:
        its destination is the server's own ``\\Junk`` folder, and creating a
        « Junk » on a server that files spam elsewhere (``[Gmail]/Spam``)
        would only add a folder nobody reads.

        ⚠️ When acting on a foreign mailbox the row is **not** rewritten:
        its ``imap_uid`` / ``imap_folder`` describe *its own* copy, in *its
        own* mailbox. Overwriting them with a UID from another mailbox would
        mint precisely the stale UID the guard below exists to catch.
        """
        # Garde à l'effet : jamais dans la boîte d'un autre que le
        # propriétaire de la ligne (`_bf_compte_du_proprietaire`).
        if account is not None:
            candidates = self.filtered(
                lambda r: r.message_id_header
                and r.user_id == account.sudo().user_id)
        else:
            candidates = self.filtered(
                lambda r: r.message_id_header and r._bf_compte_du_proprietaire())
        if not candidates:
            return

        by_account = {}
        if account is not None:
            by_account[account] = candidates
        else:
            for rec in candidates:
                by_account.setdefault(rec.account_id, self.env["bf.email"])
                by_account[rec.account_id] |= rec

        for account, recs in by_account.items():
            if not (account.host and account.login and account.password):
                continue
            try:
                conn = account._ouvrir_imap()
            except bf_email_imap.ImapConnectionError as exc:
                _logger.warning(
                    "bf.email IMAP writeback (%s): %s", account.display_name, exc,
                )
                continue
            try:
                if not bf_email_imap.select_folder(conn, "INBOX", readonly=False):
                    continue
                tpl = folder_template or account.archive_folder \
                    or "Archives/{YYYY}"
                # Destinations this connection already tried to create, so a
                # batch of fifty messages bound for one missing folder issues
                # one CREATE and not fifty.
                ensured = set()
                for rec in recs:
                    uid = None
                    # Copie d'une AUTRE boîte : l'UID de la ligne n'y désigne
                    # rien, on va droit à la recherche par en-tête.
                    foreign = bool(rec.account_id) and rec.account_id != account
                    if (not foreign and rec.imap_uid
                            and (rec.imap_folder or "").upper() == "INBOX"):
                        # ⚠️ Le chemin rapide vérifie l'UID stocké avant de
                        # s'en servir. Un UID n'a de sens que dans SA boîte :
                        # celui d'une ligne restaurée depuis l'archive, ou
                        # relevé par le cron d'un autre compte, ne désigne
                        # rien ici. `UID COPY` répond alors OK sans rien
                        # copier (RFC 3501), `STORE \Deleted` ne marque rien,
                        # et la ligne enregistre un archivage qui n'a pas eu
                        # lieu : le message reste en INBOX pendant qu'Odoo le
                        # dit traité. C'est la dérive rapportée en.
                        verdict = bf_email_imap.uid_carries_message_id(
                            conn, rec.imap_uid, rec.message_id_header,
                        )
                        if verdict:
                            uid = rec.imap_uid
                        elif verdict is False:
                            _logger.info(
                                "bf.email writeback (%s): UID %s périmé pour "
                                "#%s — il ne porte pas %s dans cette INBOX, "
                                "repli sur la recherche par en-tête",
                                account.display_name, rec.imap_uid, rec.id,
                                rec.message_id_header,
                            )
                    if not uid:
                        uid = self._imap_find_uid(conn, rec.message_id_header)
                    if not uid:
                        continue
                    when = rec.date or fields.Datetime.now()
                    target = tpl.replace(
                        "{YYYY}", when.strftime("%Y")
                    ).replace("{MM}", when.strftime("%m"))
                    if target.upper() == "INBOX":
                        # Nothing to do, and a COPY onto ourselves followed by
                        # an EXPUNGE would destroy the message.
                        continue
                    try:
                        uid_tok = bf_email_imap.imap_uid_token(uid)
                        status, resp = conn.uid(
                            "COPY", uid_tok,
                            bf_email_imap.imap_quote_mailbox(target),
                        )
                        # imaplib only raises on BAD, never on NO. Without this
                        # guard a refused COPY (folder absent, quota, lock) is
                        # still followed by STORE \Deleted + EXPUNGE and the
                        # message is destroyed with no copy anywhere.
                        if (status != "OK" and create_missing
                                and target not in ensured):
                            # By far the most common refusal is a destination
                            # that does not exist: a rule names a folder the
                            # owner never created. Create it and try once
                            # more, rather than leaving the message in the
                            # INBOX with a row that claims it was filed.
                            ensured.add(target)
                            bf_email_imap.ensure_folder(conn, target)
                            status, resp = conn.uid(
                                "COPY", uid_tok,
                                bf_email_imap.imap_quote_mailbox(target),
                            )
                            if status == "OK":
                                _logger.info(
                                    "bf.email IMAP writeback: dossier %r créé "
                                    "à la demande d'une règle", target,
                                )
                        if status != "OK":
                            _logger.warning(
                                "bf.email IMAP writeback: COPY vers %r refusé "
                                "pour #%s (UID %s): %s — message laissé en "
                                "INBOX", target, rec.id, uid, resp,
                            )
                            continue
                        conn.uid("STORE", uid_tok, "+FLAGS", "(\\Deleted)")
                        if foreign:
                            _logger.info(
                                "bf.email writeback: copie de #%s trouvée "
                                "dans l'INBOX de %s (la ligne suit %s) — "
                                "classée dans %r, ligne inchangée",
                                rec.id, account.display_name,
                                rec.account_id.display_name, target,
                            )
                        else:
                            rec.write({
                                "imap_uid": str(uid),
                                "imap_folder": target,
                                "imap_in_inbox": False,
                            })
                    except Exception:
                        _logger.warning(
                            "bf.email IMAP writeback failed for UID %s",
                            uid, exc_info=True,
                        )
                try:
                    conn.expunge()
                except Exception:
                    pass
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass

    def _imap_writeback_where_rules_asked(self, account=None):
        """Re-file each row where its own rules wanted it, archive by default.

        ``_imap_writeback_archive`` sends everything to the account's archive
        folder. That is the right default and the wrong answer for a row a
        rule meant for « Comptabilité »: the recovery sweep would quietly
        contradict the rule that filed it in the first place, and the message
        would end up somewhere nobody asked for with no trace of why.

        The walk mirrors ``_plan_actions``: rules in (sequence, id) order, the
        first one naming a folder wins, ``stop_processing`` cuts it short.
        ``None`` as a destination means « nowhere in particular » — that group
        goes to the account archive, exactly as before.
        """
        if not self:
            return
        # Un courriel signalé dont le déplacement a échoué va dans
        # Indésirables, pas dans les archives ; sans dossier connu, il reste.
        reported = self.filtered("report_kind")
        if reported:
            groups = {}
            for rec in reported:
                acc = account or rec.account_id
                if acc:
                    groups.setdefault(acc, self.browse())
                    groups[acc] |= rec
            for acc, rows in groups.items():
                junk = acc._junk_folder_name()
                if junk:
                    rows._imap_writeback_move(
                        junk, account=account, create_missing=False)
            self = self - reported
            if not self:
                return
        Rule = self.env["bf.email.rule"].sudo()
        rules_by_owner = {}
        ctx_by_owner = {}
        by_target = {}
        for rec in self:
            uid = rec.user_id.id
            if uid not in rules_by_owner:
                rules_by_owner[uid] = Rule.search([
                    "|", ("user_id", "=", uid), ("user_id", "=", False),
                ])
                ctx_by_owner[uid] = self._rule_owner_context(
                    rec.user_id or self.env.user)
            target = None
            for rule in rules_by_owner[uid]:
                if not rule._match(rec, ctx_by_owner[uid]):
                    continue
                if rule.set_folder:
                    target = rule._resolve_folder(rec)
                    break
                if rule.stop_processing:
                    break
            by_target.setdefault(target, self.browse())
            by_target[target] |= rec
        for target, rows in by_target.items():
            rows._imap_writeback_move(target, account=account)

    def action_apply_rules_now(self):
        """Re-run the rules over the selected rows, on demand.

        Bound as a list mass action. Rows belonging to somebody else are left
        alone and counted out loud rather than skipped in silence: an
        administrator reading another mailbox has write access to none of it,
        and a mass action that half-worked without saying so is worse than one
        that refuses.

        Never forwards and never answers an absence — same reason as a replay.
        """
        mine = self.filtered(lambda r: r.user_id == self.env.user)
        foreign = self - mine
        if mine:
            mine._apply_rules(allow_outbound=False)
        message = _("%s email(s) re-evaluated.", len(mine))
        if foreign:
            message += " " + _(
                "%s belong to someone else and were not touched.", len(foreign))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Rules applied"),
                "message": message,
                "type": "success" if mine else "warning",
                "sticky": False,
            },
        }

    def action_open_source_record(self):
        self.ensure_one()
        if self.res_model and self.res_id:
            self.env[self.res_model].check_access_rights("read")
            self.env[self.res_model].browse(self.res_id).check_access_rule("read")
            return {
                "type": "ir.actions.act_window",
                "res_model": self.res_model,
                "res_id": self.res_id,
                "views": [[False, "form"]],
                "target": "current",
            }

    def action_reply(self):
        """Reply dispatcher \u2014 works for all 4 branches.

        | direction | res_model | composer target               |
        |-----------|-----------|-------------------------------|
        | in        | yes       | source record (chatter)       |
        | in        | no        | own res.partner (orphan IMAP) |
        | out       | yes       | source record (chatter)       |
        | out       | no        | own res.partner (orphan IMAP) |
        """
        self.ensure_one()
        return self._open_composer(mode="reply")

    def action_reply_all(self):
        """Reply-All: To = original sender, Cc = other thread participants.

        Excludes the current user's own addresses and the tenant's internal
        catchall/bounce aliases. Internal partners are kept (an internal
        colleague included on the thread should remain in Cc).
        """
        self.ensure_one()
        return self._open_composer(mode="reply_all")

    def action_forward(self):
        """Forward dispatcher \u2014 same 4 branches as reply, no default
        partners, body wraps the original behind a 'Forwarded message'
        header. Attachments re-attached for orphan IMAP rows."""
        self.ensure_one()
        return self._open_composer(mode="forward")

    @api.model
    def _bf_contexte_citation(self, quote_body):
        """Le contexte qui ouvre le composeur avec la citation dans le corps.

        Le cœur la pose en ``default_body``. Le pont ``bf_email_management_cc_bcc``
        la confie à ``mail_quoted_reply`` (``is_quoted_reply`` et ``quote_body``),
        dont le calcul du corps la place sous la ligne de réponse.
        🔴 Un transfert passe aussi par ici : sans citation, le message
        transféré disparaîtrait et le composeur s'ouvrirait vide.
        """
        return {"default_body": quote_body}

    def _open_composer(self, mode="reply"):
        """Build the composer action for reply / reply_all / forward.

        ``mode`` \u2208 {"reply", "reply_all", "forward"}.
        """
        self.ensure_one()
        is_forward = mode == "forward"
        is_reply_all = mode == "reply_all"

        # Mark as replied for genuine inbound replies only.
        if (not is_forward and self.direction == "in"
                and self.status in ("new", "read")):
            self.write({"status": "replied"})

        if is_forward:
            to_partner_ids = []
            cc_partner_ids = []
        elif is_reply_all:
            to_partner_ids, cc_partner_ids = self._build_reply_all_recipients()
        else:
            to_partner_ids = self._build_reply_recipients()
            cc_partner_ids = []

        prefix = "Fwd:" if is_forward else "Re:"
        # Collapse any stacked Re:/Fwd:/TR: the original subject already
        # carried into a single canonical prefix, instead of only guarding
        # against an exact "Re:" head (which let "Re: Re:" and French
        # "Re : " through).
        subject = dedup_subject_prefix(self.subject, force=prefix)

        # Résolue une seule fois : elle mène la signature du corps ET le « De »
        # que le composeur portera. Les laisser diverger, c'est réintroduire
        # le défaut qu'on corrige — écrire d'une adresse et signer d'une autre.
        identity = self._compose_identity()

        if is_forward:
            quote_body = self._build_forward_body(identity=identity)
        else:
            quote_body = self._build_reply_quote_body(identity=identity)

        target_model, target_res_id = self._composer_target()

        # Le Cc et le Cci sont des champs du pont bf_email_management_cc_bcc.
        # Sans lui, le « Répondre à tous » verse sa copie conforme
        # dans le « À » : le composeur la montre à l'écran avant l'envoi, donc
        # personne ne disparaît sans qu'on le voie.
        Composer = self.env["mail.compose.message"]
        if cc_partner_ids and "cc" not in Composer._bf_champs_destinataires():
            to_partner_ids = list(to_partner_ids) + [
                pid for pid in cc_partner_ids if pid not in to_partner_ids]
            cc_partner_ids = []
        ctx = {
            "default_model": target_model,
            "default_res_ids": [target_res_id],
            "default_composition_mode": "comment",
            "default_partner_ids": [(6, 0, to_partner_ids)],
            "default_subject": subject,
            "default_notify": True,
            "force_email": True,
            "mail_create_nosubscribe": True,
            **Composer._bf_contexte_copies(cc_ids=cc_partner_ids),
            **self._bf_contexte_citation(quote_body),
        }

        if identity:
            ctx["default_bf_identity_id"] = identity.id

        # La réponse part dans le fil de ce courriel. Pas un transfert,
        # qui ouvre une conversation neuve chez son destinataire.
        if not is_forward:
            ctx["default_bf_reponse_a_id"] = self.id

        # Forwards on orphans: ship the original attachments.
        if is_forward and not self.mail_message_id and self.raw_rfc822:
            attachment_ids = self._extract_orphan_attachments()
            if attachment_ids:
                ctx["default_attachment_ids"] = [(6, 0, attachment_ids)]

        action = self.env["ir.actions.actions"]._for_xml_id(
            "mail.action_email_compose_message_wizard"
        )
        action["context"] = ctx
        return action

    # ------------------------------------------------------------------
    # Les adresses qu'une réponse ne doit jamais viser
    # ------------------------------------------------------------------
    @api.model
    def _bf_routing_addresses(self):
        """Adresses qui REVIENNENT dans cet Odoo, en minuscules.

        🔴 Odoo 18 a déménagé le catchall, le bounce et le « De » par défaut
        d'``ir.config_parameter`` vers ``mail.alias.domain``. Les trois clés
        que ce module lisait (``mail.catchall.alias``, ``mail.bounce.alias``,
        ``mail.default.from``) n'existent plus ; et quand elles existaient,
        elles portaient une PARTIE LOCALE (« bonjour »), jamais une adresse
        complète, donc la comparaison à un ``user@hôte`` analysé ne pouvait
        pas correspondre. L'exclusion était doublement inerte.

        Ce que ça coûte : sur Blue Fox le catchall est ``bonjour@``, et c'est
        littéralement le ``To:`` de tout courriel entrant. Un « Répondre à
        tous » qui ne l'écarte pas met la passerelle en copie : le message
        part, revient par la passerelle, et se reposte tout seul dans le
        chatter d'où il vient.

        On ajoute les alias de modèle (``mail.alias``) pour la même raison :
        écrire à ``depenses@`` ou ``soutien@`` crée une fiche, ça ne prévient
        personne.
        """
        addrs = set()
        for domain in self.env["mail.alias.domain"].sudo().search([]):
            host = (domain.name or "").strip().lower()
            if not host:
                continue
            for local in (domain.catchall_alias, domain.bounce_alias,
                          domain.default_from):
                local = (local or "").strip().lower()
                if not local:
                    continue
                addrs.add(local if "@" in local else f"{local}@{host}")
        for alias in self.env["mail.alias"].sudo().search(
                [("alias_name", "!=", False)]):
            local = (alias.alias_name or "").strip().lower()
            host = (alias.alias_domain_id.name or "").strip().lower()
            if local and host:
                addrs.add(f"{local}@{host}")
        # Les clés d'avant la 18 restent lues pour les bases qui les portent
        # encore ; une partie locale seule y est recollée au domaine catchall.
        Param = self.env["ir.config_parameter"].sudo()
        legacy_host = (Param.get_param("mail.catchall.domain") or "").strip().lower()
        for key in ("mail.bounce.alias", "mail.catchall.alias",
                    "mail.default.from"):
            val = (Param.get_param(key) or "").strip().lower()
            if not val:
                continue
            if "@" in val:
                addrs.add(val)
            elif legacy_host:
                addrs.add(f"{val}@{legacy_host}")
        return addrs

    def _bf_reply_exclusion_set(self, user=None, owner=None, sender=None):
        """Ensemble des adresses à retirer d'une réponse.

        ``user``   : qui répond (par défaut ``env.user``) ;
        ``owner``  : le propriétaire de la boîte, quand il diffère ;
        ``sender`` : le ``From:`` d'origine, déjà placé dans « À ».
        """
        user = user or self.env.user
        exclude = set(self._bf_routing_addresses())
        for addr in (user.partner_id.email, user.email, user.company_id.email):
            if addr:
                exclude.add(addr.strip().lower())
        exclude |= self._get_self_addresses(user=owner or user)
        if sender:
            _display_name, bare = parseaddr(sender)
            if bare:
                exclude.add(bare.strip().lower())
        return exclude

    @staticmethod
    def _bf_split_one(addr):
        """``(nom, adresse)``, à partir d'une paire déjà découpée ou d'une chaîne."""
        if isinstance(addr, (tuple, list)):
            display_name, bare = (addr + ("", ""))[:2]
        else:
            display_name, bare = parseaddr(addr or "")
            bare = bare or addr or ""
        return (display_name or "").strip(), (bare or "").strip()

    def _bf_partner_for_address(self, addr):
        """Le ``res.partner`` qui porte ``addr``, créé s'il n'existe pas.

        Extrait de ``_build_reply_recipients`` et ``_build_reply_all_recipients``,
        qui en portaient deux copies identiques.
        """
        Partner = self.env["res.partner"].sudo()
        display_name, bare = self._bf_split_one(addr)
        if not bare:
            return Partner
        partner = Partner.search([("email", "=ilike", bare)], limit=1)
        if not partner:
            partner = Partner.search(
                [("email_normalized", "=", bare.lower())], limit=1,
            )
        if not partner:
            try:
                partner = Partner.create({
                    "name": display_name or bare,
                    "email": bare,
                })
            except Exception:
                return Partner
        return partner

    def _bf_partner_ids_from_addresses(self, addresses, exclude, skip_ids=()):
        """Résout une liste d'adresses en ids de partenaires, sans doublon."""
        ids = []
        skip = set(skip_ids or ())
        for addr in addresses:
            _display_name, bare = self._bf_split_one(addr)
            if not bare or bare.lower() in exclude:
                continue
            partner = self._bf_partner_for_address(addr)
            if not partner:
                continue
            if partner.id not in ids and partner.id not in skip:
                ids.append(partner.id)
        return ids

    def _build_reply_all_recipients(self):
        """Return (to_ids, cc_ids) for Reply-All.

        TO = original sender (or original recipients if outbound).
        CC = every other address in the thread's To+Cc, minus:
             * the current user's own emails,
             * every address that routes back into this Odoo
               (catchall, bounce, « De » par défaut, alias de modèle),
             * the original sender, already in TO.
        """
        self.ensure_one()
        to_partners = self._build_reply_recipients()
        cc_candidates = (
            split_address_list(self.email_to)
            + split_address_list(self.email_cc)
        )
        exclude = self._bf_reply_exclusion_set(
            owner=self.user_id or None, sender=self.email_from,
        )
        cc_ids = self._bf_partner_ids_from_addresses(
            cc_candidates, exclude, skip_ids=to_partners,
        )
        return to_partners, cc_ids

    def _composer_target(self):
        """Resolve (model, res_id) for the composer.

        Le lien explicite de la rangée d'abord ; à défaut, le dossier où le
        FIL vit déjà, retrouvé par les en-têtes RFC 2822.

        Sans cette résolution, une réponse écrite pendant la fenêtre où la
        rangée n'est pas encore classée — le cron IMAP la crée avant que la
        passerelle l'ait routée, deux minutes suffisent — part avec un
        Message-ID ``openerp-<id>-bf.email``. Le correspondant répond à CET
        en-tête, la passerelle le lit, et toute la suite de la conversation
        atterrit sur le chatter de la boîte au lieu du dossier. Rattacher la
        rangée après coup ne rattrape rien : l'en-tête est déjà parti.

        Dernier recours seulement : la rangée elle-même (elle hérite de
        mail.thread). Le repli historique — la fiche contact de l'usager —
        est parti exprès : il empilait silencieusement chaque conversation
        orpheline sur sa propre carte de visite.
        """
        self.ensure_one()
        return self._filing_target() or ("bf.email", self.id)

    # ------------------------------------------------------------------
    # Où ce courriel doit être classé
    # ------------------------------------------------------------------
    def _is_filing_model(self, model):
        """Un modèle qui peut légitimement accueillir le fil."""
        if not model or model in _NON_FILING_MODELS or model not in self.env:
            return False
        return hasattr(self.env[model], "message_post")

    def _filing_target(self):
        """(modèle, id) du dossier où ce courriel appartient, ou False.

        Trois sources, par fiabilité décroissante : le lien explicite de la
        rangée, le dossier de la rangée sur laquelle elle est ancrée (une
        réponse ancrée sur une réponse — on remonte), puis les en-têtes.

        Le lien explicite est une décision, pas une déduction : on le rend
        tel quel. Tout ce qu'on DÉDUIT est vérifié — fiche vivante et
        accessible en écriture — sans quoi on classerait au jugé.
        """
        self.ensure_one()
        if self.res_id and self._is_filing_model(self.res_model):
            # Contrôlé lui aussi. Un lien posé en superutilisateur
            # (rattachement automatique) ou d'avant la garde d'écriture ne doit
            # pas classer chez autrui.
            target = self._check_filing_target(self.res_model, self.res_id)
            if target:
                return target
        for row in self._anchor_chain():
            if row.res_id and self._is_filing_model(row.res_model):
                target = self._check_filing_target(row.res_model, row.res_id)
                if target:
                    return target
        return self._thread_target_from_headers()

    def _anchor_chain(self):
        """Les rangées sur lesquelles celle-ci est ancrée, de proche en proche."""
        self.ensure_one()
        chain = []
        seen = {self.id}
        row = self
        Rows = self.sudo()
        for _hop in range(_MAX_ANCHOR_HOPS):
            if row.res_model != "bf.email" or not row.res_id or row.res_id in seen:
                break
            row = Rows.browse(row.res_id).exists()
            if not row:
                break
            seen.add(row.id)
            chain.append(row)
        return chain

    def _thread_target_from_headers(self):
        """Le dossier du fil, déduit des Message-ID que porte la rangée.

        Du plus proche ancêtre au plus lointain : ``In-Reply-To``, puis la
        chaîne ``References`` à rebours, puis la racine du fil. Le premier
        ``mail.message`` retrouvé qui vit dans un vrai dossier gagne.

        À défaut, une rangée sœur du même fil déjà classée : c'est le cas du
        correspondant qui repart d'un vieux message sans en-tête exploitable.
        """
        self.ensure_one()
        Message = self.env["mail.message"].sudo()
        for message_id in self._thread_ancestor_ids():
            msg = Message.search([("message_id", "=", message_id)], limit=1)
            if not msg:
                continue
            target = self._check_filing_target(msg.model, msg.res_id)
            if target:
                return target
        if self.thread_root_id:
            sibling = self.sudo().with_context(active_test=False).search([
                ("id", "!=", self.id),
                ("thread_root_id", "=", self.thread_root_id),
                ("res_model", "!=", False),
                ("res_model", "not in", list(_NON_FILING_MODELS)),
            ], order="date desc, id desc", limit=1)
            if sibling:
                target = self._check_filing_target(
                    sibling.res_model, sibling.res_id,
                )
                if target:
                    return target
        return False

    def _thread_ancestor_ids(self):
        """Message-ID des ancêtres du fil, du plus proche au plus lointain."""
        self.ensure_one()
        ordered = []
        if self.in_reply_to:
            ordered.append(self.in_reply_to.strip())
        # ``References`` va du plus ancien au plus récent : on le lit à
        # rebours pour rester sur « le plus proche d'abord ».
        for value in _REFERENCES_RE.findall(self.raw_headers or ""):
            ordered.extend(reversed(_MESSAGE_ID_RE.findall(value)))
        if self.thread_root_id:
            ordered.append(self.thread_root_id.strip())
        seen = set()
        return [m for m in ordered if m and not (m in seen or seen.add(m))]

    def _bf_chaine_de_reponse(self):
        """Le fil d'une réponse à CE courriel, ``""`` s'il n'a pas de Message-ID.

        Ses ancêtres du plus ancien au plus proche, puis son propre Message-ID,
        qui sera l'``In-Reply-To`` de la réponse. C'est le ``References`` qu'un
        client de courriel pose en répondant (RFC 5322, §3.6.4).

        🔴 Les ancêtres se lisent dans les EN-TÊTES REÇUS, pas dans les champs
        ``in_reply_to`` et ``thread_root_id`` : pour une rangée née d'un
        ``mail.message`` (passerelle, chatter), ces champs suivent le fil APLATI
        du chatter (``_message_compute_parent_id``) et valent le premier message
        de la fiche, parfois une note interne. Les champs ne servent que pour une
        rangée IMAP sans en-têtes gardés : là, ils viennent du courriel lui-même.
        """
        self.ensure_one()
        propre = fil_de_reponse.ids_surs(self.message_id_header)
        if not propre:
            return ""
        entetes = self.raw_headers or ""
        ancetres = []
        for valeur in _REFERENCES_RE.findall(entetes):
            ancetres += fil_de_reponse.ids_surs(valeur)
        for valeur in _IN_REPLY_TO_RE.findall(entetes):
            ancetres += fil_de_reponse.ids_surs(valeur)
        if not ancetres and self.source == "imap":
            ancetres = fil_de_reponse.ids_surs(
                f"{self.thread_root_id or ''} {self.in_reply_to or ''}")
        chaine = [m for m in fil_de_reponse.ids_surs(" ".join(ancetres))
                  if m != propre[0]] + propre[:1]
        return " ".join(fil_de_reponse.borner(chaine))

    def _bf_chaine_lisible_par(self, user):
        """``_bf_chaine_de_reponse`` si ``user`` peut lire ce courriel, ``""`` sinon.

        ⚠️ ``with_user`` et non ``sudo`` : ``check_access`` en sudo laisse tout
        passer. Un courriel supprimé depuis ne donne rien non plus.
        """
        self.ensure_one()
        # 🔴 Sous l'uid 1, Odoo force le superusager (`Environment.__new__`) :
        # ``check_access`` laisserait tout passer. Un auteur automate ne lie rien.
        if not user or user._is_superuser():
            return ""
        courriel = self.with_user(user).exists()
        if not courriel:
            return ""
        try:
            courriel.check_access("read")
        except AccessError:
            return ""
        return courriel.sudo()._bf_chaine_de_reponse()

    def _check_filing_target(self, model, res_id):
        """Valider une piste : modèle classable, fiche vivante, accessible
        en écriture au PROPRIÉTAIRE de la rangée.

        ⚠️ Sous le propriétaire, jamais sous l'appelant : la passerelle lit la
        rangée en sudo, et ``check_access`` en sudo laisse toujours passer.
        Une réponse qui citait le Message-ID d'une note privée d'autrui était
        classée dans cette note.
        """
        if not res_id or not self._is_filing_model(model):
            return False
        owner = self.sudo().user_id
        # `with_user` sur l'uid 1 rend un environnement superutilisateur.
        if not owner or owner._is_superuser():
            return False
        record = self.env[model].with_user(owner).browse(res_id).exists()
        if not record:
            return False
        try:
            record.check_access(self._bf_post_operation(record))
        except Exception:
            return False
        return model, res_id

    def _build_reply_recipients(self):
        """Return [partner_id, ...] for a Reply.

        Inbound: the original sender. Outbound: the original To: recipients.
        Creates a res.partner for unknown emails so the composer can render
        the recipient chip.
        """
        self.ensure_one()
        addrs = []
        if self.direction == "in" and self.email_from:
            addrs = split_address_list(self.email_from)
        elif self.direction == "out" and self.email_to:
            addrs = split_address_list(self.email_to)
        elif self.partner_id:
            return [self.partner_id.id]

        ids = []
        for addr in addrs:
            partner = self._bf_partner_for_address(addr)
            if partner and partner.id not in ids:
                ids.append(partner.id)
        return ids

    def _compose_landing_line(self):
        """La ligne vide où le curseur atterrit, au-dessus de la citation.

        ⚠️ Elle ne porte **pas** la signature, et c'est délibéré : la
        signature n'entre jamais dans le corps, elle est posée une seule fois
        à l'envoi par le gabarit de notification (voir ``mail_thread.py``).
        Un corps qui la porte la fait sortir en double, une fois écrite ici et
        une fois ajoutée là — mesuré sur un fil de discussion réel
        le 2026-08-31 : neuf blocs dans le corps, dix dans le courriel rendu.

        La ligne, elle, reste nécessaire. Sans elle le composeur s'ouvre avec
        le curseur piégé à l'intérieur de la citation, et on écrit sa réponse
        dans le texte de quelqu'un d'autre.
        """
        self.ensure_one()
        return '<p style="margin:0 0 12px 0;"><br/></p>'

    # ------------------------------------------------------------------
    # Où vit la signature
    # ------------------------------------------------------------------
    SIGNATURE_PARAM = "bf_email.signature_placement"
    # 🔴 Une CLASSE, pas un attribut `data-*`. `mail.message.body` est un champ
    # Html assaini à l'écriture : il **retire** les `data-*` qu'Odoo ne connaît
    # pas — et avec eux le div devenu vide. Mesuré le 2026-08-31 :
    # `data-bf-signature` et `data-o-bf-signature` disparaissent, `class` et
    # `id` survivent. Un marqueur qui ne survit pas au stockage, c'est une
    # garde qui ne se déclenche jamais et un destinataire qui reçoit deux
    # signatures. ⚠️ `tools.html_sanitize` appelé à la main les conserve : ce
    # contrôle-là ne prouve rien, il faut passer par un vrai `mail.message`.
    SIGNATURE_MARKER = "o_bf_signature"

    def _signature_placement(self):
        """« brouillon » (défaut) ou « envoi ».

        **brouillon** — la signature est écrite dans le corps dès l'ouverture
        du composeur : on la voit en écrivant, et la copie gardée au chatter
        la montre comme le destinataire la recevra. C'est le comportement
        d'avant la 18.0.11.9.0, rétabli par défaut le 2026-08-31 : un fil de
        chatter qui affiche un courriel non signé ne dit pas la vérité sur ce
        qui est parti.

        **envoi** — le corps reste nu et la signature est posée au rendu,
        juste avant la citation. Un seul endroit qui la pose, donc aucun
        doublon possible même si un chemin d'envoi l'oublie ; en échange, à
        l'écran le message paraît non signé.

        Les deux modes garantissent UNE signature chez le destinataire : en
        mode brouillon, ``mail_thread`` voit le marqueur dans le corps et
        empêche le gabarit d'en ajouter une seconde.
        """
        raw = self.env["ir.config_parameter"].sudo().get_param(
            self.SIGNATURE_PARAM, "brouillon")
        return "envoi" if str(raw).strip().lower() == "envoi" else "brouillon"

    def _compose_signature_block(self):
        """La signature du composeur, marquée pour être reconnue à l'envoi.

        ⚠️ Le marqueur n'est pas décoratif : c'est lui qui dit à
        ``mail_thread._notify_by_email_prepare_rendering_context`` que le corps
        porte déjà une signature et que le gabarit ne doit pas en ajouter une.
        Sans lui, le destinataire en recevrait deux — le défaut mesuré le
        2026-08-31 sur un fil de discussion réel, neuf blocs dans
        le corps et dix dans le courriel rendu.

        Si la personne efface le bloc, le marqueur part avec : le gabarit
        reprend alors la main et signe à l'envoi. C'est voulu.
        """
        self.ensure_one()
        return self._compose_signature_block_for_user(
            identity=self._compose_identity())

    @api.model
    def _signature_for_identity(self, identity=None):
        """La signature qui va avec l'adresse d'expédition, en trois temps.

        ⚠️ Ce chemin-ci signait ``self.env.user.signature`` en dur, c'est-à-dire
        la signature de la société PRINCIPALE de la personne, quelle que soit
        l'adresse choisie. Répondre depuis une identité d'une autre société
        posait donc la mauvaise signature dans le brouillon — et en mode
        « brouillon » c'est le corps qui gagne : ``mail_thread`` voit le
        marqueur et n'en ajoute pas une seconde. La bonne signature de l'envoi
        n'avait alors jamais sa chance.

        L'ordre, le même que celui de l'envoi et de l'aperçu du composeur, pour
        que les trois disent la même chose :

        1. la signature propre de l'identité ;
        2. à défaut, le rendu de la société du COMPTE de l'identité
           (``bf_signature_rendered`` de ``bf_multi_company_email``, qui est
           ``company_dependent``, d'où le ``with_company``) ;
        3. à défaut, ``res.users.signature``, celle de la société principale.
        """
        user = self.env.user
        if identity and (identity.signature_html or "").strip():
            return identity.signature_html
        company = identity.account_id.company_id if identity else None
        if company and "bf_signature_rendered" in user._fields:
            rendered = user.with_company(company).bf_signature_rendered or ""
            if rendered.strip():
                return rendered
        return user.signature or ""

    @api.model
    def _compose_signature_block_for_user(self, identity=None):
        """Le même bloc, sans rangée sous la main (app mobile, réglages).

        Sans identité explicite, celle par défaut de la personne : le
        téléphone n'a pas de sélecteur d'adresse, il doit quand même signer
        comme signerait le bureau.
        """
        if identity is None:
            identity = self.env["bf.email.identity"]._default_for(self.env.user)
        signature = self._signature_for_identity(identity)
        if not (signature or "").strip():
            return ""
        return f'<div class="{self.SIGNATURE_MARKER}">{signature}</div>'

    def _compose_lead_in(self, identity=None):
        """Ce qui ouvre un brouillon, au-dessus de la citation.

        La ligne vide reste indispensable dans les deux modes : sans elle le
        composeur s'ouvre avec le curseur piégé À L'INTÉRIEUR de la citation,
        et on écrit sa réponse dans le texte de quelqu'un d'autre.

        ``identity`` : l'adresse sous laquelle on écrit, quand l'appelant la
        connaît (le téléphone,). À défaut, celle de la boîte qui a reçu.
        """
        self.ensure_one()
        ligne = self._compose_landing_line()
        if self._signature_placement() != "brouillon":
            return ligne
        if identity:
            return f'{ligne}{self._compose_signature_block_for_user(identity=identity)}'
        return f'{ligne}{self._compose_signature_block()}'

    def _compose_identity(self):
        """L'identit\u00e9 sous laquelle r\u00e9pondre \u00e0 cette rang\u00e9e.

        R\u00e9pondre depuis la bo\u00eete qui a re\u00e7u est le seul d\u00e9faut qui ne surprend
        personne, et c'est d\u00e9j\u00e0 ce que fait le r\u00e9pondeur d'absence. \u00c0 d\u00e9faut
        de compte rattach\u00e9, l'identit\u00e9 par d\u00e9faut de la personne.
        """
        self.ensure_one()
        Identity = self.env["bf.email.identity"]
        by_account = Identity._for_account(self.account_id)
        # Le compte d'une rangée peut appartenir à quelqu'un d'autre (un
        # administrateur courriel lit toutes les boîtes). Proposer SON identité
        # ne servirait à rien : la garde d'envoi la refuserait de toute façon.
        if by_account and by_account.user_id == self.env.user:
            return by_account
        return Identity._default_for(self.env.user)

    def _bf_citation_du_chatter(self):
        """La citation que le chatter fait de ``mail_message_id``, ou ``None``.

        Le cœur n'en a pas : il cite lui-même, plus bas. Le pont
        ``bf_email_management_cc_bcc`` rend celle de ``mail_quoted_reply``, que
        ``mail.message._prep_quoted_reply_body`` y rectifie pour la signature.
        ⚠️ Appeler la méthode du module OCA sans le pont poserait la
        signature de l'usager en clair, sans marqueur, et le rendu en ajouterait
        une seconde.
        """
        self.ensure_one()
        return None

    def _build_reply_quote_body(self, identity=None):
        """Build the quoted-reply HTML for the composer.

        ``identity`` mène le bloc signature qui ouvre la citation en mode
        « brouillon » (voir ``_compose_lead_in``) ; à défaut, celle de la boîte
        qui a reçu. ⚠️ Ce commentaire disait « n'est plus lue » : c'était vrai
        tant que personne n'écrivait sous une autre adresse que celle-là, et le
        téléphone l'a fait.
        """
        self.ensure_one()
        if self.mail_message_id:
            citation = self._bf_citation_du_chatter()
            if citation is not None:
                return citation
        # Orphan IMAP rows hold raw email HTML (only NUL-scrubbed, never
        # sanitized): full documents, <style> blocks, Outlook/mso cruft and
        # unclosed tags. Dropped straight into the OWL editor this corrupts
        # the DOM, swallowing the editable line above and trapping the cursor
        # in the quote. Sanitize like the chatter path does.
        body = tools.html_sanitize(self.body_html or "")
        date = fields.Datetime.to_string(self.date) if self.date else ""
        sender = self.email_from or ""
        return (
            '<div>'
            f'{self._compose_lead_in(identity=identity)}'
            '<br/><br/>'
            '<blockquote style="border-left:3px solid #ccc;padding-left:8px;'
            'margin:8px 0;color:#666;">'
            f'<p><em>{_("On %(date)s, %(sender)s wrote:", date=date, sender=sender)}</em></p>'
            f'{body}'
            '</blockquote>'
            '</div>'
        )

    def _build_forward_body(self, identity=None):
        """Build the standard 'Forwarded message' wrapper for the composer.

        ``identity`` : voir ``_build_reply_quote_body``.
        """
        self.ensure_one()
        date = fields.Datetime.to_string(self.date) if self.date else ""
        # Sanitize raw IMAP HTML before it reaches the OWL editor (see
        # _build_reply_quote_body for why).
        body = tools.html_sanitize(self.body_html or "")
        cc_line = (
            '<br/>' + _("<strong>CC:</strong> %s", self.email_cc)
            if self.email_cc else ''
        )
        return (
            '<div>'
            f'{self._compose_lead_in(identity=identity)}'
            '<br/><br/>'
            '<p>---------- Forwarded message ---------- </p>'
            '<p>'
            + _("<strong>From:</strong> %s", self.email_from or "") + '<br/>'
            + _("<strong>Date:</strong> %s", date) + '<br/>'
            + _("<strong>Subject:</strong> %s", self.subject or "") + '<br/>'
            + _("<strong>To:</strong> %s", self.email_to or "")
            + cc_line
            + '</p>'
            f'<div>{body}</div>'
            '</div>'
        )

    def _extract_orphan_attachments(self):
        """Materialize attachments from raw_rfc822 as ir.attachment ids.

        Used by Forward on orphan IMAP rows \u2014 the composer expects
        ir.attachment IDs, so we create them on the fly bound to the
        bf.email row.
        """
        self.ensure_one()
        if not self.raw_rfc822:
            return []
        try:
            raw = base64.b64decode(self.raw_rfc822)
        except Exception:
            return []
        try:
            parsed = email_mod.message_from_bytes(raw, policy=email.policy.default)
        except Exception:
            return []
        items = bf_email_imap.extract_attachments(parsed)
        if not items:
            return []
        Attachment = self.env["ir.attachment"].sudo()
        # Un deuxième transfert, ou un deuxième clic sur le bouton, ne doit
        # pas empiler des copies : on réutilise ce qui porte déjà la marque.
        # ⚠️ Une file par nom, pas un identifiant : Outlook envoie couramment
        # deux « image001.png » dans le même message. Un dict écrase — le
        # deuxième transfert rendait alors deux fois le même fichier et perdait
        # l'autre.
        existing = {}
        for att in Attachment.search([
            ("res_model", "=", self._name),
            ("res_id", "=", self.id),
            ("description", "=", ATTACHMENT_PART_MARKER),
        ]):
            existing.setdefault(att.name, []).append(att.id)
        ids = []
        for filename, payload in items:
            deja = existing.get(filename)
            if deja:
                ids.append(deja.pop(0))
                continue
            try:
                att = Attachment.create({
                    "name": filename,
                    "datas": base64.b64encode(payload).decode("ascii"),
                    "res_model": self._name,
                    "res_id": self.id,
                    "description": ATTACHMENT_PART_MARKER,
                })
                ids.append(att.id)
            except Exception:
                continue
        return ids

    # ------------------------------------------------------------------
    # .eml download
    # ------------------------------------------------------------------
    def action_download_eml(self):
        """Materialize the message as an .eml file and stream it.

        Strategy:
        - If raw_rfc822 is populated (IMAP-direct rows), decode and use it
          verbatim — preserves Received/DKIM-Signature headers.
        - Otherwise (chatter/gateway rows), reconstruct an RFC 2822 message
          from the linked mail.message + mail.message.attachment_ids.
        """
        self.ensure_one()
        eml_bytes = self._build_eml_bytes()
        attachment = self.env["ir.attachment"].sudo().create({
            "name": self._eml_filename(),
            "datas": base64.b64encode(eml_bytes).decode("ascii"),
            "mimetype": "message/rfc822",
            "res_model": self._name,
            "res_id": self.id,
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{attachment.id}?download=true",
            "target": "self",
        }

    def _build_eml_bytes(self):
        """Return the .eml bytes for this row.

        Falls through to mail.message reconstruction if no raw_rfc822 and
        a linked mail.message exists. Last resort: build from bf.email
        fields directly (orphan rows without raw — should be rare).
        """
        self.ensure_one()
        if self.raw_rfc822:
            try:
                return base64.b64decode(self.raw_rfc822)
            except Exception:
                _logger.warning("bf.email %s: raw_rfc822 base64 decode failed", self.id)
        if self.mail_message_id:
            return self.env["bf.email"]._build_eml_from_mail_message(self.mail_message_id)
        return self._build_eml_from_self()

    @api.model
    def _build_eml_from_mail_message(self, message):
        """Reconstruct .eml bytes from a mail.message record.

        Preserves: From, To, Cc, Subject, Date, Message-ID, In-Reply-To,
        References. Body becomes multipart/alternative (text + HTML).
        Attachments from message.attachment_ids are included.
        """
        message.ensure_one()
        msg = email.message.EmailMessage(policy=email.policy.SMTP)

        author_email = (message.email_from or "").strip()
        if not author_email and message.author_id:
            author_email = message.author_id.email_formatted or message.author_id.email or ""
        if author_email:
            msg["From"] = author_email

        recipient_addrs = []
        for partner in message.partner_ids:
            if partner.email_formatted:
                recipient_addrs.append(partner.email_formatted)
            elif partner.email:
                recipient_addrs.append(partner.email)
        if recipient_addrs:
            msg["To"] = ", ".join(recipient_addrs)

        if message.subject:
            msg["Subject"] = message.subject

        if message.date:
            msg["Date"] = email.utils.format_datetime(
                message.date if message.date.tzinfo else message.date.replace(tzinfo=timezone.utc)
            )

        if message.message_id:
            msg["Message-ID"] = message.message_id

        # Le fil de la réponse quand l'envoi l'a retenu, comme dans le
        # courriel parti ; le parent du chatter sinon.
        chaine = fil_de_reponse.ids_surs(message.sudo().bf_references_reponse)
        if chaine:
            msg["In-Reply-To"] = chaine[-1]
            msg["References"] = " ".join(chaine)
        elif message.parent_id and message.parent_id.message_id:
            msg["In-Reply-To"] = message.parent_id.message_id
            msg["References"] = message.parent_id.message_id

        html_body = message.body or ""
        text_body = tools.html2plaintext(html_body) if html_body else ""
        msg.set_content(text_body or "")
        if html_body:
            msg.add_alternative(html_body, subtype="html")

        for att in message.attachment_ids:
            payload = att.raw if hasattr(att, "raw") and att.raw else (
                base64.b64decode(att.datas) if att.datas else b""
            )
            if not payload:
                continue
            mimetype = att.mimetype or mimetypes.guess_type(att.name or "")[0] or "application/octet-stream"
            maintype, _sep, subtype = mimetype.partition("/")
            if not subtype:
                maintype, subtype = "application", "octet-stream"
            msg.add_attachment(payload, maintype=maintype, subtype=subtype,
                               filename=att.name or "attachment")

        return msg.as_bytes()

    def _build_eml_from_self(self):
        """Last-resort reconstruction from bf.email fields only.

        Used when there is no raw_rfc822 AND no linked mail.message — rare,
        but possible for some legacy or edge-case rows.
        """
        self.ensure_one()
        msg = email.message.EmailMessage(policy=email.policy.SMTP)
        if self.email_from:
            msg["From"] = self.email_from
        if self.email_to:
            msg["To"] = self.email_to
        if self.email_cc:
            msg["Cc"] = self.email_cc
        if self.subject:
            msg["Subject"] = self.subject
        if self.date:
            msg["Date"] = email.utils.format_datetime(
                self.date if self.date.tzinfo else self.date.replace(tzinfo=timezone.utc)
            )
        if self.message_id_header:
            msg["Message-ID"] = self.message_id_header
        if self.in_reply_to:
            msg["In-Reply-To"] = self.in_reply_to
        html_body = self.body_html or ""
        text_body = tools.html2plaintext(html_body) if html_body else ""
        msg.set_content(text_body or "")
        if html_body:
            msg.add_alternative(html_body, subtype="html")
        return msg.as_bytes()

    def _eml_filename(self):
        """Build a safe filename: YYYY-MM-DD_from_subject.eml."""
        self.ensure_one()
        date_part = self.date.strftime("%Y-%m-%d") if self.date else "undated"
        _nom, bare = parseaddr(self.email_from or "")
        local = (bare.split("@", 1)[0] if bare else "") or "unknown"
        local = self._eml_slug(local)
        subject = self._eml_slug(self.subject or "")
        parts = [p for p in (date_part, local, subject) if p]
        stem = "_".join(parts) or f"message_{self.id}"
        return f"{stem[:120]}.eml"

    @staticmethod
    def _eml_slug(text):
        """ASCII-safe slug, max 60 chars, alphanum + dashes."""
        if not text:
            return ""
        normalized = unicodedata.normalize("NFKD", text)
        ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
        cleaned = re.sub(r"[^A-Za-z0-9]+", "-", ascii_text).strip("-")
        return cleaned[:60].lower()

    def action_open_in_chatter(self):
        """Navigate to the source record form (chatter visible)."""
        self.ensure_one()
        if not self.res_model or not self.res_id:
            return False
        self.env[self.res_model].check_access_rights("read")
        self.env[self.res_model].browse(self.res_id).check_access_rule("read")
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "views": [[False, "form"]],
            "target": "current",
        }

    def action_open_conversation(self):
        """Open the list view filtered by RFC 2822 thread root.

        When the row has no thread_root_id, fall back to subject-prefix
        matching (Re:/Fwd:-stripped) for the same partner.
        """
        self.ensure_one()
        domain = []
        if self.thread_root_id:
            domain = [("thread_root_id", "=", self.thread_root_id)]
        else:
            cleaned = re.sub(r"^(re|fwd|tr|fw)\s*:\s*", "", (self.subject or ""), flags=re.IGNORECASE).strip()
            if cleaned and self.partner_id:
                domain = [
                    ("subject", "ilike", cleaned),
                    ("partner_id", "=", self.partner_id.id),
                ]
        return {
            "type": "ir.actions.act_window",
            "name": f"Fil : {(self.subject or '')[:60]}",
            "res_model": "bf.email",
            "view_mode": "list,form",
            "domain": domain,
            "context": {"search_default_group_date": 0},
        }

    def action_reroute(self):
        """Open the reroute wizard pre-filled with selected bf.email rows."""
        if not self:
            return False
        return {
            "type": "ir.actions.act_window",
            "name": _("Import into a chatter"),
            "res_model": "bf.email.reroute",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_bf_email_ids": [(6, 0, self.ids)],
            },
        }

    # ------------------------------------------------------------------
    # "Nouveau ▾" — create a record (task / ticket / expense / invoice)
    # FROM the email. The record is created immediately and the *email
    # itself* is imported into its chatter (rendered body + original
    # attachments + the full .eml), exactly like "Lier à un dossier" — rather
    # than dumping the body into a description/narration text field. The
    # bf.email row is then filed under the new record. Triggered by the header
    # OWL widget. If the server-side create or the chatter import raises, we
    # fall back to the legacy create-only blank form so the button is never
    # left non-functional on a live record.
    # ------------------------------------------------------------------
    def _open_create_form(self, model, name, ctx):
        """Return an act_window opening a new (res_id=False) form of ``model``
        pre-filled via the ``default_*`` keys in ``ctx``. Legacy fallback for
        ``_spawn_from_email`` when an immediate create is not possible."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": model,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "current",
            "context": ctx,
        }

    @api.model
    def _import_param_bool(self, key, default=True):
        """Read an ``ir.config_parameter`` boolean (off = 0/false/no/off).

        ``get_param`` returns ``False`` (not ``None``) for a missing key, so
        guard the unset case before calling string methods.
        """
        val = self.env["ir.config_parameter"].sudo().get_param(key)
        if not val:
            return default
        return str(val).strip().lower() not in ("0", "false", "no", "off")

    def _materialize_email_attachments(self, res_model, res_id):
        """Return ir.attachment ids — the email's original attachments plus
        the full reconstructed .eml — bound to ``(res_model, res_id)`` so they
        can ride along in a chatter post.

        Originals come from ``raw_rfc822`` (IMAP rows) when present, else from
        the linked ``mail.message``. The .eml preserves the complete source
        (headers included) and stays forwardable. Either part can be turned
        off via the system parameters ``bf_email.import_attach_originals`` /
        ``bf_email.import_attach_eml`` (both default on) — the .eml already
        re-contains the originals, so storage-sensitive tenants can keep one.
        """
        self.ensure_one()
        Attachment = self.env["ir.attachment"].sudo()
        ids = []
        if self._import_param_bool("bf_email.import_attach_originals", True):
            if self.raw_rfc822:
                try:
                    parsed = bf_email_imap.parse_rfc822(base64.b64decode(self.raw_rfc822))
                    for filename, content in bf_email_imap.extract_attachments(parsed):
                        att = Attachment.create({
                            "name": filename,
                            "datas": bf_email_imap.attachment_to_b64(content),
                            "res_model": res_model,
                            "res_id": res_id,
                        })
                        ids.append(att.id)
                except Exception:
                    _logger.warning(
                        "bf.email #%s: attachment extraction from raw_rfc822 failed",
                        self.id, exc_info=True,
                    )
            elif self.mail_message_id:
                for att in self.mail_message_id.attachment_ids:
                    try:
                        ids.append(att.copy({"res_model": res_model, "res_id": res_id}).id)
                    except Exception:
                        continue
        if self._import_param_bool("bf_email.import_attach_eml", True):
            try:
                eml = Attachment.create({
                    "name": self._eml_filename(),
                    "datas": base64.b64encode(self._build_eml_bytes()).decode("ascii"),
                    "mimetype": "message/rfc822",
                    "res_model": res_model,
                    "res_id": res_id,
                })
                ids.append(eml.id)
            except Exception:
                _logger.warning(
                    "bf.email #%s: .eml reconstruction failed for chatter import",
                    self.id, exc_info=True,
                )
        return ids

    def _import_into_chatter(self, target, force_file=False,
                             subtype_xmlid="mail.mt_note"):
        """Post this email into ``target``'s chatter as an email-type message
        (rendered body + original attachments + the full .eml) and file the
        bf.email row under ``target``.

        ``subtype_xmlid`` : **note interne** par défaut. Classer un courriel
        reçu n'en fait pas un envoi : le geste range une trace, il n'écrit à
        personne. Le téléphone le fait depuis le lot 18.0.11.36.0 (audit du
        2026-09-08, S-M6) ; le poste suivait « Discussion » depuis toujours, et
        les abonnés de la fiche, portail compris, recevaient le courriel
        entrant au complet, trente secondes plus tard par le cron différé.
        Mesuré sur une base réelle : 483 courriels
        classés à la main, 68 ont notifié quelqu'un, 165 avis en tout, dont une
        vingtaine vers de vraies personnes du dehors. Arbitrage de l'opérateur au
        questionnaire du 2026-09-18.

        Le paramètre reste : un appelant qui veut vraiment prévenir les
        abonnés passe ``mail.mt_comment`` en le sachant.

        Au chatter, la note garde sa bulle verte ou bleue de courriel : Odoo
        tire la couleur du sous-type, ``bf_email_chatter_bubble.js`` la rend
        aux messages de type courriel.

        Single source of truth for "import an email into a chatter": used by
        both "Nouveau ▾" (``_spawn_from_email``) and "Lier à un dossier"
        (``bf.email.reroute._reroute_one``). Returns the posted ``mail.message``
        (or ``False``).

        Filing rule: orphan rows (no linked ``mail.message``, no ``res_id``)
        are always promoted; ``force_file=True`` (reroute) promotes regardless.
        A row already linked to a chatter is never re-filed — we only post a
        copy. The Message-ID is preserved whenever the row is not yet a chatter
        message, so a later reply threads onto the target; re-using it on an
        already-linked row would duplicate the identifier across two chatters.
        """
        self.ensure_one()
        target.ensure_one()
        target_model = target._name
        target_id = target.id
        preserve_mid = not self.mail_message_id
        should_file = force_file or (not self.mail_message_id and not self.res_id)

        attachment_ids = self._materialize_email_attachments(target_model, target_id)

        post_kwargs = {
            "body": self.body_html or "",
            "subject": self.subject or "",
            "message_type": "email",
            "subtype_xmlid": subtype_xmlid,
            "email_from": self.email_from or "",
            "author_id": self.author_id.id if self.author_id else False,
            "body_is_html": True,
        }
        if preserve_mid and self.message_id_header:
            post_kwargs["message_id"] = self.message_id_header
        if self.date:
            post_kwargs["date"] = fields.Datetime.to_string(self.date)
        if attachment_ids:
            post_kwargs["attachment_ids"] = attachment_ids

        new_msg = target.with_context(
            mail_create_nosubscribe=True,
            mail_create_nolog=True,
            mail_notify_force_send=False,
            mail_auto_subscribe_no_notify=True,
            tracking_disable=True,
        ).message_post(**post_kwargs)

        if new_msg and new_msg.body:
            fixed = bf_email_imap.unwrap_double_encoded_html(new_msg.body)
            if fixed != new_msg.body:
                new_msg.write({"body": fixed})

        if should_file:
            self.write({
                "mail_message_id": new_msg.id if new_msg else False,
                "res_model": target_model,
                "res_id": target_id,
                "record_name": (target.display_name or "")[:200],
                "source": "gateway" if self.source == "imap" else self.source,
            })
        return new_msg

    def _move_chatter_message(self, target):
        """Re-router un courriel DÉJÀ posé sur un chatter : déplacer le
        ``mail.message`` existant vers ``target``.

        Ce n'est pas un second import. Reposter le corps sur la nouvelle fiche
        laisserait la copie fautive sur l'ancienne — or c'est précisément de
        s'en débarrasser qu'il s'agit — et deux chatters porteraient le même
        Message-ID, ce que la déduplication du cron de relève lit comme un
        doublon à écarter au hasard. On déplace donc le message : c'est le même
        courriel qui change de dossier, pas un nouveau.

        Retourne le ``mail.message`` déplacé.
        """
        self.ensure_one()
        target.ensure_one()
        msg = self.mail_message_id
        if not msg:
            raise UserError(_(
                "Email #%s has no chatter message to move.",
                self.id,
            ))
        target_model, target_id = target._name, target.id
        if msg.model == target_model and msg.res_id == target_id:
            raise UserError(_(
                "The email is already filed under \"%s\".",
                target.display_name or target_model,
            ))

        # Sortir un message d'une fiche est une écriture SUR CETTE FICHE. Sans
        # ce contrôle, quiconque peut lire le courriel pourrait le retirer du
        # chatter d'un dossier auquel il n'a pas droit en écriture — et la
        # trace disparaîtrait de là où quelqu'un d'autre la cherche.
        source = False
        if msg.model and msg.res_id and msg.model in self.env:
            source = self.env[msg.model].browse(msg.res_id).exists()
            if source:
                source.check_access("write")

        # Le déplacement lui-même est en sudo : ``mail.message`` n'accorde pas
        # l'écriture à un interne ordinaire, et les deux fiches concernées
        # viennent d'être vérifiées à son nom.
        msg.sudo().write({
            "model": target_model,
            "res_id": target_id,
            "record_name": (target.display_name or "")[:200],
        })
        # Les pièces jointes suivent le message. Seules celles qui pointaient
        # vers l'ancienne fiche : une pièce partagée avec un autre
        # enregistrement n'a pas à être ré-attribuée au passage.
        if source and msg.attachment_ids:
            moving = msg.attachment_ids.filtered(
                lambda a: a.res_model == source._name and a.res_id == source.id
            )
            if moving:
                moving.sudo().write({
                    "res_model": target_model,
                    "res_id": target_id,
                })

        if source:
            # L'ancienne fiche perd un message ; sans note, elle le perd sans
            # trace, et c'est le genre de disparition qu'on passe une heure à
            # comprendre six mois plus tard.
            try:
                source.sudo()._message_log(body=Markup(_(
                    "<p>Email \"%(subject)s\" re-routed to <b>%(target)s</b>.</p>"
                )) % {
                    "subject": self.subject or _("(no subject)"),
                    "target": target.display_name or f"{target_model} #{target_id}",
                })
            except Exception:  # pragma: no cover (défensif)
                _logger.warning(
                    "bf.email #%s: note de re-routage impossible sur %s #%s",
                    self.id, source._name, source.id, exc_info=True,
                )

        self.write({
            "res_model": target_model,
            "res_id": target_id,
            "record_name": (target.display_name or "")[:200],
        })
        return msg

    def _spawn_from_email(self, model, create_vals, name, legacy_ctx):
        """Create ``model`` from this email, import the email into the new
        record's chatter, and open the saved record.

        Falls back to the legacy create-only blank form (``legacy_ctx``) when
        the model is unavailable or the create/import raises — so the "Nouveau"
        button always does something sensible on a live record.
        """
        self.ensure_one()
        if model not in self.env:
            return self._open_create_form(model, name, legacy_ctx)
        try:
            with self.env.cr.savepoint():
                record = self.env[model].create(create_vals)
                self._import_into_chatter(record)
                # Turning the email into a record handles it: drop it out of
                # the inbox (independent of read/replied status). Reversible
                # via « Remettre en boîte ».
                if not self.is_handled:
                    self.is_handled = True
        except Exception:
            _logger.warning(
                "bf.email #%s: immediate %s create + chatter import failed; "
                "falling back to the blank form", self.id, model, exc_info=True,
            )
            return self._open_create_form(model, name, legacy_ctx)
        return {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": model,
            "res_id": record.id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "current",
        }

    def action_create_task(self):
        """Create a project.task from this email and import the email into its
        chatter (no longer dumped into the task description)."""
        self.ensure_one()
        name = self.subject or _("(No subject)")
        create_vals = {"name": name, "partner_id": self.partner_id.id}
        legacy_ctx = {
            "default_name": name,
            "default_partner_id": self.partner_id.id,
            "default_description": self.body_html or self.body_preview or "",
        }
        return self._spawn_from_email(
            "project.task", create_vals, _("New task"), legacy_ctx,
        )

    def action_create_helpdesk_ticket(self):
        """Create a helpdesk.ticket from this email and import the email into
        its chatter. ``helpdesk.ticket.description`` is required, so it is
        seeded with a pointer to the chatter rather than the raw body."""
        self.ensure_one()
        if "helpdesk.ticket" not in self.env:
            raise UserError(_("The Helpdesk module is not installed."))
        name = self.subject or _("(No subject)")
        create_vals = {
            "name": name,
            "partner_id": self.partner_id.id,
            "partner_email": self.email_from or "",
            "description": _(
                "<p>Original email imported into the discussion thread "
                "below.</p>"
            ),
        }
        legacy_ctx = {
            "default_name": name,
            "default_partner_id": self.partner_id.id,
            "default_partner_email": self.email_from or "",
            "default_description": self.body_html or self.body_preview or "",
        }
        return self._spawn_from_email(
            "helpdesk.ticket", create_vals, _("New ticket"), legacy_ctx,
        )

    def action_create_expense(self):
        """Create an hr.expense from this email and import the email into its
        chatter."""
        self.ensure_one()
        if "hr.expense" not in self.env:
            raise UserError(_("The Expenses module is not installed."))
        name = self.subject or _("(No subject)")
        create_vals = {"name": name, "employee_id": self.env.user.employee_id.id}
        legacy_ctx = {
            "default_name": name,
            "default_employee_id": self.env.user.employee_id.id,
        }
        return self._spawn_from_email(
            "hr.expense", create_vals, _("New expense"), legacy_ctx,
        )

    def action_create_vendor_bill(self):
        """Create a vendor bill (account.move) from this email and import the
        email into its chatter (no longer dumped into the narration)."""
        self.ensure_one()
        create_vals = {
            "move_type": "in_invoice",
            "partner_id": self.partner_id.id,
            "ref": self.subject or "",
        }
        legacy_ctx = {
            "default_move_type": "in_invoice",
            "default_partner_id": self.partner_id.id,
            "default_ref": self.subject or "",
            "default_narration": self.body_html or self.body_preview or "",
        }
        return self._spawn_from_email(
            "account.move", create_vals, _("New vendor bill"), legacy_ctx,
        )

    def action_create_customer_invoice(self):
        """Create a customer invoice (account.move) from this email and import
        the email into its chatter (no longer dumped into the narration)."""
        self.ensure_one()
        create_vals = {
            "move_type": "out_invoice",
            "partner_id": self.partner_id.id,
            "invoice_origin": self.subject or "",
        }
        legacy_ctx = {
            "default_move_type": "out_invoice",
            "default_partner_id": self.partner_id.id,
            "default_invoice_origin": self.subject or "",
            "default_narration": self.body_html or self.body_preview or "",
        }
        return self._spawn_from_email(
            "account.move", create_vals, _("New customer invoice"), legacy_ctx,
        )

    def action_create_crm_lead(self):
        """Create a crm.lead from this email and import the email into its
        chatter. ``crm.lead.type`` defaults itself (lead/opportunity per the
        leads feature), so a minimal create is enough."""
        self.ensure_one()
        if "crm.lead" not in self.env:
            raise UserError(_("The CRM module is not installed."))
        name = self.subject or _("(No subject)")
        create_vals = {
            "name": name,
            "partner_id": self.partner_id.id,
            "email_from": self.email_from or "",
        }
        legacy_ctx = {
            "default_name": name,
            "default_partner_id": self.partner_id.id,
            "default_email_from": self.email_from or "",
            "default_description": self.body_html or self.body_preview or "",
        }
        return self._spawn_from_email(
            "crm.lead", create_vals, _("New lead"), legacy_ctx,
        )

    # ------------------------------------------------------------------
    # Cron: incremental sync from mail.message
    # ------------------------------------------------------------------
    @api.model
    def _cron_sync_emails(self):
        """Sync new mail.message records of type 'email' into bf.email.

        Watermark uses ``create_date`` (insertion time), not ``date``
        (sender's send time). Backdated imports (manual IMAP imports,
        forwarded emails with original send dates) would otherwise fall
        below the watermark and never get picked up.

        Per-recipient fan-out (18.0.6.0.0): each message is projected once
        per involved internal user (author + notified recipients), each row
        owned by that user, so every user's unified inbox sees the chatter/
        gateway traffic that concerns them. Messages involving no internal
        user fall back to the cron user (nothing is lost).
        """
        ICP = self.env["ir.config_parameter"].sudo()
        last_sync = (_read_watermark(self.env, "bf_email.last_sync_date")
                     or "2000-01-01 00:00:00")
        batch_size = int(ICP.get_param("bf_email.sync_batch_size", "200"))

        # ``>=`` (not ``>``): create_date is not unique. A bulk import can
        # insert a whole thread at one identical timestamp; with strict ``>``,
        # once the watermark lands on that exact second every sibling message
        # is skipped *permanently* (never retried) — the cause of the missing
        # cluster. ``>=`` re-scans the boundary timestamp each run;
        # _should_sync dedups by (message_id, user) so no duplicate is created,
        # and the cluster size is always far below batch_size in practice.
        messages = self.env["mail.message"].sudo().search(
            [
                ("create_date", ">=", last_sync),
                "|",
                    ("message_type", "=", "email"),
                    "&",
                        ("message_type", "=", "comment"),
                        ("notification_ids.notification_type", "=", "email"),
            ],
            limit=batch_size,
            order="create_date asc",
        )

        if not messages:
            return

        created = 0
        skipped = 0
        latest_date = last_sync

        for msg in messages:
            msg_date_str = fields.Datetime.to_string(msg.create_date)
            latest_date = max(latest_date, msg_date_str)

            for target in self._route_target_users(msg):
                # Run dedup + vals + create in the target's environment so
                # user_id/company_id defaults, direction (env.user-relative)
                # and rule application all belong to the row owner — same
                # pattern as _sync_account for IMAP rows.
                #
                # NOT with_company(): that one *prepends* to
                # allowed_company_ids instead of replacing it, so the
                # caller's own companies stay in the context. Run from the
                # web UI with several companies enabled, env.company then
                # raises AccessError ("Access to unauthorized or invalid
                # companies.") on every target who isn't in all of them —
                # in _prepare_email_vals, outside the try below, so the
                # whole sync aborts. The cron never hit it: it runs with an
                # empty allowed_company_ids.
                BfTarget = self.with_user(target).with_context(
                    allowed_company_ids=target.company_id.ids
                )
                if not BfTarget._should_sync(msg):
                    skipped += 1
                    continue

                vals = BfTarget._prepare_email_vals(msg)
                if not vals:
                    skipped += 1
                    continue

                try:
                    with self.env.cr.savepoint():
                        BfTarget.with_context(
                            mail_create_nosubscribe=True,
                            tracking_disable=True,
                        ).create(vals)
                    created += 1
                except Exception:
                    _logger.warning(
                        "Failed to sync mail.message %s for user %s",
                        msg.id, target.id, exc_info=True,
                    )
                    skipped += 1

        if latest_date != last_sync:
            _write_watermark(self.env, "bf_email.last_sync_date", latest_date)
        _logger.info(
            "bf.email sync: %d created, %d skipped (from %d messages)",
            created,
            skipped,
            len(messages),
        )

    @api.model
    def _route_target_users(self, msg):
        """Internal users who should own a bf.email projection of ``msg``.

        = the internal user behind the author (their outbound copy) plus
        every internal user notified on the message (their inbound copy).
        Excludes portal/share users, inactive users, OdooBot and the uids
        listed in ICP ``bf_email.route_exclude_user_ids`` (comma-separated
        — service accounts like the meeting-processor API user shouldn't
        accumulate inbox rows nobody reads; same knob name as the other
        tenants' copies of this module).

        When no internal user is *notified* — the classic case being an
        inbound customer reply that Odoo logs on a record as a bare "Note"
        (subtype ``mail.mt_note``), which notifies nobody: invoice
        (``account.move``) replies come in this way, unlike task replies
        which arrive as "Discussion" and do notify followers — fall back
        to the internal **followers of the underlying record**
        (``model``/``res_id``). This routes the reply to the people
        actually responsible for it (the invoice's salesperson, the task's
        followers…) instead of dumping every unattributable message on the
        cron runner. Only genuine orphans — no linked record, or a record
        with no internal follower (bounces, third-party notifications) —
        fall through to the current (cron) user, so nothing is ever lost.

        Rows are created ``with_user(target)`` so direction/dedup/rules are
        per-owner and orphan outbound is kept (fallback), not dropped.
        """
        raw = self.env["ir.config_parameter"].sudo().get_param(
            "bf_email.route_exclude_user_ids", ""
        )
        excluded = {
            int(tok) for tok in raw.replace(";", ",").split(",")
            if tok.strip().isdigit()
        }
        excluded.add(1)  # OdooBot / superuser

        def _internal(partners):
            return partners.user_ids.filtered(
                lambda u: u.active and not u.share and u.id not in excluded
            )

        partners = msg.author_id | msg.notification_ids.res_partner_id
        users = _internal(partners)

        # Nobody internal was notified: attribute the row to the internal
        # followers of the record the message lives on, rather than the cron
        # runner. Best-effort and fully guarded (uninstalled model, non-
        # mail.thread target, deleted record) — a lookup failure must never
        # break the projection cron, which calls this outside its try/except.
        if not users and msg.model and msg.res_id and msg.model in self.env:
            try:
                record = self.env[msg.model].sudo().browse(msg.res_id).exists()
                if record and "message_follower_ids" in record._fields:
                    users = _internal(record.message_follower_ids.partner_id)
            except Exception:  # pragma: no cover - defensive
                _logger.warning(
                    "bf.email: follower fallback failed for %s,%s",
                    msg.model, msg.res_id, exc_info=True,
                )

        return users or self._projection_fallback_user()

    @api.model
    def _projection_fallback_user(self):
        """Owner for a message no internal user can be attributed to.

        Must never be ``env.user``. ``action_sync_now`` exposes this
        projection to any internal user through the inbox Sync button, so an
        ``env.user`` fallback files every unattributable message — customer
        replies on invoices, bounces, service-account mail — under whoever
        happened to click, carrying its subject, addresses and a
        sudo()-resolved record name.

        Resolved from the projection cron's own configured user, so the answer
        is the same whoever triggers the projection.
        """
        cron = self.env.ref(
            "bf_email_management.ir_cron_sync_emails", raise_if_not_found=False
        )
        user = cron.sudo().user_id if cron else False
        return user or self.env.ref(
            "base.user_admin", raise_if_not_found=False
        ) or self.env.user

    @api.model
    def _should_sync(self, msg):
        """Check if a mail.message should be synced (dedup).

        Three outcomes:
        - Returns ``False`` if a non-orphan row already represents this
          Message-ID (true duplicate, skip).
        - Returns ``False`` after PROMOTING an IMAP-orphan row (source='imap',
          ``mail_message_id=False``) to a chatter row by linking the new
          ``mail.message``. Preserves the original UNIQUE row.
        - Returns ``True`` if no row exists yet — caller should ``create``.

        Includes archived records via active_test=False — the UNIQUE
        constraint on (message_id_header, company_id) spans all rows
        regardless of active, so we must match that scope to avoid
        IntegrityError when a partner later archives and we re-sync.
        """
        if not msg.message_id:
            return True

        # Dedup by (message_id_header, user_id) — the UNIQUE constraint
        # spans (message_id_header, company_id, user_id) so per-user dedup
        # matches what would IntegrityError on create.
        existing = self.with_context(active_test=False).sudo().search([
            ("message_id_header", "=", msg.message_id),
            ("user_id", "=", self.env.uid),
        ], limit=1)
        if not existing:
            return True

        # Promote IMAP-orphan to chatter row if a real mail.message just landed.
        if existing.source == "imap" and not existing.mail_message_id:
            try:
                vals = self._prepare_email_vals(msg)
                if vals:
                    promote = {
                        "mail_message_id": msg.id,
                        "res_model": vals.get("res_model") or False,
                        "res_id": vals.get("res_id") or False,
                        "record_name": vals.get("record_name") or "",
                        "source": vals.get("source") or "gateway",
                        "partner_id": vals.get("partner_id") or existing.partner_id.id or False,
                        "author_id": vals.get("author_id") or existing.author_id.id or False,
                        "email_to": vals.get("email_to") or existing.email_to or "",
                        "email_cc": vals.get("email_cc") or existing.email_cc or "",
                        "has_calendar_part": vals.get("has_calendar_part") or existing.has_calendar_part,
                        "has_attachments": vals.get("has_attachments") or existing.has_attachments,
                        "attachment_count": vals.get("attachment_count") or existing.attachment_count,
                        "in_reply_to": vals.get("in_reply_to") or existing.in_reply_to or False,
                        "thread_root_id": vals.get("thread_root_id") or existing.thread_root_id or False,
                    }
                    existing.write(promote)
                    _logger.info(
                        "bf.email: promoted IMAP-orphan #%s to chatter (mail.message #%s)",
                        existing.id, msg.id,
                    )
            except Exception:
                _logger.warning(
                    "bf.email: failed to promote orphan #%s for mail.message #%s",
                    existing.id, msg.id, exc_info=True,
                )
        return False

    @api.model
    def _prepare_email_vals(self, msg):
        """Build bf.email values dict from a mail.message record."""
        direction = self._detect_direction(msg)

        record_name = ""
        if msg.res_id and msg.model:
            try:
                record = self.env[msg.model].sudo().browse(msg.res_id)
                if record.exists():
                    record_name = record.display_name or ""
            except Exception:
                pass

        attachment_ids = msg.attachment_ids

        # email_to: use mail.message.email_to if available, else build from partners
        email_to_str = ""
        if hasattr(msg, "email_to") and msg.email_to:
            email_to_str = msg.email_to
        elif msg.partner_ids:
            email_to_str = ", ".join(
                p.email for p in msg.partner_ids if p.email
            )

        # email_cc: use mail.message.email_cc if available
        email_cc_str = ""
        if hasattr(msg, "email_cc") and msg.email_cc:
            email_cc_str = msg.email_cc

        # partner_id: main external contact
        if direction == "in":
            partner = msg.author_id or False
        else:
            # For outbound: first non-internal recipient
            partner = False
            for p in msg.partner_ids:
                if not p.user_ids:
                    partner = p
                    break
            if not partner and msg.partner_ids:
                partner = msg.partner_ids[0]

        # Drop partner / author refs whose row no longer exists. mail.message
        # holds raw int FKs and Odoo doesn't auto-null them when a partner is
        # deleted, so blindly forwarding the id would trip the bf_email FK.
        partner_id = partner.id if partner and partner.exists() else False
        author_id = msg.author_id.id if msg.author_id and msg.author_id.exists() else False

        in_reply_to = msg.parent_id.message_id if msg.parent_id else False
        # Walk parent chain for thread root; fall back to in_reply_to or self.
        thread_root = msg.message_id or False
        cursor = msg.parent_id
        seen = set()
        while cursor and cursor.id not in seen and cursor.message_id:
            seen.add(cursor.id)
            thread_root = cursor.message_id
            cursor = cursor.parent_id
        # Une réponse dont l'envoi a retenu le fil répond au COURRIEL
        # cité, pas au premier message de la fiche où elle est postée. Sa racine
        # est celle du fil de courriel, comme pour un message reçu
        # (`bf_email_imap`, premier Message-ID du References).
        chaine = fil_de_reponse.ids_surs(msg.sudo().bf_references_reponse)
        if chaine:
            # ⚠️ La racine est celle de la RANGÉE citée, pas le premier
            # Message-ID de la chaîne : « À répondre », l'héritage du « traité »
            # et le repli des conversations apparient sur `thread_root_id`, et
            # une rangée née de la passerelle porte la racine du chatter.
            # La rangée de l'usager du miroir d'abord (la synchro et
            # `_bf_resolve_mirror` travaillent sous lui) : une rangée d'un autre
            # usager peut porter une autre racine (IMAP chez l'un, passerelle
            # chez l'autre). N'importe laquelle sinon, la plus récente.
            Cites = self.sudo().with_context(active_test=False)
            cite = Cites.search([("message_id_header", "=", chaine[-1]),
                                 ("user_id", "=", self.env.uid)],
                                order="date desc, id desc", limit=1) \
                or Cites.search([("message_id_header", "=", chaine[-1])],
                                order="date desc, id desc", limit=1)
            in_reply_to = chaine[-1]
            thread_root = cite.thread_root_id or chaine[0]

        # La passerelle ne garde pas les en-têtes, mais les serveurs
        # réglés « Garder l'original » joignent le message reçu. Et Odoo garde
        # le pliage de l'objet (« …Consent\n Planner… ») et perd les lettres
        # d'un objet 8 bits : on le déplie, et on le relit dans l'original.
        raw_headers = self._bf_entetes_du_message(msg)

        return {
            "date": msg.date,
            "email_from": bf_email_imap.unfold_display(msg.email_from or ""),
            "email_to": email_to_str,
            "email_cc": email_cc_str,
            "subject": self._bf_objet_repare(msg.subject or "", raw_headers),
            "raw_headers": raw_headers,
            "direction": direction,
            "source": "gateway" if msg.message_type == "email" else "chatter",
            "message_id_header": msg.message_id or False,
            "in_reply_to": in_reply_to,
            "thread_root_id": thread_root,
            "mail_message_id": msg.id,
            "res_model": msg.model or False,
            "res_id": msg.res_id or False,
            "record_name": record_name[:200],
            "partner_id": partner_id,
            "author_id": author_id,
            "has_attachments": bool(attachment_ids),
            "attachment_count": len(attachment_ids),
            "has_calendar_part": any(
                (a.mimetype or "").lower().startswith("text/calendar")
                for a in msg.attachment_ids
            ),
            "company_id": self.env.company.id,
        }

    @api.model
    def _bf_entetes_du_message(self, message):
        """En-têtes de l'original qu'Odoo joint à un message reçu, ou "".

        Un serveur de réception réglé « Garder l'original » joint le message
        reçu au ``mail.message`` sous le nom ``original_email.eml``, AVANT les
        pièces du message (``_message_parse_extract_payload`` l'ajoute en tête
        de liste, et toutes les pièces naissent d'un seul ``create``) : c'est
        donc la pièce de ce nom à l'id le plus BAS. On ne lit qu'elle.

        🔴 Un expéditeur peut joindre son propre ``original_email.eml``, avec
        le Message-ID de son message et de faux résultats SPF ou DKIM (la
        plainte de pourriel, ``_report_evidence``, les cite ; le désabonnement
        en un clic poste vers l'URL lue). Il passe APRÈS celui d'Odoo, donc
        jamais lu. Et si un serveur de réception actif ne garde pas
        l'original, la seule pièce de ce nom peut être celle de l'expéditeur :
        on n'en lit alors aucune. Mesuré sur une boîte réelle : des réponses portent 2 à 5
        « originaux », le premier est le vrai.
        """
        if not message or message.message_type != "email":
            return ""
        wanted = bf_email_imap.normalize_message_id(message.message_id)
        if not wanted or not self._bf_originaux_fiables():
            return ""
        # La toute PREMIÈRE pièce du message, et posée par la passerelle
        # (`_process_attachments_for_post` y écrit `description` = nom). Le
        # « Classer » d'une ligne IMAP (`_materialize_email_attachments`) et
        # l'import par l'outil MCP créent les pièces du courriel sans
        # description : une pièce « original_email.eml » de l'expéditeur y
        # serait la seule de ce nom. Mesuré sur une boîte réelle : la quasi-totalité
        # des originaux portent la description ; les exceptions viennent de ces
        # imports.
        first = message.sudo().attachment_ids.sorted("id")[:1]
        if (not first or first.name != "original_email.eml"
                or first.description != "original_email.eml"):
            return ""
        try:
            headers = bf_email_imap.headers_text_from_bytes(
                self._bf_tete_de_piece(first))
        except Exception:
            _logger.debug("bf.email : original illisible (pièce %s)",
                          first.id, exc_info=True)
            return ""
        found = bf_email_imap.normalize_message_id(
            bf_email_imap.header_from_text(headers, "Message-ID"))
        return headers if found == wanted else ""

    @api.model
    def _bf_originaux_fiables(self):
        """Vrai quand chaque serveur de réception actif garde l'original."""
        if "fetchmail.server" not in self.env:
            return False
        servers = self.env["fetchmail.server"].sudo().search(
            [("active", "=", True)])
        return bool(servers) and all(servers.mapped("original"))

    @api.model
    def _bf_domaines_maison(self):
        """Domaines d'où Odoo envoie : alias, catchall, sociétés."""
        domaines = set()
        if "mail.alias.domain" in self.env:
            domaines |= set(self.env["mail.alias.domain"].sudo().search(
                []).mapped("name"))
        catchall = self.env["ir.config_parameter"].sudo().get_param(
            "mail.catchall.domain")
        if catchall:
            domaines.add(catchall)
        for mail in self.env["res.company"].sudo().search([]).mapped("email"):
            if mail and "@" in mail:
                domaines.add(mail.rpartition("@")[2])
        return {d.strip().lower() for d in domaines if d}

    def _bf_expediteur_concorde(self, headers):
        """Le From des en-têtes relus est-il plausible pour cette ligne ?

        Le Message-ID ne suffit pas : un autre message peut porter le même
        (une copie de liste, un relais qui le reprend). On exige la même
        adresse, le même domaine, ou un domaine d'où Odoo envoie (une
        notification part de « Nom <notifications@…> », la ligne garde l'auteur).

        ⚠️ Garde contre une collision, PAS contre un faussaire : qui forge un
        Message-ID forge aussi le From. Ce qui protège d'un faussaire, c'est
        qu'on n'écrit jamais sur une ligne qui a déjà ses en-têtes, et que les
        en-têtes d'un expéditeur n'engagent que son propre message.
        """
        self.ensure_one()
        livre = parseaddr(bf_email_imap.header_from_text(
            headers, "From"))[1].strip().lower()
        if not livre:
            return False
        ligne = parseaddr(self.email_from or "")[1].strip().lower()
        if not ligne or livre == ligne:
            return True
        domaine = livre.rpartition("@")[2]
        return (domaine == ligne.rpartition("@")[2]
                or domaine in self._bf_domaines_maison())

    # Les en-têtes tiennent dans la tête du fichier ; l'original d'un
    # courriel avec pièces pèse des mégaoctets, relu à chaque projection.
    _BF_TETE_OCTETS = 256 * 1024

    @api.model
    def _bf_tete_de_piece(self, attachment):
        """Les premiers octets d'une pièce, sans lire tout le fichier."""
        if attachment.store_fname:
            path = attachment._full_path(attachment.store_fname)
            with open(path, "rb") as handle:
                return handle.read(self._BF_TETE_OCTETS)
        return (attachment.raw or b"")[:self._BF_TETE_OCTETS]

    @api.model
    def _bf_objet_repare(self, subject, raw_headers=""):
        """Objet sur une ligne, lettres rendues.

        Déplie toujours. Quand l'objet a perdu des lettres (U+FFFD) ou porte de
        l'UTF-8 lu en latin-1, et que les en-têtes d'origine en donnent un
        meilleur, on prend celui-là.
        """
        subject = bf_email_imap.unfold_display(subject or "")
        if "\ufffd" in subject or (
                bf_email_imap.repair_mojibake(subject) != subject):
            origin = bf_email_imap.header_from_text(raw_headers, "Subject")
            if origin and "\ufffd" not in origin:
                subject = origin
        return bf_email_imap.repair_mojibake(subject)

    @api.model
    def _detect_direction(self, msg):
        """Detect if a message is inbound or outbound.

        Relative to ``env.user`` (the row owner being projected): a message
        is outbound only when *I* authored it. A colleague's message is
        inbound for me even though its author is an internal user —
        required for the per-recipient fan-out of ``_cron_sync_emails``.
        """
        if msg.author_id and self.env.user in msg.author_id.user_ids:
            return "out"
        return "in"

    # ------------------------------------------------------------------
    # Real-time wake-up (IMAP IDLE daemon)
    # ------------------------------------------------------------------
    # Dernier réveil accepté par usager, pour borner le débit. Par processus,
    # volontairement : une table servirait un compteur à écrire à chaque
    # arrivée de courriel, ce qui coûterait plus cher que ce qu'on protège.
    _imap_wake_seen = {}
    # Le miroir a son propre compteur : une rafale d'arrivées ne doit pas
    # faire taire le réveil d'un archivage, ni l'inverse.
    _imap_mirror_wake_seen = {}
    _IMAP_WAKE_MIN_INTERVAL = 2.0

    @api.model
    def imap_wake(self, reason=False):
        """Run the IMAP ingestion now instead of waiting for the 5-minute cron.

        Called over XML-RPC by the ``symbifox-imap-idle`` companion container,
        which holds one IMAP IDLE connection per active account and fires this
        the moment the server announces an arrival. All it does is ask the
        scheduler to run
        ``ir_cron_sync_imap`` immediately: ``_trigger`` writes an
        ``ir.cron.trigger`` row and NOTIFYs the cron worker, which is parked in
        ``select()`` on ``LISTEN cron_trigger`` and wakes within a second.

        Deliberately *not* a direct call to ``_cron_sync_imap``. Going through
        the scheduler keeps ingestion inside the single cron worker, so a wake
        can never run alongside the five-minute pass — ``_acquire_one_job``
        takes the row ``FOR NO KEY UPDATE SKIP LOCKED``. The daemon is an
        accelerator and never a second ingestion path: if it dies, the cron
        keeps its own schedule and nothing is lost but latency.

        Public (no leading underscore) because Odoo refuses RPC on private
        methods, and open to any internal user: the only thing it can do is
        make a cron that was going to run anyway run sooner. It returns no
        data. Repeated calls cannot pile up work — the scheduler runs the job
        one at a time — they can only keep it busy, which is bounded by how
        long one ingestion pass takes.

        No dedup guard on purpose. Skipping a wake because a trigger is
        already pending looks safe and is not: ``_reschedule_later`` deletes
        pending triggers *after* the job completes, so a message arriving
        while the pass is running would be skipped and then wait for the next
        scheduled pass.
        """
        cron = self.env.ref(
            "bf_email_management.ir_cron_sync_imap", raise_if_not_found=False
        )
        if not cron:
            _logger.warning("bf.email: réveil IMAP demandé, cron introuvable")
            return False
        cron = cron.sudo()
        if not cron.active:
            return False
        # Débit borné par usager. Sans ça, une boucle sur cette méthode
        # occupe l'unique fil de cron (max_cron_threads = 1) et retarde les
        # crons de TOUS les modules, pas seulement celui-ci. Fenêtre courte :
        # le guetteur temporise déjà ses réveils, et deux réveils rapprochés
        # déclencheraient de toute façon la même passe, qui lit tous les
        # comptes. L'état est par processus, donc la borne vaut par worker —
        # ça ramène un débit non borné à quelques appels par seconde, ce qui
        # suffit à retirer le levier.
        now = time.monotonic()
        last = self._imap_wake_seen.get(self.env.uid, 0.0)
        if now - last < self._IMAP_WAKE_MIN_INTERVAL:
            return True
        self._imap_wake_seen[self.env.uid] = now

        cron._trigger()
        # ``reason`` vient de l'appelant : un saut de ligne y forgerait des
        # lignes de journal, et une chaîne longue noierait le fichier.
        label = re.sub(r"\s+", " ", str(reason))[:120] if reason else "sans motif"
        _logger.info("bf.email: réveil IMAP déclenché (%s)", label)
        return True

    @api.model
    def imap_wake_mirror(self, reason=False):
        """Lancer le miroir maintenant plutôt qu'à la passe aux 5 minutes.

        Jumelle de ``imap_wake``, pour l'autre direction. Le guetteur IDLE
        l'appelle quand le serveur annonce un ``EXPUNGE`` : c'est ce que dit
        une boîte quand un message la quitte, donc quand on archive depuis le
        téléphone ou le webmail. Sans elle, « Traité » arrivait jusqu'à cinq
        minutes plus tard, et le geste semblait sans effet.

        Même forme et mêmes raisons que ``imap_wake`` : un ``_trigger()`` sur
        le cron, jamais un appel direct, pour que le travail reste dans
        l'unique fil de cron et ne puisse pas tourner en parallèle de la
        passe régulière. Son propre compteur de débit, pour qu'un réveil de
        miroir ne mange pas le budget de l'ingestion et inversement.
        """
        cron = self.env.ref(
            "bf_email_management.ir_cron_imap_mirror", raise_if_not_found=False
        )
        if not cron:
            _logger.warning("bf.email: réveil miroir demandé, cron introuvable")
            return False
        cron = cron.sudo()
        if not cron.active:
            return False
        now = time.monotonic()
        last = self._imap_mirror_wake_seen.get(self.env.uid, 0.0)
        if now - last < self._IMAP_WAKE_MIN_INTERVAL:
            return True
        self._imap_mirror_wake_seen[self.env.uid] = now

        cron._trigger()
        label = re.sub(r"\s+", " ", str(reason))[:120] if reason else "sans motif"
        _logger.info("bf.email: réveil du miroir IMAP déclenché (%s)", label)
        return True

    # ------------------------------------------------------------------
    # Cron: incremental sync from IMAP (Inbox + Sent live)
    # ------------------------------------------------------------------
    @api.model
    def _sync_own_accounts(self):
        """IMAP pull limited to the calling user's own accounts.

        The cron path deliberately walks every active account; the manual
        « Synchroniser » button must not, because it is reachable by any
        internal user. Opening somebody else's mailbox with their stored
        credentials, synchronously, inside the caller's HTTP worker, is not
        something a Sync button should do.

        Goes through ``_sync_account`` like the cron, so the mobile push that
        hangs off it still fires for the owner.
        """
        Account = self.env["bf.email.account"].sudo()
        accounts = Account.search([
            ("active", "=", True), ("user_id", "=", self.env.uid),
        ])
        for account in accounts:
            try:
                self._sync_account(account)
            except Exception as exc:
                account.write({"state": "error", "last_error": str(exc)})
                _logger.warning(
                    "bf.email manual sync, account %s failed: %s",
                    account.display_name, exc, exc_info=True,
                )

    @api.model
    def _mirror_own_accounts(self):
        """Miroir limité aux comptes de l'usager qui clique.

        « Synchroniser maintenant » ne faisait que l'ingestion : un archivage
        fait dans Thunderbird restait « à faire » jusqu'à la passe du miroir.
        Même garde que `_sync_own_accounts` : le bouton est offert à tout
        usager interne et n'ouvre que SES boîtes. Le réveil des reports échus
        reste au cron, qui vaut pour tout le monde.

        Un point de sauvegarde par compte : une erreur de base (la passe du
        cron qui écrit les mêmes lignes au même moment) n'annule que ce compte
        et laisse le bouton rendre son avis. Rend le nombre de lignes passées
        à « Traité ».
        """
        Account = self.env["bf.email.account"].sudo()
        accounts = Account.search([
            ("active", "=", True), ("user_id", "=", self.env.uid),
        ])
        handled = 0
        for account in accounts:
            try:
                with self.env.cr.savepoint():
                    handled += self._imap_mirror_account(account)
            except Exception:
                _logger.warning(
                    "bf.email manual mirror, account %s failed",
                    account.display_name, exc_info=True,
                )
        return handled

    @api.model
    def _cron_sync_imap(self):
        """Pull new messages from IMAP for every active bf.email.account.

        Iterates over each active account, opening a separate IMAP connection
        per account, executing the sync in the owner's environment so that
        new ``bf.email`` rows inherit ``user_id`` and ``company_id``.
        Watermarks are stored on the account row itself.
        """
        Account = self.env["bf.email.account"].sudo()
        accounts = Account.search([("active", "=", True)])
        if not accounts:
            _logger.debug("bf.email: no active IMAP accounts, skipping cron")
            return
        for account in accounts:
            try:
                self._sync_account(account)
            except Exception as exc:
                account.write({"state": "error", "last_error": str(exc)})
                _logger.warning(
                    "bf.email IMAP cron account %s failed: %s",
                    account.display_name, exc, exc_info=True,
                )

    @api.model
    def _sync_account(self, account):
        """Pull new IMAP messages for one account, advance watermarks."""
        if not (account.host and account.login and account.password):
            return
        try:
            conn = account._ouvrir_imap()
        except bf_email_imap.ImapConnectionError as exc:
            account.write({"state": "error", "last_error": str(exc)})
            _logger.warning(
                "bf.email IMAP (%s): %s", account.display_name, exc,
            )
            return

        # Run the sync in the account owner's environment so create() vals
        # default user_id/company_id correctly via env.user / env.company.
        # allowed_company_ids is *replaced*, not with_company()'d — see the
        # note in _cron_sync_emails.
        owner_env = self.with_user(account.user_id).with_context(
            allowed_company_ids=(
                account.company_id or account.user_id.company_id).ids
        ).env
        BfEmail = owner_env["bf.email"]
        try:
            # Le dossier des envoyés par son attribut \Sent, pas
            # par le nom « Sent » que Gmail n'a pas.
            for folder in account._live_folders():
                BfEmail._sync_imap_folder(conn, folder, account)
            # Ce que la garde a retenu pendant cette passe, annoncé en
            # un seul avis par dossier.
            self.env["bf.email.held"]._announce(account)
            account.write({
                "state": "connected",
                "last_error": False,
                "last_sync_date": fields.Datetime.now(),
            })
        finally:
            try:
                conn.logout()
            except Exception:
                pass

    @api.model
    def _cron_imap_reconcile(self, days=None, folders=None):
        """Watermark-independent gap-filler for IMAP capture.

        The live paths advance forward-only watermarks (``last_uid_sent`` /
        ``last_uid_inbox`` by UID, ``bf_email.last_sync_date`` by create_date)
        and move *past* anything they skip, fail on, or boundary-collide with
        — so a single missed message becomes a permanent hole that is never
        retried. This pass re-scans the last ``days`` of the live folders and
        ingests any message whose Message-ID has no ``bf.email`` row for the
        owner, regardless of watermark.

        Capture-side only: read-only IMAP (EXAMINE), no COPY/EXPUNGE/writeback.
        Idempotent — dedup on (message_id_header, user_id) means a second run
        finds nothing to do. ``days`` / ``folders`` override the defaults for
        a one-shot recovery (e.g. ``_cron_imap_reconcile(days=60)``).

        🔴 Depuis 18.0.11.40.0 la passe ne se limite plus à INBOX et Sent.
        Elle relit **tout ce que le serveur liste**, moins les dossiers de
        bruit — voir ``bf.email.account._reconcile_folder_names``. Sans ça un
        message archivé avant qu'une passe le voie n'était jamais capté du
        tout : 55 cas mesurés sur BF pour le seul dossier ``Archive``, sur
        deux mois et demi. Le prix est une passe plus longue, bornée par le
        ``SINCE`` de ``days`` ; le gain est qu'un trou de capture redevient un
        retard de six heures au lieu d'une perte définitive.
        """
        ICP = self.env["ir.config_parameter"].sudo()
        lookback = days if days is not None else int(
            ICP.get_param("bf_email.reconcile_days", "30")
        )
        forced_folders = list(folders) if folders else None
        since = (fields.Datetime.now() - timedelta(days=lookback)).date()
        # La passe du cron est gardée ; un rattrapage lancé avec
        # `days` ou `folders` est déjà une décision et passe outre : les
        # grosses vagues de vieux courriels relevées avant la garde étaient
        # toutes de ce genre-là.
        guarded = days is None and folders is None

        Account = self.env["bf.email.account"].sudo()
        accounts = Account.search([("active", "=", True)])
        total = 0
        for account in accounts:
            if not (account.host and account.login and account.password):
                continue
            try:
                conn = account._ouvrir_imap()
            except bf_email_imap.ImapConnectionError as exc:
                _logger.warning(
                    "bf.email reconcile (%s): %s", account.display_name, exc,
                )
                continue

            # Owner environment so any new row inherits user_id / company_id.
            owner_env = self.with_user(account.user_id).with_context(
                allowed_company_ids=(
                account.company_id or account.user_id.company_id).ids
            ).env
            BfEmail = owner_env["bf.email"]

            recovered = 0
            try:
                if forced_folders is not None:
                    target_folders = forced_folders
                else:
                    served = []
                    try:
                        served = bf_email_imap.list_folders(conn)
                    except Exception:
                        _logger.debug(
                            "bf.email reconcile (%s) : LIST illisible",
                            account.display_name, exc_info=True,
                        )
                    account._store_imap_folders(served)
                    target_folders = account._reconcile_folder_names(
                        served or None)
                for folder in target_folders:
                    if not bf_email_imap.select_folder(conn, folder, readonly=True):
                        continue
                    # L'étoile de TOUT le dossier, pas des seuls
                    # `days` derniers jours ; peu de messages en portent une.
                    self._bf_suivi_dossier(conn, account, folder)
                    uids = bf_email_imap.search_uids_in_range(conn, date_from=since)
                    if not uids:
                        continue
                    for i in range(0, len(uids), 200):
                        chunk = uids[i:i + 200]
                        headers = bf_email_imap.fetch_headers_bulk(conn, chunk)
                        # Un seul SELECT par paquet plutôt qu'un par message :
                        # la passe relit désormais tous les dossiers du
                        # serveur, et une requête par en-tête y coûtait des
                        # milliers d'allers-retours pour ne rien trouver.
                        wanted = {}
                        for uid, (msg, _seen) in headers.items():
                            message_id = str(msg.get("Message-ID", "")).strip()
                            if message_id:
                                wanted.setdefault(message_id, uid)
                        if not wanted:
                            continue
                        known = {
                            row["message_id_header"]
                            for row in BfEmail.with_context(
                                active_test=False
                            ).search_read([
                                ("message_id_header", "in", list(wanted)),
                                ("user_id", "=", account.user_id.id),
                            ], ["message_id_header"])
                        }
                        # Une ligne confiée (« Confier à ») est à
                        # un collègue et garde ce compte. Elle est connue : la
                        # recapter ferait un doublon chez le titulaire.
                        known |= {
                            row["message_id_header"]
                            for row in self.sudo().with_context(
                                active_test=False
                            ).search_read([
                                ("message_id_header", "in", list(wanted)),
                                ("account_id", "=", account.id),
                            ], ["message_id_header"])
                        }
                        # Relecture adverse : un courriel retenu,
                        # ignoré ou en cours d'ajout est connu aussi. Sans ça
                        # la passe retéléchargeait en entier chaque vieux
                        # courriel retenu, toutes les 6 h pendant 30 jours.
                        known |= set(self.env["bf.email.held"].sudo().search([
                            ("account_id", "=", account.id),
                            ("message_id", "in", list(wanted)),
                        ]).mapped("message_id"))
                        for message_id, uid in wanted.items():
                            if message_id in known:
                                continue
                            raw = bf_email_imap.fetch_rfc822(conn, uid)
                            if not raw:
                                continue
                            try:
                                with self.env.cr.savepoint():
                                    if BfEmail.with_context(
                                        bf_email_ingest_guard=guarded,
                                    )._ingest_rfc822(
                                        raw, uid, folder, account
                                    ):
                                        recovered += 1
                            except Exception:
                                _logger.warning(
                                    "bf.email reconcile: ingest failed "
                                    "UID %s in %r", uid, folder, exc_info=True,
                                )
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass

            if guarded:
                self.env["bf.email.held"]._announce(account)
            if recovered:
                _logger.info(
                    "bf.email reconcile (%s): recovered %d missing message(s) "
                    "over last %d day(s)",
                    account.display_name, recovered, lookback,
                )
            total += recovered

        if total:
            _logger.info(
                "bf.email reconcile: recovered %d missing message(s) total", total
            )
        return total

    @api.model
    def _cron_imap_mirror(self):
        """Recopier l'état du serveur sur les lignes, dans les DEUX sens.

        Toutes les 5 minutes, et sur demande depuis ``imap_wake_mirror``
        quand le guetteur IDLE voit un ``EXPUNGE``.

        Trois mouvements, dans cet ordre, pour chaque compte actif :

        1. **retour en boîte et ancrage manquant** — les UID vivants de
           l'INBOX qu'aucune ligne ancrée ne revendique sont résolus par
           Message-ID. Une ligne sans ``imap_uid`` (origine passerelle ou
           chatter) reçoit son repère ; une ligne qu'on avait vue SORTIE et
           qui est de retour dans l'INBOX est réancrée et **cesse d'être
           traitée**. C'est la symétrie qui manquait : archiver au webmail
           marquait « Traité », désarchiver ne le retirait jamais.
        2. **sortie** — une ligne ancrée dans l'INBOX dont l'UID a disparu
           est marquée hors boîte, et « Traité » si elle ne l'était pas.
        3. **réveil des reports échus** (avant tout le reste, sans IMAP).

        ⚠️ L'ordre 1 puis 2 n'est pas cosmétique. Si une boîte change de
        ``UIDVALIDITY``, tous les UID changent d'un coup : la passe 2 verrait
        toute la boîte disparue et marquerait tout « Traité », puis la
        passe 1 défer_ait tout. En réancrant d'abord, la passe 2 ne voit plus
        que de vraies sorties.

        ⚠️ La passe 1 refuse une ligne qui suit un AUTRE compte. Une même
        personne possède souvent deux boîtes et une adresse livrée aux deux y
        laisse deux copies physiques pour une seule ligne : lui écrire l'UID
        d'ici fabriquerait exactement l'UID périmé que la garde de
        ``_imap_writeback_move`` existe pour rattraper.

        La portée de la passe 2 est ``imap_in_inbox = True`` et non plus
        « les 90 derniers jours ». C'est à la fois plus juste et beaucoup
        moins cher : ce qui est déjà sorti n'a pas à ressortir, et la fenêtre
        de 90 jours laissait dormir pour toujours une ligne plus ancienne.
        Mesuré sur BF le 2026-09-20 : 3 lignes en portée au lieu de 1273.
        """
        # ---- Snooze wake-up first (cheap, no IMAP). Sudo because the cron
        #      runs as admin but rows belong to many users. ----
        now = fields.Datetime.now()
        # active_test=False : une ligne désactivée (héritage de l'ancien
        # « Archiver après import ») reste invisible aux recherches ordinaires,
        # donc ni son réveil ni son miroir IMAP ne tournaient jamais. Son
        # état IMAP restait figé sur la valeur du jour où elle a disparu.
        Rows = self.sudo().with_context(active_test=False)
        woken = Rows.search([
            ("snoozed_until", "!=", False),
            ("snoozed_until", "<=", now),
            ("is_handled", "=", True),
        ])
        if woken:
            woken.write({"is_handled": False, "snoozed_until": False,
                         "snooze_woken_at": now})
            _logger.info("bf.email: woke %s snoozed rows", len(woken))
            # Le report ne vaut que s'il RAPPELLE. Un courriel qui rentre en
            # boîte sans rien dire, c'est un courriel qu'on ne reverra qu'au
            # prochain coup d'oeil à la liste — et le bouton « Reporter » de
            # l'avis aurait alors servi à faire disparaître,
            # pas à différer. L'avis repart donc avec lui, à cinq minutes
            # près, marqué comme un réveil plutôt qu'une arrivée.
            #
            # Seule la popup est rappelée : la poussée vers le téléphone a son
            # propre interrupteur, éteint depuis, et la rallumer par
            # cette porte serait une décision prise ailleurs.
            self.env["bf.email.popup"]._notify_new_emails(woken, wake=True)

        # ---- IMAP mirror pass: one connection per active account. ----
        Account = self.env["bf.email.account"].sudo()
        accounts = Account.search([("active", "=", True)])
        for account in accounts:
            # Un point de sauvegarde par compte : le bouton
            # « Synchroniser » fait maintenant tourner le même miroir. S'il
            # vient d'écrire les mêmes lignes, l'écriture du cron échoue en
            # sérialisation ; sans point de sauvegarde, tout le passage était
            # annulé (comptes précédents, réveils des reports).
            try:
                with self.env.cr.savepoint():
                    self._imap_mirror_account(account)
            except Exception:
                _logger.warning(
                    "bf.email IMAP mirror (%s): passe annulée",
                    account.display_name, exc_info=True,
                )
        try:
            with self.env.cr.savepoint():
                self.env["bf.email.imap.index"].sudo()._bf_purger_inactifs()
        except Exception:
            _logger.warning("bf.email IMAP mirror : registre des comptes "
                            "inactifs non purgé", exc_info=True)

    def _imap_mirror_account(self, account):
        """Passes 1, 3 et 2 du miroir pour UN compte (voir `_cron_imap_mirror`).

        Sortie du cron pour que « Synchroniser maintenant » la fasse tourner
        sur les seuls comptes de l'usager (`_mirror_own_accounts`).

        Rend le nombre de lignes passées à « Traité » parce que leur message
        a quitté l'INBOX ou le dossier « Sent » au serveur.
        """
        Rows = self.sudo().with_context(active_test=False)
        if not (account.host and account.login and account.password):
            return 0
        # Le cron et « Synchroniser maintenant » peuvent viser la même boîte au
        # même moment : le second passe son tour au lieu d'attendre le premier
        # ou d'échouer en sérialisation sur les mêmes lignes.
        self.env.cr.execute(
            "SELECT pg_try_advisory_xact_lock(%s, %s)",
            (MIRROR_LOCK_CLASS, account.id))
        if not self.env.cr.fetchone()[0]:
            _logger.info(
                "bf.email IMAP mirror (%s) : passe déjà en cours, sautée",
                account.display_name)
            return 0
        try:
            conn = account._ouvrir_imap()
        except bf_email_imap.ImapConnectionError as exc:
            _logger.warning(
                "bf.email IMAP mirror (%s): %s", account.display_name, exc,
            )
            return 0
        folders = []
        search_ok = False
        returned = anchored = sent_handled = etoiles = 0
        # La passe 1 a-t-elle lu tous les UID non revendiqués ?
        adoption_complete = True
        # Les UID étoilés de l'INBOX. ``None`` = pas lus : rien à
        # conclure (un ensemble vide retirerait toutes les étoiles).
        flagged_uids = None
        # Les UID que des lignes revendiquent déjà comme étant en boîte.
        # Sert deux fois : à savoir ce qui est « inconnu » côté serveur,
        # et comme portée de la passe de sortie. Petit par construction,
        # puisqu'il ne contient que ce qu'on croit encore en INBOX.
        anchored_scope = [
            ("account_id", "=", account.id),
            ("imap_folder", "ilike", "INBOX"),
            ("imap_in_inbox", "=", True),
            ("imap_uid", "!=", False),
        ]
        claimed = {
            str(uid)
            for uid in Rows.search(anchored_scope).mapped("imap_uid")
            if uid
        }
        try:
            # L'arborescence pendant qu'on tient la connexion : la colonne
            # de gauche de la boîte de réception la lit dans le cache et
            # n'a alors jamais à ouvrir de session elle-même.
            try:
                folders = bf_email_imap.list_folders(conn)
            except Exception:
                _logger.debug(
                    "bf.email IMAP mirror (%s) : LIST illisible",
                    account.display_name, exc_info=True,
                )
            if not bf_email_imap.select_folder(conn, "INBOX", readonly=True):
                return 0
            # lue tout de suite, le SELECT suivant l'efface.
            uidvalidity = bf_email_imap.selected_uidvalidity(conn)
            status, data = conn.uid("SEARCH", None, "ALL")
            search_ok = status == "OK"
            if status != "OK" or not data or not data[0]:
                live_uids = set()
            else:
                raw = data[0]
                if isinstance(raw, bytes):
                    raw = raw.decode("ascii", errors="ignore")
                live_uids = {x for x in raw.split() if x.isdigit()}
            # élaguer seulement sur une réponse franche. Un SEARCH
            # raté rend une boîte vide, et viderait le registre pour rien : la
            # passe suivante relirait alors chaque en-tête.
            if uidvalidity and search_ok:
                self.env["bf.email.imap.index"].sudo()._bf_elaguer(
                    account, uidvalidity, live_uids)
            flagged_uids = bf_email_imap.search_flagged_uids(conn)

            # Passe 1, connexion encore ouverte : ce que l'INBOX contient
            # et qu'aucune ligne ancrée ne revendique.
            unclaimed = sorted(live_uids - claimed, key=int)
            if unclaimed:
                returned, anchored, adoption_complete = self._imap_mirror_adopt_complet(
                    conn, account, unclaimed, uidvalidity=uidvalidity,
                )
            # Passe 3, même connexion : nos copies « Sent » non
            # traitées que leur propriétaire a rangées au serveur.
            # ⚠️ Une erreur de transport y remonterait au cron, qui
            # annulerait tout le passage (passes des comptes précédents,
            # réveils) : la passe 3 échoue seule (11.54.1).
            try:
                sent_handled = self._imap_mirror_sent(conn, account)
            except (OSError, imaplib.IMAP4.error):
                _logger.warning(
                    "bf.email IMAP mirror (%s) : passe Sent interrompue",
                    account.display_name, exc_info=True)
        finally:
            try:
                conn.logout()
            except Exception:
                pass
            account._store_imap_folders(folders)

        # Passe 2 : ce qu'on croyait en boîte et qui n'y est plus. Relue
        # après la passe 1, qui vient peut-être d'en réancrer.
        # un SEARCH refusé rendait une boîte
        # vide, et la passe 2 passait alors TOUTE l'INBOX à « Traité ».
        if not search_ok:
            _logger.warning(
                "bf.email IMAP mirror (%s) : SEARCH refusé, rien n'est conclu "
                "sur les sorties", account.display_name)
            return sent_handled
        # seule la passe 1 redonne son UID à une
        # ligne dont le message a changé de numéro sans quitter la boîte
        # (UIDVALIDITY neuve). Tant qu'elle n'a pas tout lu, une ligne
        # au-delà du plafond paraîtrait sortie à tort — et le balayage
        # horaire archiverait alors le message pour de vrai. Les sorties
        # attendent la fin du remplissage.
        if not adoption_complete:
            _logger.info(
                "bf.email IMAP mirror (%s) : remplissage du registre en cours, "
                "sorties remises à la passe suivante", account.display_name)
            rows = Rows.browse()
        else:
            rows = Rows.search(anchored_scope)
        flipped_out = auto_handled = 0
        now = fields.Datetime.now()
        for row in rows:
            if str(row.imap_uid) in live_uids:
                continue
            # Une ligne confiée se traite dans Odoo. Que le
            # titulaire archive sa copie ne la sort pas de la boîte du
            # collègue. Elle reste dans `claimed` : son UID n'est pas à adopter.
            if row.user_id != account.user_id:
                continue
            vals = {"imap_in_inbox": False}
            flipped_out += 1
            if not row.is_handled:
                vals["is_handled"] = True
                vals["handled_at"] = now
                auto_handled += 1
            row.write(vals)
        # L'étoile des lignes encore en boîte, après les passes 1 et
        # 2 (une ligne réancrée porte son UID neuf). Lue sur `live_uids`
        # seulement : une ligne qui vient de sortir n'a plus d'UID ici.
        if flagged_uids is not None:
            # Ni l'étoile du titulaire sur une ligne confiée.
            en_boite = Rows.search(anchored_scope).filtered(
                lambda r: str(r.imap_uid) in live_uids
                and r.user_id == account.user_id)
            etoiles = en_boite._bf_suivi_depuis_serveur(
                {uid: uid in flagged_uids for uid in live_uids},
                lambda r: str(r.imap_uid))
        if flipped_out or returned or anchored or sent_handled or etoiles:
            _logger.info(
                "bf.email IMAP mirror (%s): %s sortie(s) dont %s "
                "auto-Traité, %s retour(s) en boîte, %s ancrage(s) posé(s), "
                "%s envoi(s) rangé(s) au serveur, %s étoile(s) recopiée(s)",
                account.display_name, flipped_out, auto_handled,
                returned, anchored, sent_handled, etoiles,
            )
        return auto_handled + sent_handled

    def _imap_mirror_sent(self, conn, account):
        """Traiter une copie « Sent » que son propriétaire a rangée.

        Une copie de nos envois entre en boîte comme un envoi fait depuis
        Odoo (voir `_inbox_domain`). Il fallait donc que la ranger au serveur
        — l'archiver ou la supprimer depuis Thunderbird — la traite, comme
        l'archivage d'un courriel reçu le fait depuis l'INBOX. La passe 2 ne
        regarde que l'INBOX : celle-ci regarde le dossier « Sent », et
        seulement s'il y a des copies non traitées à suivre, ce qui est rare
        et petit (une par fil encore ouvert).

        Un UID disparu n'est conclu qu'après une recherche par Message-ID dans
        le même dossier : si la boîte a changé d'``UIDVALIDITY``, la copie y
        est encore sous un autre numéro et on la réancre. Une réponse
        illisible au SEARCH du dossier, ou une connexion perdue, arrête la
        passe SANS rien traiter : une coupure réseau ne doit pas vider la
        boîte. Une recherche refusée pour UNE ligne (Message-ID que le serveur
        rejette) laisse cette ligne en l'état et passe à la suivante : sinon
        elle revenait en tête à chaque passage et figeait le suivi de tout le
        compte (11.54.1).

        Une copie traitée ici GARDE son emplacement : glissée ensuite dans
        l'INBOX au serveur, l'adoption du miroir la reconnaît à son UID et la
        remet en boîte (« vue sortie »). C'est « Remettre en boîte » qui
        l'oublie (voir `action_unhandle`), sans quoi cette passe la
        retraitait en cinq minutes (11.54.1).

        La connexion est celle du miroir ; le dossier sélectionné change, et
        c'est la dernière passe à l'utiliser.

        Rend le nombre de lignes passées à « Traité ».
        """
        Rows = self.sudo().with_context(active_test=False)
        rows = Rows.search([
            ("account_id", "=", account.id),
            ("source", "=", "imap"),
            ("imap_folder", "=ilike", bf_email_imap.SENT_FOLDER),
            ("is_handled", "=", False),
            ("imap_uid", "!=", False),
        ])
        if not rows:
            return 0
        handled = 0
        now = fields.Datetime.now()
        for folder in set(rows.mapped("imap_folder")):
            if not bf_email_imap.select_folder(conn, folder, readonly=True):
                continue
            try:
                status, data = conn.uid("SEARCH", None, "ALL")
            except Exception:
                _logger.warning("bf.email IMAP mirror (%s) : %s illisible",
                                account.display_name, folder, exc_info=True)
                return handled
            if status != "OK":
                return handled
            raw = data[0] if data and data[0] else b""
            if isinstance(raw, bytes):
                raw = raw.decode("ascii", errors="ignore")
            live = {x for x in raw.split() if x.isdigit()}
            for row in rows.filtered(lambda r: r.imap_folder == folder):
                if str(row.imap_uid) in live:
                    continue
                found = None
                if row.message_id_header:
                    try:
                        status, data = conn.uid(
                            "SEARCH", None, "HEADER", "Message-ID",
                            bf_email_imap.imap_reject_crlf(
                                row.message_id_header, "Message-ID"),
                        )
                    except (OSError, imaplib.IMAP4.abort):
                        _logger.warning(
                            "bf.email IMAP mirror (%s) : connexion perdue "
                            "dans %s", account.display_name, folder,
                            exc_info=True)
                        return handled
                    except Exception:
                        # BAD du serveur ou Message-ID refusé avant l'envoi :
                        # propre à cette ligne.
                        _logger.warning(
                            "bf.email IMAP mirror (%s) : recherche de #%s "
                            "refusée dans %s", account.display_name, row.id,
                            folder, exc_info=True)
                        continue
                    if status != "OK":
                        continue
                    raw = data[0] if data and data[0] else b""
                    if isinstance(raw, bytes):
                        raw = raw.decode("ascii", errors="ignore")
                    found = next((x for x in raw.split() if x.isdigit()), None)
                if found:
                    row.write({"imap_uid": found})
                    continue
                row.write({"is_handled": True, "handled_at": now})
                handled += 1
        return handled

    def _imap_mirror_adopt(self, conn, account, uids, uidvalidity=None):
        """Rend ``(retours, ancrages)`` ; voir `_imap_mirror_adopt_complet`.

        La signature à deux valeurs est gardée pour les appelants
        existants ; le miroir, lui, a besoin de savoir si tout a été lu.
        """
        returned, anchored, _complet = self._imap_mirror_adopt_complet(
            conn, account, uids, uidvalidity=uidvalidity)
        return returned, anchored

    def _imap_mirror_adopt_complet(self, conn, account, uids, uidvalidity=None):
        """Rattacher les UID de l'INBOX qu'aucune ligne ancrée ne revendique.

        Deux situations derrière un UID inconnu, et elles ne se traitent pas
        pareil :

        * **la ligne n'a aucun ancrage IMAP** (origine passerelle ou chatter,
          1228 + 758 lignes sur trente jours chez BF). On lui pose son
          repère, et rien d'autre. Surtout pas « Traité » : personne n'a rien
          archivé, le message est simplement là où il a toujours été. Une
          fois ancrée, elle suit le miroir comme les autres, et le balayage
          horaire peut enfin recopier son archivage quand il viendra.
        * **la ligne portait un ancrage et on l'avait vue SORTIE.** Le
          message est de retour dans l'INBOX : quelqu'un l'a désarchivé au
          webmail. On réancre, et on retire « Traité » — c'est la symétrie
          demandée. Un report en cours (``snoozed_until``) est respecté : le
          réveil a sa propre horloge, ce n'est pas au miroir de la devancer.

        ⚠️ Une ligne qui suit un autre compte n'est pas touchée, même si son
        Message-ID est bien là : son ``imap_uid`` décrit sa propre copie dans
        sa propre boîte. Voir la docstring de ``_imap_writeback_move``.

        Le Message-ID d'un UID déjà lu vient du registre
        (``bf.email.imap.index``), pas du serveur. Seuls les UID neufs sont
        lus, puis inscrits. Sans ``uidvalidity`` (serveur muet, faux serveur
        d'essai), rien n'est mémorisé et tout est relu, comme avant.

        Rend ``(retours, ancrages, complet)`` : ``complet`` est faux quand le
        plafond a laissé des UID neufs sans les lire (voir l'appelant).
        """
        Rows = self.sudo().with_context(active_test=False)
        Index = self.env["bf.email.imap.index"].sudo()
        complet = True
        returned = anchored = 0
        uids = [str(u) for u in uids]
        owner_id = account.user_id.id
        # Les jointures ci-dessous lisent `bf_email` en SQL : ce que l'ORM
        # tient encore en mémoire doit y être d'abord.
        self.env["bf.email"].flush_model(["message_id_header", "user_id"])
        if uidvalidity:
            connus = Index._bf_connus(account, uidvalidity, uids)
            mids = Index._bf_connus_avec_ligne(
                account, uidvalidity, uids, owner_id)
        else:
            connus, mids = set(), {}
        neufs = [u for u in uids if u not in connus]
        if uidvalidity:
            # Une boîte jamais lue se remplit par morceaux, les plus récents
            # d'abord : chaque passe reste courte et chaque morceau est
            # acquis au commit du cron, au lieu d'une première passe de
            # plusieurs minutes qui perd tout au moindre incident.
            plafond = self._bf_plafond_uid_neufs()
            if plafond and len(neufs) > plafond:
                _logger.info(
                    "bf.email IMAP mirror (%s) : %s UID neufs, %s lus cette "
                    "passe (les plus récents)", account.display_name,
                    len(neufs), plafond)
                neufs = sorted(neufs, key=int, reverse=True)[:plafond]
                complet = False
        lus = {}
        for start in range(0, len(neufs), 200):
            chunk = neufs[start:start + 200]
            try:
                headers = bf_email_imap.fetch_headers_bulk(conn, chunk)
            except Exception:
                _logger.warning(
                    "bf.email IMAP mirror (%s) : en-têtes illisibles pour "
                    "%s UID", account.display_name, len(chunk), exc_info=True,
                )
                continue
            for uid, (msg, _seen) in headers.items():
                lus[str(uid)] = str(msg.get("Message-ID", "")).strip()
        if uidvalidity and lus:
            Index._bf_inscrire(account, uidvalidity, lus)
        nouveaux = sorted({m for m in lus.values() if m})
        if nouveaux:
            self.env.cr.execute(
                """SELECT DISTINCT message_id_header FROM bf_email
                    WHERE user_id = %s AND message_id_header = ANY(%s)""",
                (owner_id, nouveaux),
            )
            avec_ligne = {row[0] for row in self.env.cr.fetchall()}
            mids.update({u: m for u, m in lus.items() if m in avec_ligne})
        candidats = sorted(mids, key=int)
        for start in range(0, len(candidats), 200):
            chunk = candidats[start:start + 200]
            by_mid = {}
            for uid in chunk:
                by_mid.setdefault(mids[uid], uid)
            if not by_mid:
                continue
            rows = Rows.search([
                ("message_id_header", "in", list(by_mid)),
                ("user_id", "=", account.user_id.id),
            ])
            # Les lignes qu'on ancre ici sans en-têtes (passerelle,
            # chatter) les reçoivent dans la même connexion, après la boucle.
            sans_entetes = {}
            for row in rows:
                uid = by_mid.get(row.message_id_header)
                if not uid:
                    continue
                if not row.raw_headers and not (
                        row.account_id and row.account_id.id != account.id):
                    sans_entetes[int(uid)] = row
                if row.account_id and row.account_id.id != account.id:
                    _logger.info(
                        "bf.email IMAP mirror (%s) : #%s trouvée ici mais "
                        "suit %s — ancrage laissé intact",
                        account.display_name, row.id,
                        row.account_id.display_name,
                    )
                    continue
                vals = {
                    "imap_uid": uid,
                    "imap_folder": "INBOX",
                    "imap_in_inbox": True,
                }
                if not row.account_id:
                    vals["account_id"] = account.id
                if not row.imap_uid:
                    row.write(vals)
                    anchored += 1
                    continue
                if row.imap_in_inbox and (
                        row.imap_folder or "").upper() == "INBOX":
                    # Même place, UID différent : la boîte a changé de
                    # UIDVALIDITY. On corrige le repère sans rien conclure.
                    row.write(vals)
                    continue
                if row.is_handled and not row.snoozed_until:
                    vals["is_handled"] = False
                    vals["handled_at"] = False
                    # Ramené dans l'INBOX au webmail, il n'est plus du
                    # bruit, comme par « Remettre en boîte ».
                    if row.noise_marked_at and not row.noise_reviewed_at:
                        vals["noise_marked_at"] = False
                    # 11.55.0 : sauvé de Junk ou de la corbeille au webmail,
                    # le message est de retour ; la ligne doit l'être aussi.
                    if not row.active or row.report_kind:
                        vals.update({"active": True, "report_kind": False,
                                     "reported_at": False})
                    returned += 1
                row.write(vals)
            if sans_entetes:
                self._bf_ecrire_entetes_imap(conn, sans_entetes, account)
        return returned, anchored, complet

    @api.model
    def _bf_plafond_uid_neufs(self):
        """UID neufs lus au plus par passe et par compte ; 0 = sans plafond."""
        brut = self.env["ir.config_parameter"].sudo().get_param(
            "bf_email.mirror_max_new_uids", "5000")
        try:
            return max(int(brut), 0)
        except (TypeError, ValueError):
            return 5000

    def _bf_ecrire_entetes_imap(self, conn, rows_by_uid, account):
        """Écrire ``raw_headers`` depuis le dossier SÉLECTIONNÉ.

        ``rows_by_uid`` : ``{uid (int): bf.email}``. Lecture seule
        (``BODY.PEEK``). Un UID ne vaut que dans son dossier : la ligne n'est
        écrite que si l'en-tête lu porte SON Message-ID. Ne lève jamais :
        une erreur ici ne doit pas faire tomber la passe du miroir.

        Rend ``(écrites, uids qui ne portaient pas le message)``.
        """
        written, misses = 0, set()
        uids = sorted(rows_by_uid)
        for start in range(0, len(uids), 200):
            chunk = uids[start:start + 200]
            try:
                fetched = bf_email_imap.fetch_full_headers_bulk(conn, chunk)
            except Exception:
                _logger.warning(
                    "bf.email (%s) : en-têtes complets illisibles pour %s UID",
                    account.display_name, len(chunk), exc_info=True)
                continue
            for uid in chunk:
                row = rows_by_uid[uid]
                if row.raw_headers:
                    # Déjà écrite (par un autre UID du même message) : la
                    # première copie gagne, jamais la suivante.
                    continue
                headers = bf_email_imap.headers_text_from_bytes(
                    fetched.get(uid) or b"")
                found = bf_email_imap.normalize_message_id(
                    bf_email_imap.header_from_text(headers, "Message-ID"))
                wanted = bf_email_imap.normalize_message_id(
                    row.message_id_header)
                if (not headers or not wanted or found != wanted
                        or not row._bf_expediteur_concorde(headers)):
                    misses.add(uid)
                    continue
                # L'objet se répare au passage (bf_email_entetes.py).
                if row._bf_poser_entetes(headers):
                    written += 1
        return written, misses

    @api.model
    def _cron_imap_writeback_sweep(self, dry_run=False):
        """Sens Odoo → IMAP : ce qui est traité ici doit sortir de l'INBOX là-bas.

        ``_cron_imap_reconcile`` couvre la capture (IMAP → Odoo) et
        ``_cron_imap_mirror`` recopie l'état du serveur vers les lignes
        (IMAP → Odoo lui aussi). Personne ne surveillait la direction
        inverse : une ligne marquée traitée par un chemin qui n'appelle pas
        ``action_archive`` — ou dont la recopie IMAP a échoué sur un incident
        réseau, un quota, un dossier absent — laisse le message dans l'INBOX
        pour de bon, sans aucune trace, parce que la recopie n'est jamais
        retentée.

        Le balayage part de la vérité du serveur : on lit les Message-ID
        réellement présents dans l'INBOX, on retrouve la ligne du
        propriétaire, et on rejoue ``_imap_writeback_archive`` sur celles qui
        sont traitées. Borné par la taille de l'INBOX, donc bon marché sur une
        boîte tenue à l'Inbox Zero. Idempotent.

        ``dry_run=True`` compte sans rien déplacer — c'est le rapport d'écart.
        Retourne ``{account_id: [bf.email ids]}``.
        """
        Account = self.env["bf.email.account"].sudo()
        accounts = Account.search([
            ("active", "=", True), ("writeback_archive", "=", True),
        ])
        gaps = {}
        for account in accounts:
            if not (account.host and account.login and account.password):
                continue
            try:
                conn = account._ouvrir_imap()
            except bf_email_imap.ImapConnectionError as exc:
                _logger.warning(
                    "bf.email writeback sweep (%s): %s",
                    account.display_name, exc,
                )
                continue
            live_ids = []
            try:
                if not bf_email_imap.select_folder(conn, "INBOX", readonly=True):
                    continue
                uids = bf_email_imap.search_uids_in_range(conn)
                for i in range(0, len(uids), 200):
                    headers = bf_email_imap.fetch_headers_bulk(conn, uids[i:i + 200])
                    for _uid, (msg, _seen) in headers.items():
                        mid = str(msg.get("Message-ID", "")).strip()
                        if mid:
                            live_ids.append(mid)
            except Exception:
                _logger.warning(
                    "bf.email writeback sweep (%s): lecture INBOX échouée",
                    account.display_name, exc_info=True,
                )
                continue
            finally:
                try:
                    conn.logout()
                except Exception:
                    pass

            if not live_ids:
                continue
            # active_test=False : les lignes désactivées sont précisément
            # celles que personne ne peut plus rattraper à la main.
            stale = self.sudo().with_context(active_test=False).search([
                ("message_id_header", "in", live_ids),
                ("user_id", "=", account.user_id.id),
                ("is_handled", "=", True),
            ])
            if not stale:
                continue
            # Une ligne née du chatter n'a pas d'account_id, et
            # ``_imap_writeback_archive`` saute tout ce qui n'en a pas. Or on
            # vient de constater que sa copie physique est bien dans l'INBOX
            # de ce compte : on l'y rattache, sinon le message est
            # définitivement hors de portée de la recopie.
            orphans = stale.filtered(lambda r: not r.account_id)
            if orphans and not dry_run:
                orphans.write({"account_id": account.id})
            gaps[account.id] = stale.ids
            _logger.info(
                "bf.email writeback sweep (%s): %s courriel(s) traité(s) "
                "encore dans l'INBOX%s",
                account.display_name, len(stale),
                " (simulation)" if dry_run else "",
            )
            if dry_run:
                continue
            try:
                # Dans la boîte OBSERVÉE, pas celle que porte la ligne : la
                # copie qu'on vient de voir est ici, et c'est elle qu'il
                # faut sortir de l'INBOX.
                stale._imap_writeback_where_rules_asked(account=account)
            except Exception:
                _logger.warning(
                    "bf.email writeback sweep (%s): recopie échouée",
                    account.display_name, exc_info=True,
                )
        return gaps

    @api.model
    def _sync_imap_folder(self, conn, folder, account):
        """Pull ``account.batch_size`` new UIDs from one folder, advance watermark.

        The watermark lives on the account row (``last_uid_inbox``,
        ``last_uid_sent``). Runs in the account owner's environment so
        created rows inherit user_id/company_id from env.
        """
        last_uid = account._get_watermark(folder)
        batch_size = account.batch_size or 100

        if not bf_email_imap.select_folder(conn, folder, readonly=True):
            _logger.info("bf.email IMAP: folder %r not selectable, skipping", folder)
            return

        if not last_uid and account._is_sent_folder(folder):
            # 🔴 Un filigrane d'envoyés à 0 sur un dossier plein
            # rejouerait toute l'histoire des envois, du plus vieux au plus
            # récent. Certains comptes Gmail, branchés avant l'amorce à leur
            # branchement, n'en ont jamais eu. On le pose à sept jours, comme `_semer_le_filigrane` pour
            # un compte neuf ; la réconciliation couvre ce qui est plus vieux.
            depuis = fields.Date.context_today(account) - timedelta(days=7)
            last_uid = account._filigrane_du_dossier(conn, folder, depuis)
            if last_uid is None:
                # Recherche refusée : ni « vide » ni « tout est vieux ». On
                # saute la passe plutôt que de deviner.
                _logger.warning(
                    "bf.email IMAP %s (%s): filigrane des envoyés non posé "
                    "(recherche refusée), passe sautée",
                    folder, account.display_name)
                return
            if last_uid:
                account.sudo()._set_watermark(folder, last_uid)
                _logger.info(
                    "bf.email IMAP %s (%s): filigrane des envoyés posé à %d",
                    folder, account.display_name, last_uid)

        uids = bf_email_imap.search_uids_above(conn, last_uid)
        if not uids:
            return
        uids = uids[:batch_size]

        created = 0
        skipped = 0
        latest_uid = int(last_uid) if last_uid else 0
        for uid in uids:
            raw = bf_email_imap.fetch_rfc822(conn, uid)
            if not raw:
                skipped += 1
                continue
            try:
                with self.env.cr.savepoint():
                    # Chemin automatique, donc gardé. Un Message-ID
                    # jamais vu et vieux de plus de `ingest_max_age_days` est
                    # retenu au lieu d'entrer seul dans la boîte.
                    if self.with_context(bf_email_ingest_guard=True)._ingest_rfc822(
                            raw, uid, folder, account):
                        created += 1
                    else:
                        skipped += 1
            except Exception:
                _logger.warning(
                    "bf.email IMAP: failed to ingest UID %s in %r",
                    uid, folder, exc_info=True,
                )
                skipped += 1
            latest_uid = max(latest_uid, uid)

        if latest_uid > (int(last_uid) if last_uid else 0):
            account.sudo()._set_watermark(folder, latest_uid)
        _logger.info(
            "bf.email IMAP %s (%s): %d created, %d skipped (UIDs %d-%d)",
            folder, account.display_name, created, skipped, uids[0], uids[-1],
        )

    @api.model
    def _ingest_rfc822(self, raw_bytes, uid, folder, account):
        """Parse one RFC 2822 message and create an orphan bf.email row.

        Returns ``True`` when a row was created, ``False`` when skipped
        (dedup on Message-ID, or unparseable). ``account`` is a
        ``bf.email.account`` row whose owner becomes the new row's user_id.
        """
        msg = bf_email_imap.parse_rfc822(raw_bytes)
        message_id = str(msg.get("Message-ID", "")).strip() or False
        if not message_id:
            _logger.info(
                "bf.email IMAP: UID %s in %r has no Message-ID, skipping",
                uid, folder,
            )
            return False

        existing = self.with_context(active_test=False).search([
            ("message_id_header", "=", message_id),
            ("user_id", "=", account.user_id.id),
        ], limit=1)
        # Confiée à un collègue, la ligne reste celle de ce compte.
        # Rien à créer ni à compléter : elle se traite dans Odoo.
        if not existing and self.sudo().with_context(active_test=False).search_count([
            ("message_id_header", "=", message_id),
            ("account_id", "=", account.id),
        ], limit=1):
            return False
        if existing:
            # Already represented (chatter, gateway, or earlier IMAP poll).
            # Backfill IMAP traceability on any source that lacks it — the
            # chatter cron may have created the row first via gateway
            # projection, and without a UID the writeback can't archive
            # the message server-side when the user clicks « Traiter ».
            #
            # ``account_id`` is part of that traceability, not an extra: both
            # ``action_archive`` and ``_imap_writeback_archive`` gate on it,
            # and so does ``_cron_imap_mirror``. A gateway row left without an
            # account is invisible to all three — the message stays in the
            # INBOX forever once the user marks the row « Traité ».
            backfill = {}
            if not existing.imap_uid:
                backfill.update({
                    "imap_uid": str(uid),
                    "imap_folder": folder,
                    "imap_in_inbox": (folder or "").upper() == "INBOX",
                })
            if not existing.account_id:
                backfill["account_id"] = account.id
            if not existing.raw_headers:
                # Le message vient d'être analysé, ses en-têtes sont
                # sous la main. Une ligne née de la passerelle ou du chatter
                # n'en a pas : ce rattrapage était le seul chemin qui pouvait
                # les lui donner, et il ne les écrivait pas. Seulement si la
                # copie livrée vient du même expéditeur.
                headers = bf_email_imap.headers_text(msg)
                if headers and existing._bf_expediteur_concorde(headers):
                    backfill["raw_headers"] = headers
            if not existing.raw_rfc822 and not existing.mail_message_id.sudo().body:
                # La copie interne d'Odoo n'a PAS de corps : envoi construit en
                # ``mail.mail`` direct, sans document (formulaire du site,
                # digest interne). Le texte ne vit que sur le ``mail.mail``, que
                # ``auto_delete`` supprime dès l'envoi réussi. Le message livré
                # est alors la seule copie durable — on la garde.
                backfill["raw_rfc822"] = bf_email_imap.attachment_to_b64(raw_bytes)
            if backfill:
                # La copie brute ne s'écrit plus par un appel
                # d'usager (garde de `write`) ; « Synchroniser maintenant »
                # tourne sous l'usager, hors des crons.
                existing.sudo().write(backfill)
            return False

        # Un vieux courriel jamais vu n'entre pas seul. Après la
        # déduplication (un Message-ID connu n'est jamais retenu) et avant
        # toute création, chatter compris. Le contexte n'est posé que par les
        # chemins automatiques ; un rattrapage voulu ne le pose pas.
        if self.env.context.get("bf_email_ingest_guard") and self.env[
                "bf.email.held"]._hold_if_old(
                    msg, raw_bytes, uid, folder, account, message_id):
            return False

        # Internal Odoo wins: if a mail.message with the same Message-ID
        # already exists (chatter or gateway projected previously), link
        # to it instead of creating an IMAP orphan.
        existing_msg = self.env["mail.message"].sudo().search([
            ("message_id", "=", message_id),
        ], limit=1)
        # 🔴 Un Message-ID se FORGE : il ne prouve pas qu'un courriel appartient
        # au fil du message qui porte le même. Le corps de la ligne se calcule
        # en superutilisateur, et le cron ingère sans requête HTTP, donc hors
        # de `_bf_garde_message_source`. Le
        # rattachement n'a lieu que si le PROPRIÉTAIRE de la boîte peut lire le
        # message, sous SES droits ; sinon le courriel se range comme un
        # courriel neuf, sans lien au fil. Aucune erreur : l'ingestion continue.
        if existing_msg and not self._bf_proprietaire_lit(existing_msg, account.user_id):
            _logger.info(
                "bf.email IMAP : Message-ID %s déjà porté par un message que "
                "l'usager %s ne peut pas lire ; rangé sans lien au fil.",
                message_id, account.user_id.id)
            existing_msg = self.env["mail.message"]
        if existing_msg:
            chatter_vals = self._prepare_email_vals(existing_msg)
            if chatter_vals:
                # Augment with IMAP traceability — folder/UID kept for audit.
                chatter_vals.update({
                    "imap_uid": str(uid),
                    "imap_folder": folder,
                    "user_id": account.user_id.id,
                    "account_id": account.id,
                    "company_id": (account.company_id or account.user_id.company_id).id,
                })
                # La copie livrée donne les en-têtes quand l'original
                # d'Odoo ne les a pas donnés, et seulement si elle vient du
                # même expéditeur.
                headers = bf_email_imap.headers_text(msg)
                if (headers and not chatter_vals.get("raw_headers")
                        and self.new({"email_from": chatter_vals.get(
                            "email_from")})._bf_expediteur_concorde(headers)):
                    chatter_vals["raw_headers"] = headers
                # 🔴 La même règle que dans `_prepare_imap_email_vals`, et
                # elle manquait ici. Ce chemin-ci sert quand Odoo porte déjà
                # le `mail.message` : la rangée naît alors `source='chatter'`,
                # et la deuxième branche de `_inbox_domain` fait entrer TOUTE
                # rangée de chatter dans la boîte, quel que soit le dossier
                # serveur. Mesuré le 2026-09-20 sur le rattrapage des
                # archives : 149 rangées sur 151 sont bien nées « Traité »,
                # et les 2 qui ont atterri dans la boîte du propriétaire sont
                # passées par ici — deux avis d'activité de juin.
                #
                # Un envoi fait DEPUIS ODOO par
                # un compte Gmail sort par smtp.gmail.com, et Gmail en range
                # une copie dans son dossier d'envois, même Message-ID. La
                # relève y passe maintenant aux cinq minutes, comme la
                # projection du chatter : garer la ligne ici ferait dépendre
                # le sort d'un envoi d'Odoo de l'ordre des deux crons. Elle
                # suit la règle du chatter, quel que soit le premier arrivé.
                if ((folder or "").upper() not in ("INBOX", "SENT")
                        and not account._is_sent_folder(folder)):
                    chatter_vals.update({
                        "is_handled": True,
                        "handled_at": fields.Datetime.now(),
                        "imap_in_inbox": False,
                    })
                if not existing_msg.body:
                    # « L'interne gagne » suppose que la copie d'Odoo porte le
                    # message. Elle ne le porte pas quand le ``mail.mail`` a été
                    # créé sans document : ``mail.message.body`` reste vide.
                    # Garder la copie brute plutôt que de jeter le seul
                    # exemplaire du texte. Volontairement CONDITIONNEL : stocker
                    # le RFC 2822 de toute rangée promue doublerait le stockage
                    # et déplacerait le régime de rétention des rangées-pointeur
                    # (voir bf_email_privacy, COR-BFMAIL-1 / COR-BFMAIL-2).
                    chatter_vals["raw_rfc822"] = bf_email_imap.attachment_to_b64(
                        raw_bytes
                    )
                ligne = self.with_context(
                    mail_create_nosubscribe=True,
                    tracking_disable=True,
                ).create(chatter_vals)
                if (not self.env.context.get("bf_email_rules_local_only")
                        and self._maybe_ingest_calendar_invite(msg, account, folder)):
                    ligne._bf_reponse_agenda_traitee()
                return True

        vals = self._prepare_imap_email_vals(msg, raw_bytes, uid, folder, account)
        if not vals:
            return False
        ligne = self.with_context(
            mail_create_nosubscribe=True,
            tracking_disable=True,
        ).create(vals)
        # Un vieux REQUEST ou CANCEL ajouté d'un lot retenu ne doit
        # pas réécrire ni annuler un événement d'aujourd'hui.
        if (not self.env.context.get("bf_email_rules_local_only")
                and self._maybe_ingest_calendar_invite(msg, account, folder)):
            ligne._bf_reponse_agenda_traitee()
        return True

    @api.model
    def _prepare_imap_email_vals(self, msg, raw_bytes, uid, folder, account):
        """Build a bf.email vals dict from a parsed RFC 2822 message."""
        message_id = str(msg.get("Message-ID", "")).strip() or False
        # `first_header` rend les lettres d'un en-tête 8 bits en
        # latin-1, là où `str(msg.get(...))` rend U+FFFD.
        subject = bf_email_imap.repair_mojibake(
            bf_email_imap.first_header(msg, "Subject"))
        email_from = bf_email_imap.first_header(msg, "From")
        email_to = bf_email_imap.first_header(msg, "To")
        email_cc = bf_email_imap.first_header(msg, "Cc")
        date_str = bf_email_imap.parse_date(msg.get("Date"))
        in_reply_to, thread_root = bf_email_imap.parse_thread_headers(msg)

        # Direction: Sent folder = out; otherwise inbound unless From is us.
        # Le dossier des envoyés par son attribut \Sent (Gmail :
        # « [Gmail]/Messages envoy&AOk-s »), pas par le seul nom « Sent ».
        if account._is_sent_folder(folder) or bf_email_imap.is_outbound_address(
            email_from, account.login
        ):
            direction = "out"
        else:
            direction = "in"

        # Resolve partner from the external party's address.
        external_addr = email_to if direction == "out" else email_from
        partner = self._resolve_partner_by_email(external_addr)
        author = self._resolve_partner_by_email(email_from)

        attachments = bf_email_imap.extract_attachments(msg)

        # La partie text/calendar se voit ICI et nulle part ailleurs : une fois
        # la ligne créée, `raw_headers` ne garde que le premier niveau. Même
        # raison d'être que `has_attachments`.
        #
        # ⚠️ On réutilise le détecteur d'`imip`, qui existait déjà pour décider
        # s'il vaut la peine d'analyser l'iCalendar. En écrire un deuxième,
        # c'était se donner deux définitions de « porte une invitation » et
        # attendre qu'elles divergent.
        try:
            has_calendar = imip.message_has_calendar_part(msg)
        except Exception:  # noqa: BLE001
            has_calendar = False

        # Extract raw headers for heuristic signals (List-Unsubscribe etc.).
        # Dépliés et décodés, une ligne par en-tête.
        raw_headers = bf_email_imap.headers_text(msg)

        # ⚠️ Un message capté dans un dossier de classement n'est pas du
        # travail en attente : son propriétaire l'a déjà rangé, souvent des
        # mois plus tôt. Depuis que la réconciliation relit les archives
        # (18.0.11.40.0), la première passe en remonte des dizaines d'un
        # coup ; les laisser « non traités » les ferait apparaître dans les
        # listes de suivi comme si la journée venait d'en hériter. INBOX et
        # Sent gardent leur comportement : l'un est du travail, l'autre est
        # traité par les règles comme avant.
        #
        # ⚠️ « Sent » est ici le NOM, exprès. Le dossier d'envoyés de Gmail porte un autre nom
        # (« [Gmail]/Messages envoy&AOk-s ») et n'est pas un rangement : un
        # envoi y garde son étiquette pour toujours, rien ne l'en sort, et le
        # miroir ne pourrait jamais le traiter. Ses copies naissent
        # donc « Traité », comme une archive, et la boîte de réception, le
        # téléphone et le miroir ne prennent que « Sent » par son nom.
        parked = (folder or "").upper() not in ("INBOX", "SENT")

        return {
            "is_handled": parked,
            "handled_at": fields.Datetime.now() if parked else False,
            "date": date_str or fields.Datetime.now(),
            "email_from": email_from,
            "email_to": email_to,
            "email_cc": email_cc,
            "subject": subject,
            "direction": direction,
            "source": "imap",
            "message_id_header": message_id,
            "in_reply_to": in_reply_to or False,
            "thread_root_id": thread_root or message_id,
            "mail_message_id": False,
            "res_model": False,
            "res_id": False,
            "record_name": "",
            "partner_id": partner.id if partner else False,
            "author_id": author.id if author else False,
            "has_attachments": bool(attachments),
            "attachment_count": len(attachments),
            "has_calendar_part": has_calendar,
            "company_id": (account.company_id or account.user_id.company_id).id,
            "user_id": account.user_id.id,
            "account_id": account.id,
            "imap_uid": str(uid),
            "imap_folder": folder,
            "imap_in_inbox": (folder or "").upper() == "INBOX",
            "raw_rfc822": bf_email_imap.attachment_to_b64(raw_bytes),
            "raw_headers": raw_headers,
        }

    @api.model
    def _resolve_partner_by_email(self, email_str):
        """Find a res.partner whose ``email`` matches the address, or False."""
        if not email_str:
            return self.env["res.partner"].browse()
        _name, bare = parseaddr(email_str)
        if not bare:
            return self.env["res.partner"].browse()
        bare = bare.strip()
        Partner = self.env["res.partner"].sudo()
        partner = Partner.search([("email", "=ilike", bare)], limit=1)
        if partner:
            return partner
        return Partner.search(
            [("email_normalized", "=", bare.lower())], limit=1
        )

    # ------------------------------------------------------------------
    # Inbound calendar invitations (iMIP) -> tentative calendar events
    # ------------------------------------------------------------------
    def _maybe_ingest_calendar_invite(self, msg, account, folder):
        """Auto-add a *tentative* calendar.event from an inbound invitation.

        Best-effort and fully guarded: any failure is logged and swallowed so
        IMAP ingestion is never interrupted. Gated by the
        ``bf_email.auto_add_calendar_invites`` config parameter (default on).

        Only inbound ``METHOD:REQUEST``/``CANCEL`` invitations addressed to the
        mailbox owner produce an event. Echoes of the owner's own events (they
        organized, then their provider mails the .ics back) are skipped, as are
        UIDs already present locally (reschedules update in place). The event
        carries ONLY the mailbox owner as attendee: the owner is also the
        organizer, so the Nextcloud CalDAV plugin has no EXTERNAL party to
        re-invite, yet the event stays visible in the owner's Odoo calendar
        (that view filters by attendee). ``show_as='free'`` keeps it
        non-blocking until the owner confirms.
        """
        # Vrai quand CHAQUE réponse d'invité (REPLY) du courriel est
        # portée à l'agenda, que ce soit par nous à l'instant ou déjà avant
        # (Nextcloud, une seconde boîte : c'était le cas des avis restés en
        # boîte sur une base réelle). L'appelant classe alors l'avis « Accepté :
        # … » traité : il n'a plus rien à demander. Un mot de l'invité le
        # garde en boîte (`COMMENT`, ou le corps d'une réponse Outlook).
        reponses = en_place = 0
        commentaire = False
        try:
            ICP = self.env["ir.config_parameter"].sudo()
            add_invites = ICP.get_param(
                "bf_email.auto_add_calendar_invites", "1"
            ).strip().lower() in ("1", "true", "yes")
            # A guest's answer to a meeting the owner organizes. Its own
            # switch: turning off the auto-added invitations must not also
            # stop the owner's calendar from learning who is coming.
            apply_replies = ICP.get_param(
                "bf_email.apply_calendar_replies", "1"
            ).strip().lower() in ("1", "true", "yes")
            if not (add_invites or apply_replies):
                return
            # Nos propres envois ne sont pas des invitations reçues,
            # quel que soit le nom du dossier des envoyés.
            if account._is_sent_folder(folder):
                return
            owner = account.user_id
            if not owner:
                return
            events = imip.parse_imip_events(msg)
            if not events:
                return

            self_addrs = self._get_self_addresses(owner)

            # Qui envoie ? Rien en aval ne le regardait, et tout ce qui suit
            # tourne sous sudo() sur l'agenda du propriétaire.
            sender = parseaddr(str(msg.get("From", "")))[1].strip().lower()
            CalendarEvent = self.env["calendar.event"].sudo().with_context(
                no_mail_to_attendees=True,
                mail_create_nosubscribe=True,
                mail_create_nolog=True,
                tracking_disable=True,
                dont_notify=True,
            )

            dmarc_failed = imip.dmarc_failed(msg)
            for ev in events:
                if ev["method"] == "REPLY":
                    # Un mot tapé par l'invité (`COMMENT`) se lit ;
                    # l'avis ne se range alors pas tout seul, même si un AUTRE
                    # événement du même courriel n'en porte pas.
                    commentaire = commentaire or bool((ev.get("comment") or "").strip())
                    reponses += 1
                    if apply_replies:
                        self._imip_apply_reply_safely(
                            ev, owner, sender, self_addrs,
                            dmarc_failed=dmarc_failed,
                            received_at=imip.received_at(msg),
                        )
                        if self._imip_reponse_en_place(
                                ev, owner, sender, self_addrs,
                                dmarc_failed=dmarc_failed):
                            en_place += 1
                    continue
                if ev["method"] in imip.COUNTER_METHODS:
                    # Même interrupteur que les réponses : une contre-
                    # proposition EST une réponse d'invité, qui propose en plus
                    # une heure.
                    if apply_replies:
                        self._imip_apply_counter_safely(
                            ev, owner, sender, self_addrs,
                            dmarc_failed=dmarc_failed,
                            received_at=imip.received_at(msg),
                        )
                    continue
                if not add_invites:
                    continue
                if ev["method"] not in imip.ACTIONABLE_METHODS:
                    continue

                # 🔴 Même règle que REPLY : un message dont notre serveur de
                # réception a noté l'échec DMARC n'agit pas sur l'agenda, ni
                # pour modifier, ni pour annuler, ni pour créer. Toutes les
                # gardes qui suivent reposent sur l'expéditeur (« l'expéditeur
                # EST l'organisateur »), et l'échec DMARC dit justement que ce
                # `From:` n'est pas prouvé. Créer resterait dangereux : un
                # événement neuf porte le même bouton « Rejoindre » et le même
                # lien poussé au téléphone qu'une modification, et il
                # estamperait un organisateur usurpé dans `x_imip_organizer`,
                # qui autoriserait ensuite les relances de ce même nom. REPLY
                # ne crée jamais rien et ignore tout message en échec DMARC ;
                # l'invitation reste lisible dans la boîte, d'où la personne
                # peut l'ajouter elle-même.
                if dmarc_failed:
                    _logger.info(
                        "bf_email iMIP: %s %s ignoré, échec DMARC pour %r",
                        ev["method"], ev.get("uid"), sender,
                    )
                    continue
                # Skip echoes of our own Odoo-originated events: the owner is
                # the organizer, so it already lives in their calendar.
                if ev["organizer"] and ev["organizer"] in self_addrs:
                    continue

                # The sender must BE the organizer. Without this the whole
                # method is a remote control over the owner's calendar: the
                # check above only skips a message that *claims* to come from
                # the owner, which an attacker simply does not claim.
                if not ev["organizer"] or ev["organizer"] != sender:
                    _logger.info(
                        "bf_email iMIP: %s ignoré — expéditeur %r != "
                        "organisateur %r", ev["method"], sender,
                        ev["organizer"],
                    )
                    continue

                # The owner must actually be invited — for CANCEL too. An
                # empty attendee list is not consent: it used to pass, which
                # let any sender inject events.
                if not (set(ev["attendees"]) & self_addrs):
                    _logger.info(
                        "bf_email iMIP: %s ignoré — le propriétaire ne figure "
                        "pas parmi les invités", ev["method"],
                    )
                    continue

                # Only events this path created. Matching x_nc_uid reached
                # every Nextcloud-synced event in the calendar, which is far
                # more than an inbound message has any business touching.
                uid = ev["uid"]
                existing = CalendarEvent.with_context(active_test=False).search(
                    [("x_imip_uid", "=", uid), ("user_id", "=", owner.id)],
                    limit=1,
                )

                # Sender == organizer of the INCOMING invitation is not
                # enough: anyone can declare themselves organizer of a UID
                # they merely know. Touching an existing event additionally
                # requires being the organizer who created it. Events from
                # before this field existed carry nothing to compare against,
                # so they are left alone rather than trusted.
                if existing and (
                    not existing.x_imip_organizer
                    or existing.x_imip_organizer != ev["organizer"]
                ):
                    _logger.info(
                        "bf_email iMIP: %s ignoré — %r n'est pas "
                        "l'organisateur de l'événement %s",
                        ev["method"], sender, existing.id,
                    )
                    continue

                if ev["method"] == "CANCEL":
                    # Archive, never unlink: a cancellation that turns out to
                    # be forged must be recoverable, and the owner keeps the
                    # trace of what was on the calendar.
                    if existing and existing.active:
                        existing.write({"active": False})
                    continue

                if existing:
                    existing.write(self._imip_update_vals(ev, existing))
                    cible = existing
                else:
                    cible = CalendarEvent.create(
                        self._imip_create_vals(ev, owner))
                self._imip_attach_ics(cible, msg, ev)
        except Exception:
            _logger.exception(
                "bf_email: calendar invite ingestion failed (non-fatal)"
            )
        return bool(reponses and en_place == reponses and not commentaire
                    and not imip.mot_tape_dans_le_corps(msg))

    # ------------------------------------------------------------------
    # Guests' answers (iMIP METHOD:REPLY) -> calendar.attendee.state
    # ------------------------------------------------------------------
    def _imip_apply_reply_safely(self, ev, owner, sender, self_addrs,
                                 dmarc_failed=False, received_at=None):
        """``_imip_apply_reply`` inside a savepoint: a failure here must not
        poison the transaction that is storing the email itself."""
        try:
            with self.env.cr.savepoint():
                return self._imip_apply_reply(
                    ev, owner, sender, self_addrs,
                    dmarc_failed=dmarc_failed, received_at=received_at,
                )
        except Exception:
            _logger.exception(
                "bf_email iMIP: réponse %s de %s non appliquée (non fatal)",
                ev.get("uid"), sender,
            )
            return self.env["calendar.attendee"]

    def _imip_apply_reply(self, ev, owner, sender, self_addrs,
                          dmarc_failed=False, received_at=None):
        """Write a guest's answer on their line of the meeting they answered.

        The answer to an invitation travels back as an email to the
        ORGANIZER. For a meeting the mailbox owner organizes, that email lands
        here and nowhere else: Nextcloud does not read this mailbox, and core
        Odoo only hears the links of its OWN invitation, which Gmail's
        Yes/No/Maybe buttons never click. Measured on a real mailbox: nearly
        half of the answers received over two months had never reached their
        meeting.

        Guards, all required:

        * the owner is the organizer of what is being answered;
        * the sender IS the guest whose answer is applied, and only their own
          PARTSTAT is read (a REPLY may list others; they speak for nobody);
        * the guest already has a line on the meeting: nothing is ever
          created, so an unknown address changes nothing;
        * the owner is a participant of the meeting found under that UID, and
          its organizer (``user_id``, or the owner of the synced calendar it
          lives in, since the Nextcloud pull creates events as uid 1);
        * the owner's OWN line is never changed by an inbound message;
        * the receiving server did not record a DMARC failure;
        * the meeting is not a booking: ``resource.booking.state`` is computed
          from the booker's answer, and a tenant may run an automation that
          emails the client when a booking becomes "confirmed". Bookings keep
          their own confirmation flow.

        Order: the last answer GIVEN wins, not the last one read. The guest's
        ``DTSTAMP`` (capped at the message's own date, and replaced by it when
        missing) is kept on the line; only a strictly newer answer replaces
        it. A tie is the same answer read twice (a second catch-up, a copy in
        a second mailbox): re-applying it would undo whatever changed the line
        in between. A line answered by another path (Odoo's own link, a manual
        edit) carries no stamp: an emailed answer beats it only when newer than
        the line's ``write_date``, which can only be LATER than that change.

        ⚠️ Not core's ``do_accept()`` / ``do_decline()``: they post under the
        public "Invitation" subtype, which notifies whoever follows it. The
        trace here is an internal note that notifies nobody.

        Returns the ``calendar.attendee`` records whose state changed.
        """
        Attendee = self.env["calendar.attendee"].sudo()
        organizer = ev.get("organizer") or ""
        if not organizer or organizer not in self_addrs:
            return Attendee
        if not sender or sender in self_addrs:
            return Attendee
        if dmarc_failed:
            _logger.info(
                "bf_email iMIP: REPLY %s ignoré, échec DMARC pour %r",
                ev.get("uid"), sender,
            )
            return Attendee
        answer = (ev.get("partstats") or {}).get(sender) or ""
        state = imip.REPLY_PARTSTATS.get(answer)
        if not state:
            _logger.info(
                "bf_email iMIP: REPLY %s ignoré, pas de réponse lisible de "
                "l'expéditeur %r", ev.get("uid"), sender,
            )
            return Attendee
        events = self._imip_reply_events(ev, owner)
        lines = events.attendee_ids.filtered(
            lambda a: (tools.email_normalize(a.email or "") or "") == sender
        )
        now = fields.Datetime.now()
        received = min(received_at, now) if received_at else now
        stamp = fields.Datetime.to_datetime(ev.get("dtstamp"))
        stamp = min(stamp, received) if stamp else received
        eligible = Attendee
        for line in lines:
            if line.bf_imip_reply_stamp:
                if stamp <= line.bf_imip_reply_stamp:
                    continue
            elif line.state != "needsAction":
                if line.write_date and stamp <= line.write_date:
                    continue
            eligible |= line
        if not eligible:
            return Attendee
        quiet = dict(
            tracking_disable=True,
            mail_notrack=True,
            no_mail_to_attendees=True,
            dont_notify=True,
        )
        # Stamp every eligible line, changed or not: an older answer read
        # later must lose even when this one changed nothing.
        eligible.with_context(**quiet).write({"bf_imip_reply_stamp": stamp})
        changed = eligible.filtered(lambda a: a.state != state)
        if not changed:
            return Attendee
        changed.with_context(**quiet).write({"state": state})
        self._imip_reply_note(changed, state, owner)
        return changed

    def _imip_reponse_en_place(self, ev, owner, sender, self_addrs,
                               dmarc_failed=False):
        """Vrai quand la ligne de l'invité porte DÉJÀ la réponse de ce REPLY.

        Sert à ranger l'avis « Accepté : … », pas à écrire : lecture
        seule. Les gardes sont celles de `_imip_apply_reply` (la boîte
        organise, l'expéditeur est l'invité, pas d'échec DMARC, une ligne
        existe), recopiées ici parce qu'elles décident de ce qu'on RANGE :
        un REPLY que nous n'aurions pas appliqué ne se range pas non plus.
        Toutes les lignes de l'invité visées (série, occurrences) doivent
        porter la réponse : une seule en retard garde l'avis.

        ⚠️ Une ligne qui porte une réponse PLUS RÉCENTE et différente n'est
        pas « en place » : l'avis reste, il dit autre chose que l'agenda.
        """
        try:
            if not sender or sender in self_addrs or dmarc_failed:
                return False
            answer = (ev.get("partstats") or {}).get(sender) or ""
            state = imip.REPLY_PARTSTATS.get(answer)
            if not state or state == "needsAction":
                return False
            # Une réservation (`bf_appointment`) n'a pas de ligne que
            # la réponse écrirait, et son ORGANIZER ne nous désigne pas (vide
            # ou l'adresse générale de l'entreprise) : c'est la fiche
            # qui dit qui organise. Voir `_imip_reponse_reservation`.
            if self._imip_reponse_reservation(ev, owner, sender, state):
                return True
            organizer = ev.get("organizer") or ""
            if not organizer or organizer not in self_addrs:
                return False
            lines = self._imip_reply_events(ev, owner).attendee_ids.filtered(
                lambda a: (tools.email_normalize(a.email or "") or "") == sender
            )
            return bool(lines) and all(line.state == state for line in lines)
        except Exception:
            _logger.warning(
                "bf_email iMIP: réponse %s de %s non vérifiée (avis gardé)",
                ev.get("uid"), sender, exc_info=True,
            )
            return False

    def _imip_reponse_reservation(self, ev, owner, sender, state):
        """Vrai pour un « Accepté » d'invité à un rendez-vous pris en ligne.

        Une réservation garde son propre circuit
        (`_imip_booking_owned`) : sa réponse ne s'écrit nulle part, et
        `_imip_reply_events` ne la trouve donc jamais. Son avis restait en
        boîte, à ranger à la main à chaque rendez-vous. Lecture seule, rien
        n'est écrit.

        Gardes, en plus de celles de l'appelant (l'expéditeur n'est pas nous
        et c'est SA réponse qui est lue, pas d'échec DMARC) :

        * l'UID est EXACTEMENT celui que cette instance pose sur la
          réservation (`_bf_ics_uid`, hôte compris) : un UID d'une autre
          instance au même numéro ne désigne pas nos réservations ;
        * la personne de la boîte organise : elle est la personne de la
          réservation (`user_id`), ou organise sa rencontre. Pas l'ORGANIZER
          du `.ics`, que la réponse laisse vide ou met à l'adresse générale ;
        * l'expéditeur est une personne de la réservation ou de sa
          rencontre. Une autre adresse (invitation transférée, client écrit
          d'une seconde boîte) est une nouvelle : l'avis reste ;
        * la réponse est « Accepté ». Un refus ou un « peut-être » demande
          un geste : l'avis reste.
        """
        if state != "accepted":
            return False
        match = re.match(r"^bf-appointment-(\d+)@", ev.get("uid") or "")
        if not match or "resource.booking" not in self.env:
            return False
        booking = self.env["resource.booking"].sudo().with_context(
            active_test=False).browse(int(match.group(1))).exists()
        if not booking or not hasattr(booking, "_bf_ics_uid"):
            return False
        if booking._bf_ics_uid() != ev.get("uid"):
            return False
        meeting = booking.meeting_id
        if not owner or not (
                booking.user_id == owner
                or (meeting and self._imip_organized_by(meeting, owner))):
            return False
        personnes = booking.partner_ids | booking.partner_id | meeting.partner_ids
        return sender in {
            tools.email_normalize(p.email or "") for p in personnes if p.email
        }

    def _bf_ranger_avis_de_reponse_en_place(self):
        """Range les avis de réponse déjà en boîte dont l'agenda porte la réponse.

        À la montée 18.0.11.87.0. La relève range désormais l'avis
        à son arrivée, mais ceux d'avant restent.
        Même lecture que la relève : la copie brute gardée sur la ligne.
        Rend le nombre d'avis rangés.
        """
        # Encore en boîte (définition unique), tous titulaires : la montée
        # tourne en superusager.
        lignes = self.sudo().search(self._inbox_domain() + [
            ("direction", "=", "in"),
            ("raw_rfc822", "!=", False),
            "|", ("has_calendar_part", "=", True), ("is_invitation", "=", True),
        ], order="date asc, id asc")
        ranges = self.sudo().browse()
        for row in lignes:
            # Garde à l'effet. Une ligne confiée se traite dans
            # Odoo par la personne qui l'a : l'agenda du titulaire ne la range pas.
            owner = row._bf_compte_du_proprietaire().user_id
            if not owner:
                continue
            try:
                raw = base64.b64decode(row.raw_rfc822)
                msg = email_mod.message_from_bytes(raw, policy=email.policy.default)
            except Exception:  # noqa: BLE001
                continue
            sender = parseaddr(str(msg.get("From", "")))[1].strip().lower()
            self_addrs = self._get_self_addresses(owner)
            dmarc_failed = imip.dmarc_failed(msg)
            reponses = [ev for ev in imip.parse_imip_events(msg)
                        if ev["method"] == "REPLY"]
            if not reponses:
                continue
            if any((ev.get("comment") or "").strip() for ev in reponses):
                continue
            if imip.mot_tape_dans_le_corps(msg):
                continue
            if all(self._imip_reponse_en_place(ev, owner, sender, self_addrs,
                                               dmarc_failed=dmarc_failed)
                   for ev in reponses):
                ranges |= row
        if ranges:
            ranges._bf_reponse_agenda_traitee()
        return len(ranges)

    # ------------------------------------------------------------------
    # « Nouvelle heure proposée » (iMIP COUNTER / DECLINECOUNTER)
    # ------------------------------------------------------------------
    def _imip_apply_counter_safely(self, ev, owner, sender, self_addrs,
                                   dmarc_failed=False, received_at=None):
        """``_imip_apply_counter`` dans un point de reprise : une proposition
        mal lue ne doit pas emporter l'enregistrement du courriel lui-même."""
        try:
            with self.env.cr.savepoint():
                if ev["method"] == "DECLINECOUNTER":
                    return self._imip_apply_declinecounter(
                        ev, owner, sender, self_addrs, dmarc_failed=dmarc_failed)
                return self._imip_apply_counter(
                    ev, owner, sender, self_addrs,
                    dmarc_failed=dmarc_failed, received_at=received_at,
                )
        except Exception:
            _logger.exception(
                "bf_email iMIP: %s %s de %s non appliqué (non fatal)",
                ev.get("method"), ev.get("uid"), sender,
            )
            return self.env["calendar.event"]

    def _imip_apply_counter(self, ev, owner, sender, self_addrs,
                            dmarc_failed=False, received_at=None):
        """Un invité propose une autre heure pour une rencontre de la boîte.

        Le bouton « Proposer un nouvel horaire » de
        Google envoie un vrai ``METHOD:COUNTER`` (UID de la série, scindée ou
        non, ``RECURRENCE-ID``, heure proposée, PARTSTAT de l'invité). Jusqu'ici,
        ils étaient jetés ici puis traités à la main.

        Les gardes sont celles de REPLY, et pour les mêmes raisons : la boîte
        organise, l'expéditeur est l'invité qui propose et a déjà sa ligne sur
        la rencontre, pas d'échec DMARC, pas de réservation. En plus :

        * UNE rencontre, et à venir. Une proposition sur une série entière
          (sans ``RECURRENCE-ID``) ne dit pas quelle occurrence déplacer : elle
          est notée, rien n'est posé ;
        * l'ordre : une proposition qui n'est pas plus récente que la dernière
          réponse de cet invité lue sur sa ligne est une relecture (deuxième
          collecte, rattrapage) et ne repose pas de plage déjà tranchée.

        La réponse (ACCEPTED, TENTATIVE…) qu'elle porte s'applique comme celle
        d'un REPLY. Puis la plage : ``_bf_hold_counter_received``, que pose
        ``bf_calendar_hold``. Lien MOU : ce module tourne aussi sans lui, et la
        proposition est alors notée au fil de la rencontre.

        ⚠️ Rien ne déplace la rencontre ici : la décision est à l'organisateur.
        """
        Event = self.env["calendar.event"]
        organizer = ev.get("organizer") or ""
        if not organizer or organizer not in self_addrs:
            return Event
        if not sender or sender in self_addrs:
            return Event
        if dmarc_failed:
            _logger.info(
                "bf_email iMIP: COUNTER %s ignoré, échec DMARC pour %r",
                ev.get("uid"), sender,
            )
            return Event
        events = self._imip_reply_events(ev, owner)
        lines = events.attendee_ids.filtered(
            lambda a: (tools.email_normalize(a.email or "") or "") == sender
        )
        events = lines.event_id
        if not events:
            _logger.info(
                "bf_email iMIP: COUNTER %s de %r : aucune rencontre de %s où "
                "l'expéditeur est invité", ev.get("uid"), sender, owner.login,
            )
            return Event
        if len(events) > 1:
            _logger.info(
                "bf_email iMIP: COUNTER %s de %r vise %s occurrences (pas de "
                "RECURRENCE-ID) : noté, aucune plage", ev.get("uid"), sender,
                len(events),
            )
            self._imip_counter_note(events.sorted("start")[:1], lines[:1].partner_id, ev)
            return Event
        event = events
        line = lines.filtered(lambda a: a.event_id == event)[:1]
        now = fields.Datetime.now()
        received = min(received_at, now) if received_at else now
        stamp = fields.Datetime.to_datetime(ev.get("dtstamp"))
        stamp = min(stamp, received) if stamp else received
        deja = line.bf_imip_reply_stamp
        if deja and stamp <= deja:
            _logger.info(
                "bf_email iMIP: COUNTER %s de %r déjà lu (estampe %s <= %s)",
                ev.get("uid"), sender, stamp, deja,
            )
            return Event
        if event.stop and event.stop < now:
            return Event
        # La réponse que porte la proposition, comme un REPLY. Elle estampe la
        # ligne, ce qui fait d'une relecture du même courriel un no-op.
        self._imip_apply_reply(
            ev, owner, sender, self_addrs,
            dmarc_failed=dmarc_failed, received_at=received_at,
        )
        if line.bf_imip_reply_stamp != stamp:
            line.sudo().with_context(
                tracking_disable=True, mail_notrack=True,
                no_mail_to_attendees=True, dont_notify=True,
            ).write({"bf_imip_reply_stamp": stamp})
        partner = line.partner_id
        if hasattr(event, "_bf_hold_counter_received"):
            return event.sudo()._bf_hold_counter_received(
                partner, ev.get("start"), ev.get("stop"),
                allday=ev.get("allday"), comment=ev.get("comment") or "",
                owner=owner, uid=ev.get("uid"),
                recurrence_id=ev.get("recurrence_id"),
            )
        self._imip_counter_note(event, partner, ev)
        return Event

    def _imip_counter_note(self, event, partner, ev):
        """La proposition, notée au fil quand aucune plage n'est posée."""
        if not event:
            return
        owner_lang = event.user_id.lang or self.env.lang
        env = self.with_context(lang=owner_lang).env
        body = env._(
            "%(name)s proposed another time: %(start)s - %(stop)s (UTC).",
            name=partner.name or partner.email or "",
            start=ev.get("start") or "", stop=ev.get("stop") or "",
        )
        if ev.get("comment"):
            body = "%s %s" % (body, ev["comment"])
        try:
            with self.env.cr.savepoint():
                event.sudo()._message_log(body=Markup.escape(body))
        except Exception:
            _logger.warning(
                "bf_email iMIP: note de proposition non postée sur %s",
                event.id, exc_info=True,
            )

    def _imip_apply_declinecounter(self, ev, owner, sender, self_addrs,
                                   dmarc_failed=False):
        """L'organisateur d'une invitation REÇUE refuse l'heure proposée.

        Gardes de la voie REQUEST/CANCEL : l'expéditeur EST l'organisateur, il
        est celui qui a créé l'événement chez nous (``x_imip_organizer``), et
        pas d'échec DMARC. La plage de l'heure proposée est libérée
        (``_bf_hold_counter_turned_down``, lien mou vers
        ``bf_calendar_hold``) ; rien d'autre ne bouge.
        """
        Event = self.env["calendar.event"]
        if dmarc_failed or not sender or sender in self_addrs:
            return Event
        if not ev.get("organizer") or ev["organizer"] != sender:
            return Event
        if not (set(ev.get("attendees") or []) & self_addrs):
            return Event
        CalendarEvent = self.env["calendar.event"].sudo()
        if "x_imip_uid" not in CalendarEvent._fields:
            return Event
        event = CalendarEvent.search(
            [("x_imip_uid", "=", ev["uid"]), ("user_id", "=", owner.id)], limit=1)
        if not event or event.x_imip_organizer != sender:
            return Event
        if hasattr(event, "_bf_hold_counter_turned_down"):
            return event._bf_hold_counter_turned_down(
                ev.get("comment") or "", stamp=ev.get("dtstamp"))
        return Event

    def _imip_reply_events(self, ev, owner):
        """The meetings a REPLY speaks for, among the owner's.

        Looked up by the UIDs Odoo itself sends out: ``x_nc_uid`` (the
        CalDAV identity, which ``bf_calendar_invite`` also reuses) and
        ``bf_ics_uid`` (the identity ``bf_calendar_invite`` mints). Both links
        are soft: this module runs on tenants that have neither.

        * A ``RECURRENCE-ID`` names one occurrence: that one only.
        * Otherwise, on a series, the answer covers the occurrences still to
          end when the guest answered (and, for a series Google split on its
          side, those from the split onward). A past occurrence the guest
          attended is not rewritten by a later "no".
        """
        Event = self.env["calendar.event"].sudo()
        uid_fields = [f for f in ("x_nc_uid", "bf_ics_uid") if f in Event._fields]
        me = owner.partner_id
        if not uid_fields or not me or not ev.get("uid"):
            return Event
        uids = [ev["uid"]]
        original, split_start = imip.google_source_uid(ev["uid"])
        if original:
            uids.append(original)
        domain = expression.OR([[(f, "in", uids)] for f in uid_fields])
        occurrences = Event
        for event in Event.search(domain):
            if not self._imip_organized_by(event, owner):
                continue
            # Widen to the series ONLY from its base event. A moved occurrence
            # that bf_calendar_invite sent under its OWN UID (no original slot
            # recorded, so no RECURRENCE-ID) is found as itself: answering it
            # must not answer every other week (adversarial review).
            recurrence = event.recurrence_id
            if recurrence and recurrence.base_event_id == event:
                occurrences |= recurrence.calendar_event_ids
            else:
                occurrences |= event
        occurrences = occurrences.filtered(
            lambda e: me in e.partner_ids and not self._imip_booking_owned(e)
        )

        rid = ev.get("recurrence_id")
        if rid:
            return occurrences.filtered(
                lambda e: rid in self._imip_occurrence_keys(e)
            )
        if not any(e.recurrence_id for e in occurrences):
            return occurrences
        stamp = fields.Datetime.to_datetime(ev.get("dtstamp")) or fields.Datetime.now()
        occurrences = occurrences.filtered(lambda e: e.stop and e.stop >= stamp)
        if split_start:
            split = fields.Datetime.to_datetime(split_start)
            occurrences = occurrences.filtered(lambda e: e.start >= split)
        return occurrences

    @staticmethod
    def _imip_organized_by(event, owner):
        """Does ``owner`` organize ``event``? ``user_id`` alone is not enough:
        the Nextcloud pull creates events as uid 1, so an event of the owner's
        synced calendar is theirs when that calendar's owner is them."""
        if event.user_id == owner:
            return True
        if "x_nc_calendar_id" not in event._fields:
            return False
        config = event.x_nc_calendar_id
        return bool(
            config
            and "calendar_owner_id" in config._fields
            and config.calendar_owner_id == owner
        )

    @staticmethod
    def _imip_booking_owned(event):
        """Is this meeting a booking, whose attendees Odoo's booking flow owns?

        Same predicate as the Nextcloud sync when it exists, so the two ends
        never drift apart; a soft check on ``resource_booking_ids`` otherwise.
        """
        if hasattr(event, "_bf_odoo_owns_attendees"):
            return event._bf_odoo_owns_attendees()
        return bool(
            "resource_booking_ids" in event._fields and event.resource_booking_ids
        )

    @staticmethod
    def _imip_occurrence_keys(event):
        """The values a ``RECURRENCE-ID`` may carry for ``event``: its slot,
        and the slot it was moved from when ``bf_calendar_invite`` kept it."""
        keys = set()
        if event.allday and event.start_date:
            keys.add(fields.Date.to_string(event.start_date))
        elif event.start:
            keys.add(fields.Datetime.to_string(event.start))
        moved = event["bf_ics_recurrence_id"] if "bf_ics_recurrence_id" in event._fields else False
        if moved:
            keys.add(fields.Datetime.to_string(moved))
        return keys

    def _imip_reply_note(self, attendees, state, owner):
        """One log line per guest, on the first meeting answered.

        ``_message_log`` and not ``message_post``: a log notifies nobody by
        construction, accepts an author without an address, and is a
        ``notification``, not a ``comment``. That last point is measured, not
        cosmetic: ``bf_gamification``, when installed, credits XP to the author
        of every ``comment`` who has a user account, and a client with a portal
        account would have levelled up and earned a badge for the notes a
        catch-up writes in their name (measured on a dry run).

        Accessory: the answer is already written. A line that cannot be
        logged is reported, never allowed to undo it.
        """
        env = self.with_context(lang=owner.lang or self.env.lang).env
        labels = dict(
            env["calendar.attendee"]._fields["state"]._description_selection(env)
        )
        for partner in attendees.partner_id:
            lines = attendees.filtered(lambda a: a.partner_id == partner)
            event = lines.event_id.sorted("start")[:1]
            if not event:
                continue
            body = env._(
                "%(name)s answered \"%(answer)s\" to the invitation, by email.",
                name=partner.name or lines[:1].email or "",
                answer=labels.get(state, state),
            )
            if len(lines) > 1:
                body = "%s %s" % (
                    body, env._("(%(count)s occurrences)", count=len(lines)),
                )
            try:
                with self.env.cr.savepoint():
                    event._message_log(
                        body=Markup.escape(body),
                        author_id=partner.id,
                    )
            except Exception:
                _logger.warning(
                    "bf_email iMIP: note de réponse non postée sur %s",
                    event.id, exc_info=True,
                )

    def _imip_replay_replies(self, since=None):
        """Apply the answers already received, oldest first.

        For the catch-up of a mailbox that received REPLYs before this path
        existed. Reads the raw message kept on each row; a row whose raw copy
        is gone is skipped. Returns one dict per attendee line changed.
        """
        domain = [
            ("direction", "=", "in"),
            ("raw_rfc822", "!=", False),
            "|", ("has_calendar_part", "=", True), ("is_invitation", "=", True),
        ]
        if since:
            domain.append(("date", ">=", since))
        report = []
        for row in self.sudo().with_context(active_test=False).search(
            domain, order="date asc, id asc"
        ):
            # Garde à l'effet, comme le rangement des avis. Une
            # ligne confiée n'agit pas sur l'agenda au nom du titulaire. La
            # relève, elle, applique la réponse à l'arrivée (le courriel était
            # adressé au titulaire), même si les règles viennent de confier la
            # ligne ; seul le rangement de l'avis en tient compte.
            owner = row._bf_compte_du_proprietaire().user_id
            if not owner:
                continue
            try:
                raw = base64.b64decode(row.raw_rfc822)
                msg = email_mod.message_from_bytes(raw, policy=email.policy.default)
            except Exception:  # noqa: BLE001
                continue
            sender = parseaddr(str(msg.get("From", "")))[1].strip().lower()
            self_addrs = self._get_self_addresses(owner)
            dmarc_failed = imip.dmarc_failed(msg)
            for ev in imip.parse_imip_events(msg):
                if ev["method"] != "REPLY":
                    continue
                changed = self._imip_apply_reply_safely(
                    ev, owner, sender, self_addrs,
                    dmarc_failed=dmarc_failed,
                    # Its own date, capped at when WE ingested it: stable from
                    # one catch-up to the next, whatever the guest's clock said.
                    received_at=min(d for d in (row.date, row.create_date) if d),
                )
                for line in changed:
                    report.append({
                        "bf_email": row.id,
                        "event": line.event_id.id,
                        "attendee": line.id,
                        "email": sender,
                        "state": line.state,
                    })
        return report

    def _imip_create_vals(self, ev, owner):
        """Build calendar.event vals for a freshly received invitation."""
        Event = self.env["calendar.event"]
        vals = {
            "name": self._imip_event_name(ev),
            "start": ev["start"],
            "stop": ev["stop"],
            "allday": ev["allday"],
            "location": ev["location"] or "",
            "description": self._imip_description(ev),
            # Routes to the owner's default Nextcloud calendar via
            # calendar_nextcloud_sync's create() (organizer-based routing).
            "user_id": owner.id,
            "partner_ids": [(6, 0, self._imip_partner_ids(ev, owner))],
            # Tentative == non-blocking until the owner confirms.
            "show_as": "free",
            "x_imip_uid": ev["uid"],
            "x_imip_organizer": ev["organizer"],
        }
        lien = (ev.get("conference") or "").strip()
        if lien and "videocall_location" in Event._fields:
            vals["videocall_location"] = lien
        # Lien mou vers bf_calendar_invite, et la CLÉ doit être
        # PRÉSENTE : son `create()` estampe « confirmée » tout événement neuf
        # qui n'arme pas le rappel de confirmation. Sans cette ligne,
        # l'invitation naissait confirmée au champ et provisoire au titre —
        # la plupart des événements d'une base réelle se
        # contredisaient ainsi.
        if "bf_event_status" in Event._fields:
            vals["bf_event_status"] = "tentative"
        return vals

    def _imip_update_vals(self, ev, event=None):
        """Vals for an updated invitation (reschedule / edited details).

        ⚠️ La description n'est réécrite que si elle est encore la NÔTRE. Une
        relance de l'organisateur rafraîchit volontiers la liste des invités et
        le lien de visio, mais si l'usager a écrit ses propres notes dans le
        corps, elles ne sont pas à l'organisateur de les effacer. La marque se
        cherche en texte, pas en HTML : la description traverse l'assainisseur
        et la lecture CalDAV, qui en retouchent les balises.
        """
        vals = {
            "name": self._imip_event_name(ev),
            "start": ev["start"],
            "stop": ev["stop"],
            "allday": ev["allday"],
            "location": ev["location"] or "",
            "active": True,
        }
        if event is None or self._imip_description_est_la_notre(event.description):
            vals["description"] = self._imip_description(ev)
        if "videocall_location" in self.env["calendar.event"]._fields:
            # 🔴 Écrit MÊME VIDE, exactement comme `location` juste au-dessus :
            # une relance qui ne porte plus de lien doit effacer celui d'avant.
            # Sinon le bouton « Rejoindre » garde l'adresse d'une salle
            # fermée, et c'est le pire des deux états — un lien périmé se
            # clique, un lien absent se demande.
            vals["videocall_location"] = (ev.get("conference") or "").strip()
        return vals

    @api.model
    def _imip_description_est_la_notre(self, description):
        """La description porte-t-elle encore la marque qu'on y met ?

        Vide compte comme la nôtre : il n'y a rien à préserver.

        🔴 Cherchée au NOYAU (`IMIP_MARQUE_NOYAU`), parce que l'historique
        est au masculin : « Ajouté automatiquement… » posé par le code
        d'avant ce lot contre « Ajoutée… » posé par celui-ci. Comparer la
        marque entière rendait FAUX sur toutes les descriptions déjà en base, donc
        une relance de l'organisateur n'y aurait jamais rien rafraîchi, pour
        toujours. Le noyau est la plus longue sous-chaîne que les deux formes
        partagent.
        """
        if not description:
            return True
        return IMIP_MARQUE_NOYAU in str(description)

    def _imip_partner_ids(self, ev, owner):
        """Le propriétaire, et personne d'autre.

        🔴 Choix assumé : AUCUN invité d'une invitation
        reçue ne devient participant, même quand il a déjà une fiche et même
        quand il n'a aucun compte chez nous. Ce choix-là ferme d'un coup les
        cinq chemins repérés — le bouton
        « Envoyer un courriel aux participants », le POKE, les alarmes de type
        courriel, la pré-sélection du composeur, et la lecture par la règle du
        portail — au lieu de les garder ouverts derrière des gardes.

        Le propriétaire reste inscrit, et il doit l'être : la vue agenda
        d'Odoo filtre par participant, donc un événement sans lui
        n'apparaîtrait dans l'agenda de personne.

        La liste des invités, elle, ne disparaît pas : elle vit dans la
        DESCRIPTION, avec la réponse de chacun (`_imip_description`), et dans
        le `.ics` gardé en pièce jointe. C'est de la lecture, pas une
        adresse à qui quelque chose peut partir.

        ⚠️ Les deux gardes d'envoi restent en place — celle de
        `calendar.attendee._send_mail_to_attendees` ici, celles de
        `_bf_notice_recipients` et du rappel de confirmation dans
        bf_calendar_invite. Elles ne protègent plus l'ingestion, qui n'inscrit
        plus personne : elles protègent le cas où le propriétaire ajoute un invité À
        LA MAIN sur l'une de ces rencontres, et c'est pour ça qu'elles ne
        partent pas avec l'appariement.
        """
        return [owner.partner_id.id] if owner.partner_id else []

    @staticmethod
    def _imip_event_name(ev):
        """Le titre de l'invitation, tel que l'organisateur l'a écrit.

        🔴 Rendait « [Tentatif] <titre> » jusqu'ici, et c'était le défaut :
        la marque vivait dans le seul champ que tout le monde lit, et
        la lever demandait d'éditer le titre à la main. C'était un geste à
        la main, et répété. Le provisoire se dit
        maintenant par `bf_event_status`, qui se renverse d'un clic dans la
        bulle du calendrier et voyage dans le `.ics` (`STATUS:TENTATIVE`).
        """
        return (ev.get("summary") or "").strip() or "(sans titre)"

    @api.model
    def _imip_partstat_libelles(self):
        """RFC 5545 §3.2.12 PARTSTAT -> ce qu'on en dit à l'écran.

        🔴 Une MÉTHODE, et pas le dictionnaire de module qu'était
        `imip.PARTSTAT_LIBELLES` : un `_()` évalué à l'import fige la langue du
        premier processus qui charge le fichier, pour tout le monde et pour
        toujours. Les libellés se construisent donc à l'appel, dans la langue
        de l'environnement qui écrit la description.

        ⚠️ Source anglaise, français au catalogue (`i18n/fr.po`,
        `i18n/fr_CA.po`) : sans ça, une base qui n'a
        pas de français lisait une description en français.
        """
        return {
            "ACCEPTED": _("has accepted"),
            "DECLINED": _("has declined"),
            "TENTATIVE": _("maybe"),
            "NEEDS-ACTION": _("no reply"),
            "DELEGATED": _("has delegated"),
        }

    @api.model
    def _imip_nom_d_invite(self, invite):
        """Comment on NOMME un invité, sans jamais écrire son adresse.

        🔴 Choix assumé : la description nomme les
        invités, elle ne donne pas leur adresse. Des liens de partage au
        niveau « détails » servent déjà cette description — un client de
        courriel, un abonnement Nextcloud, un agenda partagé — et s'ouvrent avec leur
        seule adresse. Les adresses complètes restent dans le `.ics` joint, que
        le portail refuse.

        Faute de `CN`, l'invité est nommé par son DOMAINE (« un invité chez
        exemple.com ») : ça dit au propriétaire d'où vient la personne sans
        livrer de quoi lui écrire.

        ⚠️ Un `CN` qui contient un « @ » est traité comme absent. Beaucoup de
        clients écrivent `CN=alex@exemple.test` quand ils n'ont pas de nom,
        et le prendre au mot aurait reversé l'adresse par la porte du nom.
        """
        nom = (invite.get("cn") or "").strip()
        if nom and "@" not in nom:
            return nom
        adresse = (invite.get("email") or "").strip()
        domaine = adresse.rsplit("@", 1)[-1].strip().lower() if "@" in adresse else ""
        if domaine:
            return _("a guest at %s", domaine)
        return _("a guest")

    @api.model
    def _imip_description(self, ev):
        """Le corps de l'événement : ce que le `.ics` disait, lisible.

        🔴 En HTML, et c'est la moitié du défaut : le champ EST du HTML, et le
        texte plat qu'on y mettait était enveloppé dans UN SEUL `<p>` par
        l'assainisseur. Les sauts de ligne tombaient au rendu, donc la note,
        l'organisateur et le lien de visio se collaient en un paragraphe —
        constaté sur une invitation réelle.

        🔴 Les invités sont NOMMÉS, jamais adressés (`_imip_nom_d_invite`).
        L'organisateur, lui, garde nom ET adresse : c'est le vis-à-vis de la
        rencontre, et c'est par là qu'on lui répond.

        ⚠️ Le texte de l'organisateur est rendu tel qu'il l'a écrit, et il
        peut lui-même nommer ou adresser qui il veut : ce n'est pas à nous de
        le censurer, et il était déjà servi ainsi avant ce lot.

        Il est déséchappé puis réchappé : Google livre son `DESCRIPTION` avec
        des `&nbsp;` et des `&amp;` en clair, qu'un échappement seul
        afficherait tels quels.

        ⚠️ Tous les textes passent par `_()` À L'APPEL, sauf `IMIP_MARQUE`,
        dont le commentaire dit pourquoi.
        """
        esc = html.escape
        note = esc(_("Tentative until you confirm it."))
        parts = [f"<p><i>{IMIP_MARQUE}. {note}</i></p>"]
        orga = (ev.get("organizer") or "").strip()
        if orga:
            cn = (ev.get("organizer_cn") or "").strip()
            libelle = f"{cn} <{orga}>" if cn and cn.lower() != orga else orga
            parts.append(
                f"<p><b>{esc(_('Organizer:'))}</b> {esc(libelle)}</p>")
        invites = [inv for inv in (ev.get("invites") or []) if inv.get("email")]
        if invites:
            libelles = self._imip_partstat_libelles()
            lignes = []
            for invite in invites:
                reponse = libelles.get(invite.get("partstat") or "")
                suffixe = f" — {esc(reponse)}" if reponse else ""
                lignes.append(f"• {esc(self._imip_nom_d_invite(invite))}{suffixe}")
            # ⚠️ Des lignes séparées par <br/>, et NON une <ul> : le téléphone
            # ne lit pas ce HTML, il lit la version aplatie par
            # `html2plaintext` que sert `bf_dav_server`, et cette fonction
            # colle TOUS les <li> sur une seule ligne. Constaté :
            # « Propriétaire <p@x.test> — sans réponse Connue <c@x.test> — a
            # accepté », en un seul paragraphe.
            titre = esc(_("Participants (%s):", len(invites)))
            parts.append(
                f"<p><b>{titre}</b><br/>{'<br/>'.join(lignes)}</p>")
        lien = (ev.get("conference") or "").strip()
        if lien:
            parts.append(
                f'<p><b>{esc(_("Video conference:"))}</b> '
                f'<a href="{esc(lien, quote=True)}">{esc(lien)}</a></p>')
        texte = (ev.get("description") or "").strip()
        if texte:
            corps = esc(html.unescape(texte)).replace("\n", "<br/>")
            parts.append(f"<p>{corps}</p>")
        return "".join(parts)

    # Plafonds des pièces jointes d'invitation. ⚠️ Le `.ics` vient d'un
    # inconnu, et l'ingestion le garde à CHAQUE révision reçue : sans borne,
    # un organisateur qui déplace sa rencontre cinquante fois — ou qui envoie
    # un fichier de dix mégaoctets — écrit autant de fois dans notre magasin
    # de fichiers, sans qu'aucun écran ne le montre.
    #
    # Les deux valeurs sont des bornes, pas une mesure : les bases d'épreuve
    # n'ont pas les messages bruts d'une base réelle (une copie allégée les
    # laisse tomber), donc le vrai maximum reçu n'a pas pu être relu ici. Un
    # demi-mégaoctet et dix pièces sont deux ordres de grandeur au-dessus de
    # tout ce que l'ingestion a produit jusqu'ici, et le journal dit quand une
    # invitation les touche : c'est ce qui rendra la borne mesurable.
    IMIP_ICS_MAX_OCTETS = 512 * 1024
    IMIP_ICS_MAX_PIECES = 10

    def _imip_attach_ics(self, event, msg, ev):
        """Le `.ics` reçu, gardé en pièce sur l'événement.

        Une pièce par révision reçue, nommée par le DTSTAMP : la collecte
        rejoue un dossier IMAP de temps en temps, et une relivraison du même
        message ne doit pas empiler vingt copies du même fichier.

        🔴 Et la partie attachée est celle qui porte VRAIMENT l'UID analysé.
        Un message qui porte deux parties calendrier — deux invitations dans
        le même courriel, ou un `REQUEST` suivi de son annulation — voyait son
        second événement recevoir le fichier du premier
        (`calendar_payload_for_uid`).

        Deux plafonds, parce que la source est un inconnu : la taille du
        fichier et le nombre de pièces déjà gardées sur l'événement. Au-delà,
        on n'attache pas et on l'écrit au journal — un `.ics` manquant se
        voit, un magasin de fichiers qui gonfle en silence non.
        """
        if not event:
            return
        texte = imip.calendar_payload_for_uid(msg, ev.get("uid"))
        if not texte:
            _logger.info(
                "bf_email iMIP: aucune partie calendrier ne porte l'UID %s; "
                "rien n'est attaché à l'événement %s.",
                ev.get("uid"), event.id,
            )
            return
        octets = texte.encode("utf-8", "replace")
        if len(octets) > self.IMIP_ICS_MAX_OCTETS:
            _logger.warning(
                "bf_email iMIP: le .ics de l'invitation %s pèse %s octets "
                "(plafond %s); il n'est pas gardé en pièce.",
                ev.get("uid"), len(octets), self.IMIP_ICS_MAX_OCTETS,
            )
            return
        stamp = re.sub(r"[^0-9]", "", str(ev.get("dtstamp") or ""))
        nom = f"invitation-{stamp or 'sans-date'}.ics"
        Attachment = self.env["ir.attachment"].sudo()
        base = [
            ("res_model", "=", "calendar.event"),
            ("res_id", "=", event.id),
        ]
        if Attachment.search_count(base + [("name", "=", nom)]):
            return
        deja = Attachment.search_count(base + [("mimetype", "=", "text/calendar")])
        if deja >= self.IMIP_ICS_MAX_PIECES:
            _logger.warning(
                "bf_email iMIP: l'événement %s porte déjà %s invitations en "
                "pièce (plafond %s); %s n'est pas gardé.",
                event.id, deja, self.IMIP_ICS_MAX_PIECES, nom,
            )
            return
        Attachment.create({
            "name": nom,
            "res_model": "calendar.event",
            "res_id": event.id,
            "mimetype": "text/calendar",
            "datas": base64.b64encode(octets),
        })

    # ------------------------------------------------------------------
    # Manual sync trigger
    # ------------------------------------------------------------------
    @api.model
    def action_sync_now(self):
        """Run the sync cron immediately and show a notification with results.

        Iterates until no new messages remain (or a safety cap is reached),
        so a single click covers any backlog that exceeds the batch size.
        """
        before = (_read_watermark(self.env, "bf_email.last_sync_date")
                  or "2000-01-01 00:00:00")
        before_count = self.search_count([])

        max_iterations = 50
        for _tour in range(max_iterations):
            last_before = (_read_watermark(self.env, "bf_email.last_sync_date")
                           or "2000-01-01 00:00:00")
            self._cron_sync_emails()
            last_after = (_read_watermark(self.env, "bf_email.last_sync_date")
                          or "2000-01-01 00:00:00")
            if last_after == last_before:
                break

        try:
            self._sync_own_accounts()
        except Exception:
            _logger.exception("bf.email action_sync_now: IMAP pull failed")
        # Après l'ingestion : ce qui vient d'entrer est déjà ancré, et ce qui
        # a été rangé hors d'Odoo (Thunderbird, webmail) passe « Traité ».
        handled = self._mirror_own_accounts()

        after_count = self.search_count([])
        created = after_count - before_count
        after = _read_watermark(self.env, "bf_email.last_sync_date") or before
        message = _("%s new email(s) imported.", created) + "\n"
        if handled:
            message += _("%s email(s) filed outside Odoo, marked Handled.",
                         handled) + "\n"
        message += _("Last message processed: %s", after)

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Synchronization complete"),
                "message": message,
                "type": "success" if (created or handled) else "info",
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }

    def get_preview_attachments(self):
        """Attachments for the list reading pane, as [{id, name, size}].

        IMAP rows carry their own ir.attachment (res_model='bf.email');
        chatter/gateway rows reuse the mail.message's attachments. Plain
        env (no sudo): whatever the user can't read is simply omitted.
        """
        self.ensure_one()
        atts = self.env["ir.attachment"].search([
            ("res_model", "=", self._name),
            ("res_id", "=", self.id),
        ])
        if not atts and self.mail_message_id:
            try:
                atts = self.mail_message_id.attachment_ids
                atts.check_access_rule("read")
            except Exception:
                return []
        return [
            {"id": a.id, "name": a.name, "size": a.file_size}
            for a in atts
        ]

    # ------------------------------------------------------------------
    # Reminder / Activity
    # ------------------------------------------------------------------
    def action_create_reminder(self):
        """Open the activity scheduling wizard on this email record."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "mail.activity",
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "new",
            "context": {
                "default_res_model": self._name,
                "default_res_id": self.id,
                "default_summary": self.subject or "",
            },
        }

    # ------------------------------------------------------------------
    # Data repair
    # ------------------------------------------------------------------
    def action_recompute_from_source(self):
        """Re-read email_to, email_cc, partner_id from mail.message source.

        Call on existing records to fix data synced with the old logic.
        Also triggers recompute of category via partner_id change.
        """
        updated = 0
        for rec in self.filtered("mail_message_id"):
            msg = rec.mail_message_id.sudo()
            direction = rec.direction

            # email_to
            email_to_str = ""
            if hasattr(msg, "email_to") and msg.email_to:
                email_to_str = msg.email_to
            elif msg.partner_ids:
                email_to_str = ", ".join(
                    p.email for p in msg.partner_ids if p.email
                )

            # email_cc
            email_cc_str = ""
            if hasattr(msg, "email_cc") and msg.email_cc:
                email_cc_str = msg.email_cc

            # partner_id
            if direction == "in":
                partner = msg.author_id or False
            else:
                partner = False
                for p in msg.partner_ids:
                    if not p.user_ids:
                        partner = p
                        break
                if not partner and msg.partner_ids:
                    partner = msg.partner_ids[0]

            vals = {}
            if email_to_str != (rec.email_to or ""):
                vals["email_to"] = email_to_str
            if email_cc_str != (rec.email_cc or ""):
                vals["email_cc"] = email_cc_str
            new_partner_id = partner.id if partner else False
            if new_partner_id != rec.partner_id.id:
                vals["partner_id"] = new_partner_id

            if vals:
                rec.write(vals)
                updated += 1

        _logger.info(
            "bf.email recompute_from_source: %d/%d records updated",
            updated, len(self),
        )
        return updated

    # ------------------------------------------------------------------
    # OWL IMAP browser RPC surface (called from the JS client action).
    # All methods return plain dicts / lists JSON-serialisable for OWL.
    # ------------------------------------------------------------------
    @api.model
    def _imap_browser_check_folder(self, folder):
        """Reject folder names that could break out of the IMAP quoted
        string (no double quotes, no backslashes). Allows ``/`` so
        hierarchical paths like ``Archives/2026`` still pass.
        """
        if not isinstance(folder, str) or not folder:
            raise UserError(_("Invalid folder name."))
        if '"' in folder or "\\" in folder or "\r" in folder or "\n" in folder:
            raise UserError(_(
                "Forbidden character in folder name: %s", folder,
            ))
        return folder

    @api.model
    def _imap_browser_resolve_account(self, account_id=None):
        """Return the bf.email.account to use for the OWL browser.

        Defaults to the explicit ``account_id`` if provided and owned by
        the current user; otherwise the first active account of the current
        user. Raises if nothing is available.
        """
        Account = self.env["bf.email.account"]
        if account_id:
            account = Account.search([
                ("id", "=", int(account_id)),
                ("user_id", "=", self.env.uid),
            ], limit=1)
            if account:
                return account
        account = Account.search([
            ("user_id", "=", self.env.uid),
            ("active", "=", True),
        ], limit=1, order="id")
        if not account:
            raise UserError(_(
                "No IMAP account configured for you. Settings → Unified "
                "Inbox → My IMAP accounts."
            ))
        return account

    @api.model
    def _imap_browser_open_conn(self, account_id=None):
        account = self._imap_browser_resolve_account(account_id)
        if not (account.host and account.login and account.password):
            raise UserError(_(
                "IMAP account %s has no valid credentials.",
                account.display_name,
            ))
        return account._ouvrir_imap()

    @api.model
    def imap_browser_get_folders(self):
        """Return ``[{name, has_children, total_count, unread_count}]`` from IMAP.

        Combines ``LIST`` (folder discovery) with one ``STATUS`` per folder
        to surface unread counts in the sidebar. Folders that refuse STATUS
        (e.g. ``\\Noselect`` parents like ``Archives`` on some servers)
        return ``None`` for the counts.
        """
        try:
            conn = self._imap_browser_open_conn()
        except bf_email_imap.ImapConnectionError as exc:
            raise UserError(_("IMAP connection failed: %s", exc)) from exc
        try:
            # Un seul analyseur de réponse LIST pour tout le module : celui
            # d'ici coupait au premier espace (`rsplit(None, 1)`), donc un
            # dossier « Anciens clients » y perdait la moitié de son nom.
            folders = [{
                "name": f["name"],
                "has_children": f["has_children"],
                "noselect": f["noselect"],
                "total_count": None,
                "unread_count": None,
            } for f in bf_email_imap.list_folders(conn)]
            # STATUS for each selectable folder. One round-trip per folder.
            for f in folders:
                if f.get("noselect"):
                    continue
                try:
                    s_status, s_data = conn.status(
                        bf_email_imap.imap_quote_mailbox(f["name"]),
                        "(MESSAGES UNSEEN)",
                    )
                    if s_status != "OK" or not s_data:
                        continue
                    raw_line = s_data[0]
                    if isinstance(raw_line, bytes):
                        raw_line = raw_line.decode("ascii", errors="ignore")
                    msgs_match = re.search(r"MESSAGES (\d+)", raw_line or "")
                    unseen_match = re.search(r"UNSEEN (\d+)", raw_line or "")
                    if msgs_match:
                        f["total_count"] = int(msgs_match.group(1))
                    if unseen_match:
                        f["unread_count"] = int(unseen_match.group(1))
                except Exception:
                    _logger.debug(
                        "imap_browser_get_folders: STATUS %s failed",
                        f["name"], exc_info=True,
                    )
            # Stable order: INBOX first, then Sent, then alphabetical.
            def sort_key(f):
                if f["name"] == "INBOX":
                    return (0, "")
                if f["name"] == "Sent":
                    return (1, "")
                return (2, f["name"])
            folders.sort(key=sort_key)
            return folders
        finally:
            try:
                conn.logout()
            except Exception:
                pass

    @api.model
    def imap_browser_get_messages(self, folder, offset=0, limit=100):
        """Return ``{messages: [...], total: N}`` for a folder page (newest-first)."""
        self._imap_browser_check_folder(folder)
        offset = max(0, int(offset or 0))
        limit = max(1, min(int(limit or 100), 500))
        try:
            conn = self._imap_browser_open_conn()
        except bf_email_imap.ImapConnectionError as exc:
            raise UserError(_("IMAP connection failed: %s", exc)) from exc
        try:
            if not bf_email_imap.select_folder(conn, folder, readonly=True):
                raise UserError(_("Folder not found: %s", folder))
            all_uids = bf_email_imap.search_uids_in_range(conn)
            total = len(all_uids)
            all_uids.reverse()  # newest first
            page_uids = all_uids[offset:offset + limit]
            # TOUS les drapeaux, pour « Suivi » et « Répondu ».
            headers = bf_email_imap.fetch_headers_bulk_flags(conn, page_uids)
        finally:
            try:
                conn.logout()
            except Exception:
                pass

        # Dedup against bf.email by Message-ID in a single query.
        # User-scoped: only consider rows belonging to the current user.
        # We also collect snoozed/replied flags for the status column.
        msg_ids = [
            str(headers[u][0].get("Message-ID", "")).strip()
            for u in page_uids if u in headers
        ]
        msg_ids = [m for m in msg_ids if m]
        now = fields.Datetime.now()
        status_by_mid = {}
        if msg_ids:
            rows = self.with_context(active_test=False).sudo().search_read(
                [
                    ("message_id_header", "in", msg_ids),
                    ("user_id", "=", self.env.uid),
                ],
                ["message_id_header", "status", "snoozed_until"],
            )
            for row in rows:
                mid = row.get("message_id_header")
                if not mid:
                    continue
                status_by_mid[mid] = {
                    "already_in_bf_email": True,
                    "is_snoozed": bool(
                        row.get("snoozed_until") and row["snoozed_until"] > now
                    ),
                    "is_replied": row.get("status") == "replied",
                }

        messages = []
        for uid in page_uids:
            entry = headers.get(uid)
            if not entry:
                messages.append({
                    "uid": str(uid),
                    "date": False,
                    "from": "",
                    "sender_name": "",
                    "subject": _("(could not read the header)"),
                    "message_id": False,
                    "already_in_bf_email": False,
                    "is_snoozed": False,
                    "is_replied": False,
                    "is_flagged": False,
                    "seen": True,
                })
                continue
            msg, flags = entry
            seen = "\\seen" in flags
            mid = str(msg.get("Message-ID", "")).strip() or None
            parsed_date = bf_email_imap.parse_date(msg.get("Date"))
            from_raw = str(msg.get("From", ""))
            display_name, addr = email.utils.parseaddr(from_raw)
            sender_name = display_name or addr or from_raw
            status = status_by_mid.get(mid) if mid else None
            messages.append({
                "uid": str(uid),
                "date": parsed_date or False,
                "from": from_raw[:255],
                "sender_name": sender_name[:255],
                "subject": str(msg.get("Subject", ""))[:255],
                "message_id": mid,
                "already_in_bf_email": bool(status),
                "is_snoozed": bool(status and status["is_snoozed"]),
                # Répondu au serveur (\\Answered, posé par
                # Thunderbird, le téléphone, le webmail) OU dans Odoo.
                "is_replied": bool(status and status["is_replied"])
                or "\\answered" in flags,
                "is_flagged": bf_email_imap.FLAGGED in flags,
                "seen": seen,
            })
        return {
            "folder": folder,
            "messages": messages,
            "total": total,
            "offset": offset,
            "limit": limit,
        }

    @api.model
    def imap_browser_get_body(self, folder, uid, load_images=False):
        """Return ``{subject, from, to, date, body_html, blocked_images, already_in_bf_email, bf_email_id}``."""
        self._imap_browser_check_folder(folder)
        if not uid:
            raise UserError(_("Missing UID."))
        try:
            conn = self._imap_browser_open_conn()
        except bf_email_imap.ImapConnectionError as exc:
            raise UserError(_("IMAP connection failed: %s", exc)) from exc
        try:
            if not bf_email_imap.select_folder(conn, folder, readonly=True):
                raise UserError(_("Folder not found: %s", folder))
            raw = bf_email_imap.fetch_rfc822(conn, int(uid))
        finally:
            try:
                conn.logout()
            except Exception:
                pass
        if not raw:
            raise UserError(_("Could not fetch UID %s.", uid))
        msg = bf_email_imap.parse_rfc822(raw)
        body_html, body_plain = bf_email_imap.extract_body(msg)
        body = body_html or (
            "<pre>%s</pre>" % html.escape(body_plain or "") if body_plain else ""
        )
        # Le navigateur IMAP servait le corps tel quel, images distantes
        # comprises, alors que la boîte les parquait.
        body, blocked, reason, refused = self._imap_browser_reading(
            body, msg, load_images=load_images)
        mid = str(msg.get("Message-ID", "")).strip() or None
        bf_email = False
        if mid:
            bf_email = self.with_context(active_test=False).sudo().search([
                ("message_id_header", "=", mid),
                ("user_id", "=", self.env.uid),
            ], limit=1)
        parsed_date = bf_email_imap.parse_date(msg.get("Date"))
        return {
            "subject": str(msg.get("Subject", ""))[:255],
            "from": str(msg.get("From", ""))[:255],
            "to": str(msg.get("To", ""))[:255],
            "date": parsed_date or False,
            "body_html": body,
            "blocked_images": blocked,
            "images_reason": reason,
            "images_refused": refused,
            "already_in_bf_email": bool(bf_email),
            "bf_email_id": bf_email.id if bf_email else False,
            "message_id": mid,
        }

    @api.model
    def imap_browser_ingest(self, folder, uid, account_id=None):
        """Ingest a UID into bf.email via _ingest_rfc822. Returns the new id."""
        self._imap_browser_check_folder(folder)
        if not uid:
            raise UserError(_("Missing UID."))
        account = self._imap_browser_resolve_account(account_id)
        try:
            conn = account._ouvrir_imap()
        except bf_email_imap.ImapConnectionError as exc:
            raise UserError(_("IMAP connection failed: %s", exc)) from exc
        try:
            if not bf_email_imap.select_folder(conn, folder, readonly=True):
                raise UserError(_("Folder not found: %s", folder))
            raw = bf_email_imap.fetch_rfc822(conn, int(uid))
        finally:
            try:
                conn.logout()
            except Exception:
                pass
        if not raw:
            raise UserError(_("Could not fetch UID %s.", uid))
        # Ingest in the account owner's environment so user_id/company_id
        # are derived correctly. ``allowed_company_ids`` comme les deux crons :
        # sans lui, une ingestion manuelle depuis le navigateur IMAP écrirait
        # la société principale de la personne au lieu de celle du compte.
        owner_env = self.with_user(account.user_id).with_context(
            allowed_company_ids=(
                account.company_id or account.user_id.company_id).ids
        )
        owner_env._ingest_rfc822(raw, int(uid), folder, account)
        # Look up the resulting row (may have existed already via dedup).
        msg = bf_email_imap.parse_rfc822(raw)
        mid = str(msg.get("Message-ID", "")).strip() or None
        bf_email_id = False
        if mid:
            row = self.with_context(active_test=False).sudo().search([
                ("message_id_header", "=", mid),
                ("user_id", "=", account.user_id.id),
            ], limit=1)
            bf_email_id = row.id if row else False
        return {"bf_email_id": bf_email_id}

    @api.model
    def imap_browser_ingest_and_reroute(self, folder, uid):
        """Ingest + return an act_window action opening the Reroute wizard."""
        result = self.imap_browser_ingest(folder, uid)
        bf_email_id = result.get("bf_email_id")
        if not bf_email_id:
            raise UserError(_(
                "Ingestion succeeded but the bf.email row could not be found."
            ))
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.email.reroute",
            "view_mode": "form",
            # Explicit `views`: this action is returned over /web/dataset/call_kw
            # (orm.call from the OWL browser), which — unlike call_button —
            # never runs it through clean_action()/generate_views(). Without
            # this key the web client's _preprocessAction does `views.map()`
            # on undefined and the reroute dialog never opens.
            "views": [[False, "form"]],
            "target": "new",
            "context": {"default_bf_email_ids": [(6, 0, [bf_email_id])]},
        }

    @api.model
    def imap_browser_quick_reroute(self, folder, uids, target_model=None):
        """Ingest one or many UIDs and open the Reroute wizard.

        ``uids`` accepts a single string/int or a list. ``target_model``
        is an optional hint (``project.task``, ``helpdesk.ticket``,
        ``res.partner``) propagated to the wizard via context so it can
        pre-fill ``target_reference`` intelligently.
        """
        if uids is None:
            raise UserError(_("Missing UID(s)."))
        if not isinstance(uids, (list, tuple)):
            uids = [uids]
        bf_ids = []
        for uid in uids:
            res = self.imap_browser_ingest(folder, uid)
            bid = res.get("bf_email_id")
            if bid and bid not in bf_ids:
                bf_ids.append(bid)
        if not bf_ids:
            raise UserError(_(
                "Ingestion succeeded but no bf.email row was found."
            ))
        ctx = {"default_bf_email_ids": [(6, 0, bf_ids)]}
        if target_model:
            ctx["default_target_model_hint"] = target_model
            # For res.partner, pre-set target if all rows share one partner.
            if target_model == "res.partner":
                rows = self.browse(bf_ids)
                partners = rows.mapped("partner_id")
                if len(partners) == 1 and partners:
                    ctx["default_target_reference"] = (
                        f"res.partner,{partners.id}"
                    )
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.email.reroute",
            "view_mode": "form",
            # Explicit `views` — see imap_browser_ingest_and_reroute: returned
            # over call_kw, so clean_action()/generate_views() never runs.
            "views": [[False, "form"]],
            "target": "new",
            "context": ctx,
        }

    @api.model
    def imap_browser_snooze(self, folder, uid):
        """Ingest if needed, then open the snooze wizard on the bf.email row."""
        result = self.imap_browser_ingest(folder, uid)
        bf_email_id = result.get("bf_email_id")
        if not bf_email_id:
            raise UserError(_("Ingestion required before snoozing."))
        return self.browse(bf_email_id).action_snooze()

    @api.model
    def imap_browser_create_activity(self, folder, uid):
        """Ingest if needed, then open mail.activity form on the bf.email row.

        Pre-fills the activity summary with the email subject and the note
        with a one-liner referencing sender + subject. The user picks the
        activity type and date in the form.
        """
        result = self.imap_browser_ingest(folder, uid)
        bf_email_id = result.get("bf_email_id")
        if not bf_email_id:
            raise UserError(_("Ingestion required before creating an activity."))
        bf = self.browse(bf_email_id)
        subject = (bf.subject or "")[:80]
        from_safe = (bf.email_from or "").replace("<", "&lt;").replace(">", "&gt;")
        subject_safe = (bf.subject or "").replace("<", "&lt;").replace(">", "&gt;")
        note = (
            f"<p><b>De :</b> {from_safe}<br/>"
            f"<b>Sujet :</b> {subject_safe}</p>"
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": "mail.activity",
            "view_mode": "form",
            # Explicit `views`: reached via orm.call (imap_browser_create_activity
            # in the OWL browser), which bypasses clean_action()/generate_views().
            "views": [[False, "form"]],
            "target": "new",
            "context": {
                "default_res_model": "bf.email",
                "default_res_id": bf_email_id,
                "default_summary": subject,
                "default_note": note,
                "default_user_id": self.env.uid,
            },
        }

    @api.model
    def imap_browser_reply(self, folder, uid):
        """Ingest if needed, then open the mail composer in reply mode."""
        result = self.imap_browser_ingest(folder, uid)
        bf_email_id = result.get("bf_email_id")
        if not bf_email_id:
            raise UserError(_("Ingestion required before replying."))
        return self.browse(bf_email_id).action_reply()

    @api.model
    def imap_browser_forward(self, folder, uid):
        """Ingest if needed, then open the mail composer in forward mode."""
        result = self.imap_browser_ingest(folder, uid)
        bf_email_id = result.get("bf_email_id")
        if not bf_email_id:
            raise UserError(_("Ingestion required before forwarding."))
        return self.browse(bf_email_id).action_forward()

    @api.model
    def imap_browser_mark_handled(self, folder, uid):
        """Ingest if needed, then run action_archive on the bf.email row.

        ``action_archive`` sets ``is_handled=True`` and (since 18.0.2.3.0
        with the writeback ICP on) COPY+EXPUNGE the message from INBOX to
        ``Archives/{YYYY}`` server-side.
        """
        result = self.imap_browser_ingest(folder, uid)
        bf_email_id = result.get("bf_email_id")
        if not bf_email_id:
            raise UserError(_("Ingestion required before handling."))
        self.browse(bf_email_id).action_archive()
        return {"bf_email_id": bf_email_id, "is_handled": True}

    @api.model
    def imap_browser_reply_all(self, folder, uid):
        """Ingest if needed, then open the mail composer in reply-all mode."""
        result = self.imap_browser_ingest(folder, uid)
        bf_email_id = result.get("bf_email_id")
        if not bf_email_id:
            raise UserError(_("Ingestion required before replying."))
        return self.browse(bf_email_id).action_reply_all()

    @api.model
    def imap_browser_move(self, folder, uid, dst_folder):
        """COPY a UID to ``dst_folder``, EXPUNGE in ``folder``.

        Used by drag-and-drop in the OWL browser. Refuses when destination
        is empty or identical to the source. Does NOT touch ``bf.email``.
        """
        self._imap_browser_check_folder(folder)
        self._imap_browser_check_folder(dst_folder)
        if not uid:
            raise UserError(_("Missing UID."))
        if dst_folder == folder:
            raise UserError(_(
                "Source and destination are the same (%s).", folder,
            ))
        try:
            conn = self._imap_browser_open_conn()
        except bf_email_imap.ImapConnectionError as exc:
            raise UserError(_("IMAP connection failed: %s", exc)) from exc
        try:
            if not bf_email_imap.select_folder(conn, folder, readonly=False):
                raise UserError(_("Source folder not found: %s", folder))
            try:
                uid_str = bf_email_imap.imap_uid_token(uid)
            except ValueError as exc:
                raise UserError(_("Invalid UID: %s", uid)) from exc
            try:
                copy_status, _data = conn.uid(
                    "COPY", uid_str, bf_email_imap.imap_quote_mailbox(dst_folder),
                )
                if copy_status != "OK":
                    raise UserError(_(
                        "COPY refused by the server (target %s).", dst_folder,
                    ))
                conn.uid("STORE", uid_str, "+FLAGS", "(\\Deleted)")
                conn.expunge()
            except UserError:
                raise
            except Exception as exc:
                raise UserError(_(
                    "Move to %s failed: %s", dst_folder, exc,
                )) from exc
        finally:
            try:
                conn.logout()
            except Exception:
                pass
        return {
            "moved_uid": str(uid),
            "src_folder": folder,
            "dst_folder": dst_folder,
        }

    @api.model
    def imap_browser_move_to_trash(self, folder, uid):
        """COPY a UID to Trash, then EXPUNGE in the current folder.

        Does NOT touch bf.email — the user can re-ingest from Trash if
        needed. Refuses if the current folder already starts with
        ``Trash`` (the user asked to delete a trashed message — that's
        a different operation; we don't support permanent delete here).
        """
        self._imap_browser_check_folder(folder)
        if not uid:
            raise UserError(_("Missing UID."))
        if folder.lower().startswith("trash"):
            raise UserError(_(
                "This message is already in Trash. Permanent deletion is "
                "not available in this browser — use your IMAP webmail."
            ))
        try:
            conn = self._imap_browser_open_conn()
        except bf_email_imap.ImapConnectionError as exc:
            raise UserError(_("IMAP connection failed: %s", exc)) from exc
        try:
            if not bf_email_imap.select_folder(conn, folder, readonly=False):
                raise UserError(_("Folder not found: %s", folder))
            try:
                uid_str = bf_email_imap.imap_uid_token(uid)
            except ValueError as exc:
                raise UserError(_("Invalid UID: %s", uid)) from exc
            try:
                conn.uid("COPY", uid_str, '"Trash"')
                conn.uid("STORE", uid_str, "+FLAGS", "(\\Deleted)")
                conn.expunge()
            except Exception as exc:
                raise UserError(_(
                    "Move to Trash failed: %s", exc,
                )) from exc
        finally:
            try:
                conn.logout()
            except Exception:
                pass
        return {"deleted_uid": str(uid), "folder": folder}
