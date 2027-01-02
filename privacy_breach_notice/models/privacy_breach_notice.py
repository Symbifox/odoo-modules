"""L'avis de violation du mandataire au responsable (art. 18.3 P-39.1).

Vocabulaire tenu exprès : le mandataire avise une *violation* ou une *tentative*
de violation (18.3) ; le responsable, lui, qualifie un *incident* (3.6) dans son
propre registre. L'avis porte les faits dont le responsable a besoin pour remplir
ses obligations, jamais la conclusion sur le risque de préjudice sérieux : c'est
au responsable de la tirer, avec son RPRP (3.7).

La preuve tient en trois choses, et chacune a son champ :

* le moment de l'envoi et l'adresse visée (C-1.1, art. 31, al. 1 et 2) ;
* l'empreinte du PDF envoyé, figée à l'envoi et jamais recalculée (art. 6) ;
* l'accusé : le moment à la seconde chez nous, l'empreinte que la personne a vue,
  son nom, son titre et d'où elle répond (art. 31, al. 3).
"""

import hashlib
import hmac
import secrets
from datetime import timedelta

from markupsafe import Markup

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import email_normalize
from odoo.tools.misc import clean_context

# Les champs qui font le contenu d'un avis. Ils se figent à l'envoi : un avis envoyé
# ne se corrige pas, on en envoie une mise à jour.
CONTENT_FIELDS = frozenset({
    "responsible_id", "officer_partner_id", "officer_email", "contract_ref",
    "notice_type", "stage", "nature", "circumstances", "cause",
    "occurred_from", "occurred_to", "occurred_approximate", "discovered_at",
    "pi_description", "pi_unknown_reason", "sensitivity_note",
    "subject_count", "subject_count_estimate", "subject_count_quebec",
    "encryption", "exfiltration", "assessment_facts",
    "measures_taken", "subject_measures",
    "foreign_authority_note", "law_enforcement", "law_enforcement_note", "third_parties_note",
    "report_period_from", "report_period_to", "report_line_ids",
    "contact_user_id", "company_id",
})

# Ce que l'envoi et l'accusé écrivent, en superutilisateur, et personne d'autre.
# 🔴 Aucune clé de contexte n'en dispense : n'importe quel client RPC peut en poser une.
SYSTEM_FIELDS = frozenset({
    "name", "version", "root_id", "previous_id",
    "state", "signer_id", "signer_title", "sent_at", "sent_to", "pdf_attachment_id",
    "content_sha256", "mail_id", "ack_token",
    "ack_at", "ack_name", "ack_title", "ack_sha256", "ack_ip", "ack_user_agent", "ack_channel",
    "ack_otp_hash", "ack_otp_expiry", "ack_otp_attempts", "ack_otp_last_sent", "ack_otp_count",
    "ack_otp_prev_hash", "ack_otp_prev_expiry",
})
OTP_FIELDS_RESET = {
    "ack_otp_hash": False, "ack_otp_expiry": False, "ack_otp_attempts": 0, "ack_otp_last_sent": False,
    "ack_otp_count": 0, "ack_otp_prev_hash": False, "ack_otp_prev_expiry": False,
}

# Le code à usage unique de l'accusé. Le lien du courriel est un porteur : il revient dans les
# réponses qui le citent, dans les `.eml` classés, dans les liens réécrits par les filtres. Le
# lien seul ne suffit donc pas : il faut aussi un code envoyé à l'adresse désignée AU MOMENT de
# l'accusé, et qu'un lien recopié n'apporte pas.
OTP_TTL = 30 * 60          # secondes de validité d'un code (la file d'envoi n'est pas immédiate)
OTP_RESEND = 60            # secondes avant de pouvoir en redemander un
OTP_MAX_ATTEMPTS = 5       # essais par code
OTP_MAX_CODES = 20         # codes par avis


# Ce que le gabarit de courriel rend à la place du jeton. Rendre le gabarit (aperçu,
# compositeur, `send_mail` vers soi-même) est permis à tout lecteur de l'avis : le vrai jeton
# n'est jamais rendu, il n'est substitué que dans le corps du courriel envoyé, réservé au système.
# À l'envoi, le marqueur est ALÉATOIRE : un marqueur fixe, glissé dans le nom d'un contact que
# le corps affiche, aurait reçu le vrai jeton dans une adresse choisie par un tiers.
ACK_PLACEHOLDER = "__lien-d-accuse__"


def _same(a, b):
    """Comparer deux secrets sans lever sur une chaîne non ASCII (sinon 500 contre 404 : un oracle)."""
    if not isinstance(a, str) or not isinstance(b, str) or not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


class PrivacyBreachNotice(models.Model):
    _name = "privacy.breach.notice"
    _description = "Breach notice to the controller"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "create_date desc, id desc"
    _rec_names_search = ["name", "responsible_id"]

    name = fields.Char(string="Number", readonly=True, copy=False, index=True, default="/")
    version = fields.Integer(string="Version", readonly=True, default=1, copy=False)
    root_id = fields.Many2one("privacy.breach.notice", string="Initial notice", readonly=True,
                              copy=False, index=True, ondelete="restrict")
    previous_id = fields.Many2one("privacy.breach.notice", string="Previous "
                                                                  "version",
                                  readonly=True, copy=False, ondelete="restrict")
    is_latest = fields.Boolean(string="Current version", compute="_compute_is_latest")
    company_id = fields.Many2one("res.company", string="Company", required=True, index=True,
                                 default=lambda self: self.env.company)
    state = fields.Selection([
        ("draft", "Draft"),
        ("sent", "Sent"),
        ("acknowledged", "Acknowledged"),
    ], string="Status", required=True, default="draft", readonly=True, copy=False, tracking=True)

    # --- À qui ------------------------------------------------------------------------
    responsible_id = fields.Many2one(
        "res.partner", string="Controller", required=True, tracking=True, ondelete="restrict",
        domain="['|', ('is_company', '=', True), ('parent_id', '=', False)]",
        help="The client whose personal information is affected, and for "
             "which we act as service provider: an organization, or an "
             "individual who is a client in their own name. Never a "
             "contact attached to another record.")
    officer_partner_id = fields.Many2one(
        "res.partner", string="Privacy officer", tracking=True, ondelete="restrict",
        help="Taken from the designation on the client's record. An "
             "individual who is a client in their own name receives their "
             "own notices.")
    officer_email = fields.Char(
        string="Designated receiving address", tracking=True,
        help="The address designated on the controller's record, read "
             "again when sending: the notice goes there and nowhere else. "
             "A document is presumed received there as soon as it becomes "
             "accessible there (CQLR c. C-1.1, s. 31). To change it, "
             "change the designation on the record.")
    contract_ref = fields.Char(string="Contract reference")

    # --- Quoi -------------------------------------------------------------------------
    notice_type = fields.Selection([
        ("breach", "Breach"),
        ("attempt", "Targeted attempt"),
        ("report", "Periodic report of attempts"),
    ], string="Type", required=True, default="breach", tracking=True,
        help="Section 18.3 covers \"any violation or attempted "
             "violation\". An attempt aimed at this client's information "
             "is notified on its own; attempts blocked on its "
             "infrastructure go into a periodic report.")
    stage = fields.Selection([
        ("initial", "Initial notice"),
        ("update", "Update"),
        ("final", "Final notice"),
    ], string="Stage", required=True, default="initial", tracking=True)
    nature = fields.Selection([
        ("unauthorized_access", "Unauthorized access"),
        ("unauthorized_use", "Unauthorized use"),
        ("unauthorized_disclosure", "Unauthorized disclosure"),
        ("loss", "Loss or other breach of protection"),
    ], string="Nature", tracking=True,
        help="The four cases of section 3.6, as we observe them. The "
             "controller alone decides whether it is a confidentiality "
             "incident.")
    circumstances = fields.Text(string="Circumstances")
    cause = fields.Text(string="Cause, if known")

    # --- Quand ------------------------------------------------------------------------
    occurred_from = fields.Date(string="Occurrence, from")
    occurred_to = fields.Date(string="Occurrence, to")
    occurred_approximate = fields.Boolean(string="Approximate dates")
    discovered_at = fields.Datetime(string="Observed by us on")

    # --- Quels renseignements, combien de personnes -------------------------------------
    pi_description = fields.Text(
        string="Information involved",
        help="The categories of information, never the information itself.")
    pi_unknown_reason = fields.Text(string="Why they cannot be described yet")
    sensitivity_note = fields.Text(string="Sensitivity")
    subject_count = fields.Integer(string="Persons concerned")
    subject_count_estimate = fields.Boolean(string="Approximate number")
    subject_count_quebec = fields.Integer(string="of whom residing in Québec")

    # --- Les faits utiles à l'évaluation (3.7), sans la conclusion -----------------------
    encryption = fields.Selection([
        ("yes", "Encrypted"),
        ("partial", "Partly encrypted"),
        ("no", "Not encrypted"),
        ("unknown", "Unknown"),
    ], string="Encryption")
    exfiltration = fields.Selection([
        ("confirmed", "Data left: confirmed"),
        ("suspected", "Data left: suspected"),
        ("none_found", "No trace of data leaving"),
        ("unknown", "Unknown"),
    ], string="Data leaving")
    assessment_facts = fields.Text(
        string="Other facts useful to the assessment",
        help="Recovery or destruction of the data, known perpetrator, "
             "signs of malicious use. Facts, not a conclusion.")

    # --- Ce qui est fait ----------------------------------------------------------------
    measures_taken = fields.Text(string="Measures taken or planned, dated")
    subject_measures = fields.Text(string="Measures the persons could take")
    foreign_authority_note = fields.Text(string="Authorities outside "
                                                "Québec notified")
    law_enforcement = fields.Boolean(string="Police involved")
    law_enforcement_note = fields.Text(
        string="Investigation details",
        help="Notifying the persons concerned may be deferred while it "
             "would hinder an investigation (s. 3.5, para. 3): the "
             "controller must know.")
    third_parties_note = fields.Text(
        string="Third parties who can reduce the risk",
        help="For example a financial institution (s. 3.5, para. 2).")

    # --- Le relevé périodique -----------------------------------------------------------
    report_period_from = fields.Date(string="Period, from")
    report_period_to = fields.Date(string="Period, to")
    report_line_ids = fields.One2many("privacy.breach.notice.report.line", "notice_id",
                                      string="Blocked attempts", copy=True)

    # --- Qui répond, qui signe ----------------------------------------------------------
    contact_user_id = fields.Many2one("res.users", string="Contact person",
                                      default=lambda self: self.env.user)
    signer_id = fields.Many2one("res.users", string="Signed by", readonly=True, copy=False)
    signer_title = fields.Char(string="Signer's title", readonly=True, copy=False)

    # --- L'envoi ------------------------------------------------------------------------
    sent_at = fields.Datetime(string="Sent on", readonly=True, copy=False, tracking=True)
    sent_to = fields.Char(string="Sent to", readonly=True, copy=False)
    pdf_attachment_id = fields.Many2one("ir.attachment", string="Notice "
                                                                "sent "
                                                                "(PDF)",
                                        readonly=True, copy=False, index=True)
    content_sha256 = fields.Char(string="SHA-256 fingerprint", readonly=True, copy=False,
                                 help="The fingerprint of the PDF sent, "
                                      "frozen when sent.")
    mail_id = fields.Many2one("mail.mail", string="Email", readonly=True, copy=False)
    mail_state = fields.Selection(related="mail_id.state", string="Email "
                                                                  "status")
    ack_token = fields.Char(readonly=True, copy=False, groups="base.group_system")

    # --- L'accusé -----------------------------------------------------------------------
    ack_at = fields.Datetime(string="Acknowledged on", readonly=True, copy=False, tracking=True)
    ack_name = fields.Char(string="Acknowledged by", readonly=True, copy=False)
    ack_title = fields.Char(string="Title", readonly=True, copy=False)
    ack_sha256 = fields.Char(string="Acknowledged fingerprint", readonly=True, copy=False)
    ack_ip = fields.Char(string="IP address", readonly=True, copy=False)
    ack_user_agent = fields.Char(string="Browser", readonly=True, copy=False)
    ack_channel = fields.Selection([("link", "Notice link")], string="Acknowledgement "
                                                                        "channel",
                                   readonly=True, copy=False)
    ack_otp_hash = fields.Char(readonly=True, copy=False, groups="base.group_system")
    ack_otp_expiry = fields.Datetime(readonly=True, copy=False, groups="base.group_system")
    ack_otp_attempts = fields.Integer(readonly=True, copy=False, groups="base.group_system")
    ack_otp_last_sent = fields.Datetime(readonly=True, copy=False, groups="base.group_system")
    ack_otp_count = fields.Integer(readonly=True, copy=False, groups="base.group_system")
    ack_otp_prev_hash = fields.Char(readonly=True, copy=False, groups="base.group_system")
    ack_otp_prev_expiry = fields.Datetime(readonly=True, copy=False, groups="base.group_system")

    # Pas de contrainte SQL : deux mandataires numérotent de la même façon (AV-2026-0001),
    # et un avis reçu de l'un ne doit pas heurter un avis émis par l'autre. L'unicité se
    # juge dans une portée que les modules qui reçoivent des avis élargissent.
    def _message_track(self, fields_iter, initial_values_dict):
        """Le suivi (« Accordé → Expiré ») s'écrit dans la langue de la maison.

        Le libellé d'une valeur suivie est FIGÉ au chatter dans la langue de l'environnement
        qui écrit. Un travail planifié (contexte sans langue) ou une page publique (langue du
        navigateur) l'auraient figé en anglais, la source depuis la bascule.
        """
        langue = self.env["privacy.destruction.register"].sudo()._langue_du_registre()
        if self.env.lang != langue:
            return super(PrivacyBreachNotice, self.with_context(lang=langue))._message_track(
                fields_iter, initial_values_dict)
        return super()._message_track(fields_iter, initial_values_dict)

    @api.constrains("name", "version", "company_id")
    def _check_version_unique(self):
        for notice in self:
            if not notice.name or notice.name == "/":
                continue
            if self.sudo().search_count([
                    ("id", "!=", notice.id), ("name", "=", notice.name), ("version", "=", notice.version),
                    ("company_id", "=", notice.company_id.id)] + notice._version_scope_domain()):
                raise ValidationError(_("Notice %s already has this version.", notice.display_name))

    def _version_scope_domain(self):
        """La portée où un numéro d'avis est unique. Ici, toute la société."""
        return []

    # --- Calculs et affichage ---------------------------------------------------------
    @api.depends("name", "version")
    def _compute_display_name(self):
        for notice in self:
            notice.display_name = (f"{notice.name} v{notice.version}"
                                   if notice.name and notice.name != "/" else _("New "
                                                                                "notice"))

    def _compute_is_latest(self):
        later = self.search([("previous_id", "in", self.ids)])
        replaced = set(later.mapped("previous_id").ids)
        for notice in self:
            notice.is_latest = notice.id not in replaced

    @api.model
    def _designation_of(self, responsible):
        """(qui reçoit, à quelle adresse) pour ce responsable, lu sur SA fiche.

        L'ADRESSE n'est jamais que celle que la fiche désigne (`privacy_officer_email`, saisie
        par un gestionnaire de la vie privée) : ni le courriel général de la fiche, ni celui
        d'un contact. Vide, elle reste vide et l'avis ne part pas.

        La PERSONNE : celle que la fiche désigne. Un particulier client en son propre nom, qui
        n'a désigné personne, est son propre destinataire : c'est lui qu'on salue et qu'on
        nomme à l'avis. Cela ne lui donne aucune adresse.
        """
        officer, email = responsible._privacy_officer_address()
        if (not officer and responsible and not responsible.is_company
                and responsible.commercial_partner_id == responsible):
            officer = responsible
        return officer, email

    @api.model
    def _refresh_draft_designations(self, partners):
        """Les brouillons suivent la désignation de la fiche du client.

        L'envoi relit la désignation de toute façon ; ceci garde seulement le brouillon exact
        entre-temps, pour que la personne qui vient de saisir l'adresse la voie à l'avis.
        Un avis envoyé garde ce qu'il portait à l'envoi.
        """
        drafts = self.sudo().search([("state", "=", "draft"), ("responsible_id", "in", partners.ids)])
        for notice in drafts:
            officer, email = self._designation_of(notice.responsible_id)
            if notice.officer_partner_id != officer or (notice.officer_email or "") != (email or ""):
                notice.write({"officer_partner_id": officer.id or False, "officer_email": email or False})

    def action_open_responsible_record(self):
        """La fiche du client, là où l'adresse de réception se désigne."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "res_model": "res.partner",
            "res_id": self.responsible_id.id, "view_mode": "form", "target": "current",
        }

    @api.onchange("responsible_id")
    def _onchange_responsible_id(self):
        # L'onchange ne contrôle aucun accès : sans le rôle, on ne montre pas la désignation.
        if self.responsible_id and self.env.user.has_group("privacy_consent.group_privacy_user"):
            officer, email = self._designation_of(self.responsible_id)
            self.officer_partner_id = officer
            self.officer_email = email

    @api.constrains("officer_email")
    def _check_officer_email(self):
        for notice in self:
            if notice.officer_email and not email_normalize(notice.officer_email):
                raise ValidationError(_("\"%s\" is not a valid email address.",
                                        notice.officer_email))

    @api.constrains("responsible_id", "company_id", "root_id")
    def _check_same_responsible_as_root(self):
        """Une mise à jour porte les faits du même client : changer de responsable en brouillon
        enverrait « AV-…-v2 », avec les faits du client A, chez le client B."""
        for notice in self.filtered("root_id"):
            if (notice.responsible_id != notice.root_id.responsible_id
                    or notice.company_id != notice.root_id.company_id):
                raise ValidationError(_("An update keeps the controller "
                                        "and the company of the initial "
                                        "notice."))

    # --- Ce que le PDF affiche : composé ici pour être traduit (le gabarit le rend tel quel) --
    def _report_occurred_text(self):
        """« du … au … (approximatif) » dans la langue du rendu (celle de l'expéditeur)."""
        self.ensure_one()
        if not self.occurred_from:
            return False
        texte = str(self.occurred_from)
        if self.occurred_to:
            texte = self.env._("%(start)s to %(end)s", start=texte, end=self.occurred_to)
        if self.occurred_approximate:
            texte = self.env._("%s (approximate)", texte)
        return texte

    def _report_subject_count_text(self):
        """Le nombre de personnes, approximatif ou non, et la part résidant au Québec."""
        self.ensure_one()
        if not self.subject_count:
            return False
        texte = str(self.subject_count)
        if self.subject_count_estimate:
            texte = self.env._("%s (approximate)", texte)
        if self.subject_count_quebec:
            texte = self.env._("%(count)s, including %(quebec)s residing in Québec",
                               count=texte, quebec=self.subject_count_quebec)
        return texte

    @api.constrains("occurred_from", "occurred_to", "report_period_from", "report_period_to")
    def _check_periods(self):
        for notice in self:
            if notice.occurred_from and notice.occurred_to and notice.occurred_to < notice.occurred_from:
                raise ValidationError(_("The end of the occurrence is "
                                        "before its start."))
            if (notice.report_period_from and notice.report_period_to
                    and notice.report_period_to < notice.report_period_from):
                raise ValidationError(_("The end of the report period is "
                                        "before its start."))

    # --- ORM --------------------------------------------------------------------------
    # Les deux ensembles s'étendent par méthode : un module qui ajoute un champ de contenu
    # ou de preuve (le pont d'hébergement, la fédération) l'y ajoute.
    def _breach_content_fields(self):
        return CONTENT_FIELDS

    def _breach_system_fields(self):
        return SYSTEM_FIELDS

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [dict(vals) for vals in vals_list]  # ne pas muter le dictionnaire de l'appelant
        system = self._breach_system_fields()
        safe = {"name": "/", "version": 1, "state": "draft"}
        for vals in vals_list:
            if not self.env.su and system.intersection(vals):
                raise UserError(_("The number, version, sending and "
                                  "acknowledgement are recorded by the "
                                  "system only."))
            # 🔴 La garde ne voit que `vals` ; Odoo y ajoute ensuite les défauts du contexte
            # (`default_state`, `default_received_at`…) et d'`ir.default`, que tout usager pose
            # pour lui-même. Une valeur explicite et sûre pour chaque champ réservé absent ferme
            # cette porte, ET en superutilisateur : une copie en sudo (la mise à jour) hérite du
            # contexte et des défauts personnels de l'appelant. Ce qu'un chemin sudo écrit
            # exprès (la réception fédérée) reste, puisque la clé est présente.
            for name in system:
                if name in vals or (self._fields[name].groups and not self.env.su):
                    continue  # `ack_token` hors sudo : régénéré à chaque envoi de toute façon
                vals[name] = safe.get(name, False)
            if vals.get("responsible_id") and "officer_email" not in vals:
                officer, email = self._designation_of(self.env["res.partner"].browse(vals["responsible_id"]))
                vals.setdefault("officer_partner_id", officer.id or False)
                vals["officer_email"] = email or False
        notices = super().create(vals_list)
        for notice in notices.filtered(lambda n: n.name == "/"):
            notice.sudo().name = self.env["ir.sequence"].sudo().with_company(notice.company_id).next_by_code(
                "privacy.breach.notice") or "/"
        return notices

    def write(self, vals):
        if vals.get("responsible_id") and "officer_email" not in vals:
            officer, email = self._designation_of(self.env["res.partner"].browse(vals["responsible_id"]))
            vals = dict(vals, officer_partner_id=officer.id or False, officer_email=email or False)
        if self._breach_content_fields().intersection(vals):
            sent = self.filtered(lambda n: n.state != "draft")
            if sent:
                raise UserError(_(
                    "Notice %s has already been sent: its content no "
                    "longer changes. Create an update.", sent[0].display_name))
        if self._breach_system_fields().intersection(vals) and not self.env.su:
            raise UserError(_("The number, version, sending and "
                              "acknowledgement are recorded by the system "
                              "only."))
        return super().write(vals)

    def unlink(self):
        if self.filtered(lambda n: n.state != "draft"):
            raise UserError(_("A sent notice is kept: only a draft can be "
                              "deleted."))
        return super().unlink()

    # --- Les versions -----------------------------------------------------------------
    def action_new_version(self):
        """Une mise à jour : la même numérotation, la version suivante, le contenu repris."""
        self.ensure_one()
        if self.state == "draft":
            raise UserError(_("A draft is corrected directly."))
        self.check_access("write")
        self.browse().check_access("create")
        root = self.root_id or self
        pending = self.search([("root_id", "=", root.id), ("state", "=", "draft")], limit=1)
        if not pending:
            last = self.search([("name", "=", self.name), ("company_id", "=", self.company_id.id)]
                               + self._version_scope_domain(), order="version desc", limit=1)
            # La mise à jour part de la DERNIÈRE version, pas de celle sur laquelle on a cliqué,
            # et relit la désignation du responsable, qui a pu changer depuis.
            officer, email = self._designation_of(last.responsible_id)
            pending = last.sudo().with_context(clean_context(self.env.context)).copy({
                "name": last.name, "version": last.version + 1, "stage": "update",
                "root_id": root.id, "previous_id": last.id,
                "officer_partner_id": officer.id or False,
                "officer_email": email or False,
            }).sudo(False)
        return {
            "type": "ir.actions.act_window", "res_model": self._name, "res_id": pending.id,
            "view_mode": "form", "target": "current",
        }

    # --- L'envoi ----------------------------------------------------------------------
    def _check_ready_to_send(self):
        self.ensure_one()
        if self.state != "draft":
            raise UserError(_("Notice %s has already been sent.", self.display_name))
        responsible = self.responsible_id
        # Une organisation ou un particulier, pourvu que la fiche soit sa propre entité : un
        # contact rattaché sous une autre fiche ferait partir l'avis chez un tiers.
        # (`_` et non `self.env._` : comme ses voisins, ce refus se lit dans la langue du
        # compte même sans langue au contexte.)
        if responsible.commercial_partner_id != responsible:
            raise UserError(_(
                "The controller of a notice is the client itself, an "
                "organization or an individual, never a contact attached to "
                "another record: %(contact)s is attached to %(parent)s. "
                "Check its record before sending.",
                contact=responsible.display_name,
                parent=responsible.commercial_partner_id.display_name))
        missing = []
        no_address = not email_normalize(self.officer_email or "")
        if no_address:
            missing.append(_("the designated receiving address"))
        if self.notice_type == "report":
            if not (self.report_period_from and self.report_period_to):
                missing.append(_("the report period"))
            if not self.report_line_ids:
                missing.append(_("at least one line of blocked attempts"))
        else:
            if not (self.circumstances or "").strip():
                missing.append(_("the circumstances"))
            if not self.discovered_at:
                missing.append(_("when we observed it"))
            if self.notice_type == "breach":
                if not self.nature:
                    missing.append(_("the nature"))
                if not ((self.pi_description or "").strip() or (self.pi_unknown_reason or "").strip()):
                    missing.append(_("the information involved, or why it "
                                     "cannot be described yet"))
        if missing:
            message = _("Before sending %(avis)s, the following is "
                        "missing: %(liste)s.",
                        avis=self.display_name, liste=", ".join(missing))
            if no_address:
                # Dire OÙ elle se saisit, et qu'elle ne se devine pas.
                message += "\n\n" + _(
                    "The receiving address is the one designated on the "
                    "record of %(client)s, under the \"Privacy (Law 25)\" "
                    "tab, in \"Designated receiving address\". A Privacy "
                    "Manager enters it there. It is never taken from the "
                    "general email of the record: without a designation, "
                    "the notice is not sent.",
                    client=responsible.display_name)
            raise UserError(message)

    def action_send(self):
        """Signer, figer le PDF et son empreinte, l'envoyer à l'adresse désignée."""
        # Les créations qui suivent tournent en sudo et héritent du contexte de l'appelant :
        # un `default_headers` (copie cachée), `default_state` (faux « envoyé ») ou
        # `default_public` (PDF public) y passerait. Contexte nettoyé, et valeurs explicites
        # pour ce qui compte, parce qu'un `ir.default` personnel passerait encore.
        self = self.with_context(clean_context(self.env.context))
        self.check_access("write")  # un lecteur n'envoie pas, quel que soit le chemin
        template = self.env.ref("privacy_breach_notice.mail_template_breach_notice")
        for notice in self:
            # L'adresse est celle que la fiche du responsable désigne AU MOMENT de l'envoi, pas une
            # adresse retapée dans l'avis : la confirmation dit « adresse de réception désignée ».
            officer, designated = self._designation_of(notice.responsible_id)
            notice.write({"officer_partner_id": officer.id or False, "officer_email": designated or False})
            notice._check_ready_to_send()
            user = self.env.user
            email = email_normalize(notice.officer_email)
            notice.sudo().write({
                "signer_id": user.id,
                "signer_title": user.partner_id.function or False,
                "sent_at": fields.Datetime.now(),
                "sent_to": email,
            })
            pdf, _ctype = self.env["ir.actions.report"].sudo()._render_qweb_pdf(
                "privacy_breach_notice.action_report_breach_notice", notice.ids)
            digest = hashlib.sha256(pdf).hexdigest()
            attachment = self.env["ir.attachment"].sudo().create({
                "name": f"{notice.name}-v{notice.version}.pdf",
                "raw": pdf, "mimetype": "application/pdf", "type": "binary",
                "res_model": notice._name, "res_id": notice.id, "res_field": False,
                "public": False, "access_token": False,
            })
            notice.sudo().write(dict(
                OTP_FIELDS_RESET, pdf_attachment_id=attachment.id, content_sha256=digest,
                ack_token=secrets.token_urlsafe(32)))
            marker = f"__accuse-{secrets.token_hex(16)}__"
            mail_id = template.with_context(breach_ack_marker=marker).send_mail(notice.id, email_values={
                **notice._breach_neutral_recipients(),
                "email_to": email, "email_cc": False, "recipient_ids": [(6, 0, [])],
                "headers": False, "state": "outgoing", "scheduled_date": False,
                "attachment_ids": [(6, 0, attachment.ids)], "auto_delete": False,
                "record_company_id": notice.company_id.id,
            })
            # 🔴 Le gabarit n'a rendu qu'un marqueur ; le vrai lien d'accusé n'entre que dans le corps
            # envoyé (`mail.mail.body_html`, réservé au système). Le message lisible dans le chatter,
            # lui, garde le marqueur : aucun lecteur de l'avis ne peut accuser à la place du client.
            mail = self.env["mail.mail"].sudo().browse(mail_id)
            if (mail.body_html or "").count(marker) != 1:
                # Un gabarit modifié qui ne rend plus le lien : l'avis ne part pas sans moyen
                # d'en accuser réception, plutôt que de partir et rester « envoyé » en silence.
                raise UserError(_("The email template must render the "
                                  "acknowledgement link once, and only "
                                  "once: the notice is not sent."))
            mail.write({"body_html": mail.body_html.replace(marker, notice.sudo().ack_token)})
            notice.sudo().write({"mail_id": mail_id, "state": "sent"})
            notice.message_post(
                body=Markup(_("<p>Notice sent to <b>%(to)s</b>, signed by "
                              "%(who)s.<br/>SHA-256 fingerprint of the "
                              "PDF: <code>%(sha)s</code></p>")) % {
                    "to": email, "who": user.name, "sha": digest},
                message_type="comment", subtype_xmlid="mail.mt_note")
        return True

    def _pdf_intact(self):
        """Le PDF conservé est-il toujours celui dont on a figé l'empreinte ?"""
        self.ensure_one()
        notice = self.sudo()
        if not (notice.pdf_attachment_id and notice.content_sha256):
            return False
        digest = hashlib.sha256(notice.pdf_attachment_id.raw or b"").hexdigest()
        return _same(digest, notice.content_sha256)

    def _notify_get_recipients(self, message, msg_vals=False, **kwargs):
        """Ne notifier que les destinataires nommés du message et les abonnés de l'avis. Un module
        de transfert (`mail_partner_forwarding`) ajoutait le « transfert » de chaque destinataire,
        une adresse que le rôle « Création de contacts » pose sur n'importe quelle fiche, et lui
        envoyait jusqu'aux notes internes."""
        recipients = super()._notify_get_recipients(message, msg_vals, **kwargs)
        message_su = message.sudo()
        allowed = set(message_su.partner_ids.ids) | set(self.sudo().message_partner_ids.ids)
        # Copie et copie cachée de `mail_composer_cc_bcc`, sur le message ou passées par le compositeur.
        for fname in ("recipient_cc_ids", "recipient_bcc_ids"):
            if fname in message_su._fields:
                allowed |= set(message_su[fname].ids)
        if self.env.context.get("is_from_composer"):
            for key in ("partner_cc_ids", "partner_bcc_ids"):
                allowed |= set(getattr(self.env.context.get(key), "ids", None) or [])
        return [r for r in recipients if r.get("id") in allowed]

    def _message_receive_bounce(self, email, partner):
        """Un rebond se reçoit par la passerelle, en système ; un faux rebond déposé par RPC ne
        marque pas le courriel officiel comme rejeté."""
        self.env["mail.message"]._breach_check_register(self.ids)
        return super()._message_receive_bounce(email, partner)

    def _breach_neutral_recipients(self):
        """Ni copie ni copie cachée, même par un défaut personnel (`ir.default`) du signataire."""
        fields_ = self.env["mail.mail"]._fields
        vals = {f: [(5, 0, 0)] for f in ("recipient_cc_ids", "recipient_bcc_ids") if f in fields_}
        vals.update({f: False for f in ("email_bcc",) if f in fields_})
        return vals

    def message_update(self, msg_dict, update_vals=None):
        """La passerelle bascule en OdooBot APRÈS cet appel, qui porte encore l'appelant : la
        réception (fetchmail, en système) passe ; `message_process` appelé par RPC, que tout
        utilisateur authentifié peut faire, ne fait pas entrer un faux courriel au fil."""
        self.env["mail.message"]._breach_check_register(self.ids)
        return super().message_update(msg_dict, update_vals=update_vals)

    def _message_update_content(self, message, *args, **kwargs):
        """Le fil est un registre : son auteur même ne réécrit ni ne vide une note (« Avis envoyé…
        empreinte », « Codes réarmés »), y compris pendant le délai de `mail_post_defer`."""
        if not self.env["mail.message"]._breach_register_actor_is_system():
            raise UserError(_("A message in a breach notice's thread "
                              "cannot be edited: add a note that corrects "
                              "it."))
        return super()._message_update_content(message, *args, **kwargs)

    def message_post(self, **kwargs):
        """Une réponse qui cite le courriel porte le lien d'accusé : il ne doit pas entrer dans le
        fil, que tout lecteur de l'avis lit et que la fédération transmet."""
        if len(self) == 1 and kwargs.get("body"):
            token = self.sudo().ack_token
            body = kwargs["body"]
            if token and token in str(body):
                kwargs["body"] = Markup(str(body).replace(token, "…")) if isinstance(body, Markup) \
                    else str(body).replace(token, "…")
        return super().message_post(**kwargs)

    def _ack_url(self):
        """L'adresse d'accusé, avec un MARQUEUR à la place du jeton : voir ACK_PLACEHOLDER."""
        self.ensure_one()
        marker = self.env.context.get("breach_ack_marker") or ACK_PLACEHOLDER
        return f"{self.get_base_url()}/privacy/breach/{self.id}/{marker}"

    def _check_ack_token(self, token):
        self.ensure_one()
        return _same(self.sudo().ack_token, token)

    # --- Le code à usage unique ---------------------------------------------------------
    def _ack_code_hash(self, code):
        return hashlib.sha256(f"{self.sudo().ack_token or ''}:{code}".encode()).hexdigest()

    def _ack_masked_address(self):
        local, _sep, domain = (self.sudo().sent_to or "").partition("@")
        return f"{local[:1]}***@{domain}" if domain else ""

    def _ack_send_code(self):
        """Envoyer un code à l'adresse où l'avis est parti. Rend un message pour la page."""
        self.ensure_one()
        notice = self.sudo()
        if notice.state != "sent":
            return _("This notice is no longer awaiting acknowledgement.")
        now = fields.Datetime.now()
        if notice.ack_otp_last_sent and (now - notice.ack_otp_last_sent).total_seconds() < OTP_RESEND:
            return _("A code was just sent: wait a minute before "
                     "requesting another.")
        if notice.ack_otp_count >= OTP_MAX_CODES:
            return _("Too many codes requested for this notice: contact "
                     "the person to reach.")
        code = f"{secrets.randbelow(10 ** 6):06d}"
        # Le code d'avant reste bon jusqu'à son expiration : une personne qui reclique pendant que
        # le premier courriel tarde ne doit pas se voir refuser celui qu'elle finit par recevoir.
        notice.write({
            "ack_otp_prev_hash": notice.ack_otp_hash, "ack_otp_prev_expiry": notice.ack_otp_expiry,
            "ack_otp_hash": notice._ack_code_hash(code), "ack_otp_attempts": 0,
            "ack_otp_expiry": now + timedelta(seconds=OTP_TTL), "ack_otp_last_sent": now,
            "ack_otp_count": notice.ack_otp_count + 1,
        })
        # Le code n'est que dans `mail.mail.body_html`, réservé au système. Le courriel reste
        # rattaché à l'avis et n'est pas supprimé : son suivi (mail_tracking) suit alors les droits
        # de l'avis au lieu de devenir un orphelin lisible par tous, et son message lisible porte
        # un texte neutre, jamais le code.
        mail = self.env["mail.mail"].sudo().with_context(clean_context(self.env.context)).create({
            "subject": _("Code to acknowledge receipt of notice %s", notice.display_name),
            "email_from": notice.company_id.partner_id.email_formatted or notice.company_id.email or False,
            **notice._breach_neutral_recipients(),
            "email_to": notice.sent_to, "email_cc": False, "recipient_ids": [(6, 0, [])],
            "reply_to": notice.contact_user_id.email_formatted or False,
            "body_html": Markup(_("<p>Your code to acknowledge receipt of "
                                  "notice %(avis)s: "
                                  "<b>%(code)s</b></p><p>It is valid for "
                                  "thirty minutes and works only once.</p>")) % {"avis": notice.display_name, "code": code},
            "model": notice._name, "res_id": notice.id, "auto_delete": False, "state": "outgoing",
            "headers": False, "message_type": "email_outgoing", "record_company_id": notice.company_id.id,
        })
        # Le système réécrit le message lisible (le registre refuse cette réécriture à tout autre).
        message = mail.mail_message_id.with_user(SUPERUSER_ID)
        message.write({"body": Markup(_("<p>Acknowledgement code sent to "
                                        "%s.</p>")) % notice._ack_masked_address()})
        message.flush_recordset(["body"])
        cron = self.env.ref("mail.ir_cron_mail_scheduler_action", raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()  # envoyer maintenant, pas au prochain passage du cron
        return _("A code has just been sent to %s.", notice._ack_masked_address())

    def _ack_verify_code(self, code):
        """Vérifier le code. Rend (vrai/faux, message). N'élève pas : le compteur d'essais doit
        rester écrit même quand l'accusé échoue ensuite."""
        self.ensure_one()
        notice = self.sudo()
        code = (code or "").strip()
        if not code:
            return False, _("Request a code, then enter it.")
        now = fields.Datetime.now()
        valides = [h for h, exp in ((notice.ack_otp_hash, notice.ack_otp_expiry),
                                    (notice.ack_otp_prev_hash, notice.ack_otp_prev_expiry))
                   if h and exp and exp >= now]
        if not valides:
            return False, _("This code has expired: request a new one.")
        if notice.ack_otp_attempts >= OTP_MAX_ATTEMPTS:
            return False, _("Too many attempts for this code: request a "
                            "new one.")
        digest = notice._ack_code_hash(code)
        if not any(_same(digest, h) for h in valides):
            notice.write({"ack_otp_attempts": notice.ack_otp_attempts + 1})
            return False, _("Incorrect code.")
        notice.write({"ack_otp_hash": False, "ack_otp_expiry": False,
                      "ack_otp_prev_hash": False, "ack_otp_prev_expiry": False})
        return True, ""

    def action_reset_ack_codes(self):
        """Réarmer l'accusé par code : quelqu'un qui détient le lien a pu épuiser les codes."""
        self.check_access("write")
        for notice in self.filtered(lambda n: n.state == "sent"):
            notice.sudo().write(OTP_FIELDS_RESET)
            notice.message_post(body=_("Acknowledgement codes re-armed."), message_type="comment",
                                subtype_xmlid="mail.mt_note")
        return True

    # --- L'accusé ---------------------------------------------------------------------
    def _record_ack(self, name, title, sha256, channel, ip=None, user_agent=None):
        """Consigner l'accusé. Rend False si l'avis était déjà accusé.

        L'empreinte accusée doit être celle du PDF envoyé : un accusé ne vaut que pour
        le texte que la personne a eu sous les yeux.
        """
        self.ensure_one()
        notice = self.sudo()
        if notice.state == "acknowledged":
            return False
        if notice.state != "sent":
            raise UserError(_("This notice has not been sent."))
        name = (name or "").strip()[:120]
        if not name:
            raise UserError(_("The name of the person acknowledging "
                              "receipt is required."))
        if not _same(sha256, notice.content_sha256):
            raise UserError(_("The acknowledged fingerprint is not that "
                              "of the notice sent."))
        if not notice._pdf_intact():
            raise UserError(_("The stored PDF no longer matches the "
                              "notice sent: an acknowledgement cannot "
                              "cover a text that can no longer be shown."))
        now = fields.Datetime.now()
        notice.write({
            "ack_at": now, "ack_name": name, "ack_title": (title or "").strip()[:120] or False,
            "ack_sha256": sha256, "ack_ip": (ip or "")[:64] or False,
            "ack_user_agent": (user_agent or "")[:255] or False,
            "ack_channel": channel, "state": "acknowledged",
        })
        notice.message_post(
            body=Markup(_("<p><b>%(name)s</b>%(title)s acknowledged "
                          "receipt of the notice on %(when)s (server "
                          "time, UTC).<br/>Acknowledged fingerprint: "
                          "<code>%(sha)s</code></p>")) % {
                "name": name, "title": f", {notice.ack_title}," if notice.ack_title else "",
                "when": fields.Datetime.to_string(now), "sha": sha256},
            message_type="comment", subtype_xmlid="mail.mt_note",
            author_id=self.env.ref("base.partner_root").id,
            partner_ids=notice.signer_id.partner_id.ids)
        return True


class PrivacyBreachNoticeReportLine(models.Model):
    _name = "privacy.breach.notice.report.line"
    _description = "Line of the attempts report"
    _order = "notice_id, sequence, id"

    notice_id = fields.Many2one("privacy.breach.notice", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    category = fields.Char(string="Category", required=True,
                           help="For example: refused logins to one of "
                                "the client's accounts, attempted "
                                "exploitation of its instance.")
    count = fields.Integer(string="Count")
    note = fields.Char(string="Detail")

    def write(self, vals):
        notices = self.notice_id
        if vals.get("notice_id"):
            notices |= self.env["privacy.breach.notice"].browse(vals["notice_id"])
        if not self.env.su and notices.filtered(lambda n: n.state != "draft"):
            raise UserError(_("The report of a sent notice no longer changes."))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        notices = self.env["privacy.breach.notice"].browse(
            [v.get("notice_id") for v in vals_list if v.get("notice_id")])
        if not self.env.su and notices.filtered(lambda n: n.state != "draft"):
            raise UserError(_("The report of a sent notice no longer changes."))
        lines = super().create(vals_list)
        # `default_notice_id` du contexte ne passe pas par `vals` : on juge le résultat.
        if not self.env.su and lines.notice_id.filtered(lambda n: n.state != "draft"):
            raise UserError(_("The report of a sent notice no longer changes."))
        return lines

    def unlink(self):
        if not self.env.su and self.notice_id.filtered(lambda n: n.state != "draft"):
            raise UserError(_("The report of a sent notice no longer changes."))
        return super().unlink()
