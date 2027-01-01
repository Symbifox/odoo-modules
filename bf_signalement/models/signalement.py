# -*- coding: utf-8 -*-
import logging

from dateutil.relativedelta import relativedelta

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import email_normalize
from odoo.tools.misc import clean_context

_logger = logging.getLogger(__name__)

# Ce que la réception écrit. Le reste (qui signale, ce qui est signalé, qui est
# visé) est un constat figé à l'envoi : un dossier qui se réécrit ne prouve rien.
CHAMPS_DE_LA_RECEPTION = {"state", "responsable_id", "mot_de_cloture"}

# Durée de conservation après la clôture (LNT, art. 81.19 : au moins deux ans).
CONSERVATION = relativedelta(years=2)

NATURES = [
    ("harcelement", "Psychological or sexual harassment"),
    ("violence", "Violence or threat"),
    ("discrimination", "Discrimination"),
    ("sante_securite", "Health and safety"),
    ("ethique", "Ethics or misconduct"),
    ("autre", "Something else"),
]
IDENTITES = [
    ("nomme", "In my name"),
    ("confidentiel", "Confidential"),
]
ETATS = [
    ("recu", "Received"),
    ("en_cours", "Being handled"),
    ("clos", "Closed"),
]
MISES_EN_PAGE = ("bluefox_branding.bf_mail_layout", "mail.mail_notification_light")

# 🔴 Les courriels du canal portent ces deux en-têtes internes. `X-BF-Sans-Suivi` : les
# modules maison qui recopient les envois (historique courriel de `bf_email_management`)
# ne les recopient pas. `X-BF-Signalement` : à l'envoi, ce module efface les relevés que
# `mail_tracking` aurait créés (lisibles par tout le personnel une fois le courriel effacé).
ENTETES = {"X-BF-Sans-Suivi": "1", "X-BF-Signalement": "1"}


class Signalement(models.Model):
    """Un signalement : une situation, un comportement, un problème.

    La Loi sur les normes du travail (art. 81.19) demande à l'employeur une façon
    de signaler, une personne qui reçoit, le suivi, la confidentialité, et la
    conservation des documents pendant au moins deux ans. Le module porte le
    chemin ; la politique reste celle de l'employeur (lien réglé par société).

    🔴 La personne qui signale ne lit JAMAIS ce dossier, même le sien : elle
    signale par un assistant qui crée le dossier en superutilisateur, et elle
    suit son signalement sur un accusé à part (`bf.signalement.recu`). Lire le
    dossier lui ouvrirait les notes et les échanges de la réception (fuite n° 3
    du babillard).

    🔴 Tout ce qui s'écrit au nom du système s'écrit en SUPERUSER (`with_user`),
    pas en `sudo()` : `sudo()` garde l'uid, et un `mail.message` ou une activité
    créés sous l'uid de la personne qui signale se lisent par elle
    (`create_uid`), ou portent son adresse en en-tête.
    """

    _name = "bf.signalement"
    _description = "Report"
    _order = "create_date desc, id desc"
    # ⚠️ `mail.activity.mixin` et pas seulement `mail.thread` : une activité posée
    # sur un modèle sans le mixin fait tomber le tableau des activités.
    _inherit = ["mail.thread", "mail.activity.mixin"]

    name = fields.Char("Reference", compute="_compute_name", store=True)
    company_id = fields.Many2one(
        "res.company", string="Company", required=True, readonly=True,
        default=lambda s: s.env.company)
    auteur_id = fields.Many2one(
        "res.users", string="Reported by", required=True, readonly=True,
        ondelete="restrict")
    identite = fields.Selection(
        IDENTITES, string="Identity", required=True, readonly=True,
        default="nomme",
        help="Confidential: the reception knows who reported, but nothing is "
             "revealed to the person reported or to anyone else without the "
             "agreement of the person who reported.")
    nature = fields.Selection(NATURES, string="Nature", required=True, readonly=True)
    # 🔴 `restrict` : effacer la fiche ou l'utilisateur de la personne visée mettait le
    # champ à vide en SQL, sans trace, et la personne n'était plus écartée.
    personne_visee_employee_id = fields.Many2one(
        "hr.employee", string="Person concerned (record)", readonly=True,
        ondelete="restrict")
    personne_visee_nom = fields.Char(
        "Person concerned", readonly=True,
        help="The name as it was when the report was sent.")
    personne_visee_user_id = fields.Many2one(
        "res.users", string="User concerned", readonly=True,
        ondelete="restrict",
        help="Frozen when the report is sent. This person never receives "
             "nor reads the report, even if they are in the reception.")
    personne_visee_texte = fields.Char("Other person concerned", readonly=True)
    faits = fields.Text("What happened", required=True, readonly=True)
    date_faits = fields.Date("When", readonly=True)
    temoins = fields.Text("Witnesses", readonly=True)

    state = fields.Selection(
        ETATS, string="State", default="recu", required=True, tracking=True)
    responsable_id = fields.Many2one(
        "res.users", string="Designated person", tracking=True,
        domain="[('id', 'in', reception_user_ids)]")
    reception_user_ids = fields.Many2many(
        "res.users", string="Who may handle it", compute="_compute_reception_user_ids")
    mot_de_cloture = fields.Text(
        "Closing word",
        help="Written for the person who reported: it is what they read on "
             "their receipt when the report is closed. Notes and exchanges "
             "of the reception stay here.")
    date_cloture = fields.Date("Closed on", readonly=True, copy=False)
    recours_externe = fields.Boolean(
        "Sent to the external recourse", readonly=True, copy=False,
        help="Nobody in the reception could receive this report: it went to "
             "the external recourse address of the company.")
    recours_echec = fields.Boolean(
        "External recourse failed", readonly=True, copy=False,
        help="The email to the external recourse could not leave. It was "
             "discarded, content included; it will be retried.")
    sans_destinataire = fields.Boolean(
        "No recipient", readonly=True, copy=False,
        help="Nobody could receive this report: no reception member other "
             "than the people involved, and no external recourse address.")
    levee_consentie = fields.Boolean(
        "Name may be shared", readonly=True, copy=False,
        help="The person who reported agreed, from their receipt, to their "
             "name being shared with the people involved.")
    date_levee = fields.Datetime("Agreed on", readonly=True, copy=False)
    recours_fige = fields.Char(
        "External recourse at sending", readonly=True, copy=False,
        help="The external recourse address as it was when the report was "
             "sent. A later change of the setting never reaches this report.")
    admin_avise = fields.Boolean(
        "Administration told", readonly=True, copy=False,
        help="The administration was told once that this report waits for a "
             "recipient. The hourly pass does not tell it again.")
    recu_id = fields.Many2one(
        "bf.signalement.recu", string="Receipt", readonly=True, copy=False,
        ondelete="set null")

    # ------------------------------------------------------------------
    # Nom, contraintes
    # ------------------------------------------------------------------

    @api.depends("create_date")
    def _compute_name(self):
        """Un nom qui ne dit rien : ni la nature, ni qui, ni qui est visé.

        La mise en page des courriels et les activités impriment le nom de
        l'enregistrement : un nom neutre ferme la fuite partout à la fois.
        """
        for sig in self:
            numero = sig._origin.id or sig.id
            sig.name = (_("Report no. %s", numero) if isinstance(numero, int)
                        else _("Report"))

    def _compute_reception_user_ids(self):
        for sig in self:
            sig.reception_user_ids = sig._reception() if sig.id else False

    @api.constrains("state", "mot_de_cloture")
    def _check_mot_de_cloture(self):
        """La personne qui a signalé lit quelque chose à la clôture, jamais un vide."""
        for sig in self:
            if sig.state == "clos" and not (sig.mot_de_cloture or "").strip():
                raise ValidationError(_(
                    "Write the closing word before closing: it is what the "
                    "person who reported reads on their receipt."))

    @api.constrains("responsable_id")
    def _check_responsable(self):
        for sig in self:
            if sig.responsable_id and sig.responsable_id not in sig._reception():
                raise ValidationError(_(
                    "The designated person must be in the reception, and "
                    "cannot be the person who reported nor the person "
                    "concerned."))

    # ------------------------------------------------------------------
    # Création : le constat
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        """Seul le superutilisateur crée un dossier : l'assistant, au nom de la personne.

        L'ACL refuse déjà la création au personnel ; cette garde tient aussi
        pour la réception, qui n'a pas à fabriquer un signalement au nom d'un
        autre.
        """
        if not self.env.su:
            raise AccessError(_("A report is sent through the report dialog."))
        # 🔴 Le contexte de l'appel suit `with_user` : un `default_message_follower_ids`
        # ou un `default_state` passé par RPC à l'assistant remplissait les champs que
        # `vals` venait de vider, en superutilisateur.
        self = self.with_context(clean_context(self.env.context))
        Employe = self.env["hr.employee"].sudo()
        for vals in vals_list:
            if not vals.get("auteur_id"):
                raise UserError(_("A report needs the person who reports."))
            permis = {"auteur_id", "company_id", "identite", "nature",
                      "personne_visee_employee_id", "personne_visee_texte",
                      "faits", "date_faits", "temoins"}
            for champ in set(vals) - permis:
                vals.pop(champ)
            # Le constat : la personne visée est figée à l'envoi. Une fiche
            # d'employé qui change d'utilisateur ensuite ne détourne pas le dossier.
            employe = Employe.browse(vals.get("personne_visee_employee_id")).exists()
            vals["personne_visee_employee_id"] = employe.id or False
            vals["personne_visee_user_id"] = employe.user_id.id or False
            vals["personne_visee_nom"] = employe.name or False
            # 🔴 Le recours est FIGÉ à l'envoi : une administration visée qui y mettait
            # sa propre adresse recevait au passage horaire suivant les dossiers en
            # attente qui la visent.
            societe = self.env["res.company"].sudo().browse(vals.get("company_id")).exists()
            vals["recours_fige"] = (societe.bf_signalement_recours_email or "").strip() or False
        # ⚠️ `mail_create_nosubscribe` : personne n'est abonné d'office, pas même
        # le superutilisateur.
        signalements = super(
            Signalement, self.with_context(mail_create_nosubscribe=True)
        ).create(vals_list)
        for sig in signalements:
            sig.recu_id = self.env["bf.signalement.recu"].sudo().create(sig._valeurs_du_recu(creation=True))
        signalements._acheminer()
        return signalements

    def _valeurs_du_recu(self, creation=False):
        self.ensure_one()
        valeurs = {
            "state": self.state,
            "mot_de_cloture": self.mot_de_cloture if self.state == "clos" else False,
            "date_cloture": self.date_cloture,
            "recours_externe": self.recours_externe,
            "sans_destinataire": self.sans_destinataire and not self.recours_externe,
        }
        if creation:
            valeurs.update({
                "name": self.name,
                "user_id": self.auteur_id.id,
                "company_id": self.company_id.id,
                "identite": self.identite,
                "nature": self.nature,
                "faits": self.faits,
                "date_faits": self.date_faits,
            })
        return valeurs

    # ------------------------------------------------------------------
    # Traitement par la réception
    # ------------------------------------------------------------------

    def write(self, vals):
        """La réception traite le dossier ; elle ne réécrit pas le constat.

        🔴 `readonly` ne garde que l'écran : par RPC, on pouvait changer qui
        signale ou qui est visé, sans trace.
        """
        if not self.env.su:
            interdits = set(vals) - CHAMPS_DE_LA_RECEPTION
            if interdits:
                raise AccessError(_(
                    "A report is handled, it is not rewritten. Fields refused: "
                    "%s.", ", ".join(sorted(interdits))))
            # Ce qu'on a dit à la personne ne se réécrit pas en silence : on rouvre.
            if ("mot_de_cloture" in vals and vals.get("state", "clos") == "clos"
                    and any(sig.state == "clos" for sig in self)):
                raise UserError(_("Reopen the report to change its closing word."))
        avant = {sig.id: sig.state for sig in self}
        res = super().write(vals)
        if "state" in vals:
            for sig in self:
                if sig.state == avant.get(sig.id):
                    continue
                if sig.state == "clos":
                    super(Signalement, sig.sudo()).write(
                        {"date_cloture": fields.Date.context_today(sig)})
                elif sig.date_cloture:
                    super(Signalement, sig.sudo()).write({"date_cloture": False})
        if {"state", "mot_de_cloture"} & set(vals):
            # En superutilisateur : sous l'uid de la réception, `write_uid` de
            # l'accusé donnait son nom à la personne qui a signalé.
            for sig in self.with_user(SUPERUSER_ID):
                sig.recu_id.write(sig._valeurs_du_recu())
            changes = self.filtered(lambda s: s.state != avant.get(s.id))
            changes._prevenir_auteur()
        return res

    def unlink(self):
        """Un dossier se conserve deux ans après sa clôture.

        La garde vaut pour tous les chemins d'effacement, superutilisateur compris ;
        elle ne tient pas contre un superutilisateur qui réécrit d'abord la date de
        clôture (le superutilisateur passe aussi la garde du constat).
        """
        limite = fields.Date.context_today(self) - CONSERVATION
        for sig in self.sudo():
            if sig.state != "clos" or not sig.date_cloture or sig.date_cloture > limite:
                raise UserError(_(
                    "A report is kept at least two years after it is closed "
                    "(Act respecting labour standards, s. 81.19)."))
        return super().unlink()

    def action_prendre_en_charge(self):
        self.write({"state": "en_cours", "responsable_id": self.env.uid})
        return True

    def action_clore(self):
        self.write({"state": "clos"})
        return True

    def action_rouvrir(self):
        self.write({"state": "en_cours"})
        return True

    # ------------------------------------------------------------------
    # Qui reçoit
    # ------------------------------------------------------------------

    def _eligibles(self, users):
        """Parmi `users`, qui peut recevoir ce dossier.

        🔴 Jamais la personne visée, même à la réception : elle apprendrait le
        motif et le nom de qui s'est plaint. Jamais la personne qui signale non
        plus : elle lirait son dossier.
        """
        self.ensure_one()
        sig = self.sudo()
        # L'utilisateur figé à l'envoi ET celui de la fiche aujourd'hui : une fiche
        # sans compte à l'envoi peut en recevoir un ensuite.
        exclus = (sig.auteur_id | sig.personne_visee_user_id
                  | sig.personne_visee_employee_id.user_id)
        return users.filtered(
            lambda u: u.active and not u.share
            and sig.company_id in u.company_ids
        ) - exclus

    def _reception(self):
        self.ensure_one()
        # La liste de la SOCIÉTÉ du dossier, et le groupe qui donne l'accès : avoir
        # accès à une société ne suffit pas.
        groupe = self.env.ref("bf_signalement.group_signalement_reception")
        return self._eligibles(self.sudo().company_id.bf_signalement_reception_ids
                               & groupe.sudo().users)

    def _expediteur(self):
        """L'adresse d'envoi : celle de la société, jamais une personne."""
        self.ensure_one()
        societe = self.sudo().company_id
        return (societe.email_formatted
                or societe.alias_domain_id.default_from_email
                or self.env.ref("base.partner_root").email_formatted)

    @api.model
    def _mise_en_page(self):
        for xmlid in MISES_EN_PAGE:
            if self.env.ref(xmlid, raise_if_not_found=False):
                return xmlid
        return False

    def _envoyer(self, gabarit_xmlid, enregistrement, destinataires=None, email_to=None,
                 immediat=False, reply_to=None, societe=None):
        """Un courriel du système, hors de tout dossier et de tout chatter.

        🔴 Créé en superutilisateur, signé par la société, rattaché à AUCUN
        document (`model` et `res_id` vides) et effacé à l'envoi : il ne se lit
        ni par la personne qui a déclenché l'envoi (`create_uid`), ni par qui
        lit le dossier, ni dans un chatter. Rend le `mail.mail` créé.
        """
        gabarit = self.env.ref(gabarit_xmlid, raise_if_not_found=False)
        if not gabarit:
            return self.env["mail.mail"]
        # `societe` explicite : un avis de réglage (réception, recours) n'a pas de
        # dossier, et la société courante n'est pas forcément celle qu'on règle.
        societe = societe or self.sudo().company_id or self.env.company
        valeurs = {
            "model": False, "res_id": False,
            "email_from": self._expediteur() if self else (
                societe.email_formatted or societe.alias_domain_id.default_from_email
                or self.env.ref("base.partner_root").email_formatted),
            "author_id": societe.partner_id.id,
            # Un envoi immédiat s'efface ici, après avoir lu son état : Odoo
            # efface aussi un courriel à l'adresse invalide, et l'échec ne se
            # lirait plus.
            "auto_delete": not immediat,
            "headers": repr(ENTETES),
            # Rien d'autre que ce que le canal décide : un Cc ou une pièce jointe
            # ajoutés au gabarit (qui peut l'éditer) ne partent pas.
            "email_cc": False,
            "attachment_ids": [(5, 0, 0)],
            "attachments": [],
        }
        if reply_to:
            valeurs["reply_to"] = reply_to
        if destinataires is not None:
            valeurs.update({"recipient_ids": [(6, 0, destinataires.ids)], "email_to": False})
        if email_to:
            valeurs.update({"email_to": email_to, "recipient_ids": [(5, 0, 0)]})
        langue = societe.partner_id.lang
        # Contexte NETTOYÉ : un `default_headers` ou `default_reply_to` de l'appelant
        # passait à chaque `mail.mail` créé dans la requête.
        # `with_company` : la mise en page prend la société du document
        # (`company_id`) et, à défaut (un avis de réglage est rendu sur la société
        # elle-même), la société COURANTE de l'appelant, pas celle qu'on règle.
        mail_id = gabarit.with_user(SUPERUSER_ID).with_company(societe).with_context(
            clean_context(self.env.context), lang=langue).send_mail(
            enregistrement.id, force_send=False, email_values=valeurs,
            email_layout_xmlid=self._mise_en_page())
        mail = self.env["mail.mail"].sudo().browse(mail_id)
        if immediat:
            mail.send(raise_exception=False)
        else:
            self.env.ref("mail.ir_cron_mail_scheduler_action").sudo()._trigger()
        return mail.exists()

    def _acheminer(self):
        """Envoyer chaque dossier à qui peut le recevoir.

        1. La réception de la société, moins les personnes en cause : une
           activité et un courriel qui ne disent RIEN (ni la nature, ni qui).
        2. Sinon l'adresse de recours externe : elle reçoit le signalement
           lui-même, puisqu'elle n'a pas accès ici.
        3. Sinon le dossier est gardé, marqué « sans destinataire », et
           l'administration est avisée, sans le contenu, qu'elle doit désigner
           quelqu'un.
        """
        moi = self.with_user(SUPERUSER_ID)
        for sig in moi:
            reception = sig._reception()
            if reception:
                for personne in reception:
                    # ⚠️ Sans l'avis d'assignation qu'Odoo envoie d'office : ce
                    # second courriel porterait le nom du dossier et la note.
                    sig.with_context(mail_activity_quick_update=True).activity_schedule(
                        "mail.mail_activity_data_todo", user_id=personne.id,
                        summary=_("Report to handle"))
                partenaires = reception.partner_id.filtered("email")
                if partenaires:
                    sig._envoyer("bf_signalement.mail_template_signalement_recu",
                                 sig, destinataires=partenaires)
                sig.write({"sans_destinataire": False, "recours_echec": False,
                           "admin_avise": False})
                continue
            recours = sig.recours_fige
            if recours and sig._adresse_en_cause(recours):
                _logger.warning("Canal de signalement : le recours du dossier %s est "
                                "l'adresse d'une personne en cause ; écarté.", sig.id)
                recours = False
            if recours:
                sig._envoyer_au_recours(recours)
                continue
            sig.write({"sans_destinataire": True})
            _logger.warning("Canal de signalement : le dossier %s n'a personne "
                            "pour le recevoir.", sig.id)
            sig._prevenir_administration()
        for sig in moi:
            sig.recu_id.sudo().write(sig._valeurs_du_recu())

    def _adresse_en_cause(self, adresse):
        """Vrai si `adresse` est celle de la personne visée ou de la personne qui signale."""
        self.ensure_one()
        sig = self.sudo()
        cible = email_normalize(adresse)
        employe = sig.personne_visee_employee_id
        connues = [sig.auteur_id.email, sig.auteur_id.partner_id.email,
                   sig.personne_visee_user_id.email, sig.personne_visee_user_id.partner_id.email,
                   employe.user_id.email, employe.work_email, employe.private_email]
        return bool(cible) and cible in {email_normalize(a) for a in connues if a}

    def _envoyer_au_recours(self, adresse):
        """Le signalement lui-même, à l'adresse externe de la société.

        🔴 Ce courriel porte le contenu. Une file d'envoi se lit par
        l'administration (Réglages > Technique > Courriels), et l'administration
        peut être la personne visée. Il part donc TOUT DE SUITE, et s'il ne part
        pas, il est jeté (contenu compris) et le dossier est marqué pour un
        nouvel essai : jamais un courriel en échec qui attend dans la file.
        """
        self.ensure_one()
        # Répondre va à la personne qui a signalé, jamais à la société : un simple
        # « Répondre » renvoyait le signalement entier dans la boîte de la société.
        mail = self._envoyer("bf_signalement.mail_template_signalement_recours",
                             self, email_to=adresse, immediat=True,
                             reply_to=self.auteur_id.email_formatted or adresse)
        parti = bool(mail) and mail.state == "sent"
        mail.sudo().unlink()
        if not parti:
            self.write({"recours_externe": False, "recours_echec": True,
                        "sans_destinataire": True})
            _logger.warning("Canal de signalement : le recours externe du dossier "
                            "%s n'est pas parti ; courriel jeté, nouvel essai au "
                            "prochain passage.", self.id)
            self._prevenir_administration()
            return False
        self.write({"recours_externe": True, "recours_echec": False,
                    "sans_destinataire": False, "admin_avise": False})
        self.recu_id.sudo().write({"recours_adresse": adresse})
        return True

    def _prevenir_administration(self):
        """Dire à l'administration qu'un dossier attend un destinataire, sans rien de lui.

        Une seule fois par attente : la reprise horaire ne réavise pas (24 courriels
        par jour et par dossier sinon).
        """
        self.ensure_one()
        if self.admin_avise:
            return
        self.write({"admin_avise": True})
        admins = self._eligibles(self.env.ref("base.group_system").sudo().users)
        partenaires = admins.partner_id.filtered("email")
        if partenaires:
            self._envoyer("bf_signalement.mail_template_signalement_sans_destinataire",
                          self, destinataires=partenaires)

    def _prevenir_auteur(self):
        """Un mot à la personne qui a signalé : son signalement a avancé. Rien d'autre."""
        for sig in self.sudo():
            partenaire = sig.auteur_id.partner_id
            if sig.recu_id and partenaire.email:
                sig._envoyer("bf_signalement.mail_template_signalement_suivi",
                             sig.recu_id, destinataires=partenaire)

    @api.model
    def _cron_reacheminer(self):
        """Un dossier resté sans destinataire repart dès que quelqu'un peut le recevoir."""
        en_attente = self.sudo().search([
            ("state", "=", "recu"),
            "|", ("sans_destinataire", "=", True), ("recours_echec", "=", True),
        ])
        # Un dossier ouvert dont toute la réception est partie (et qui n'est pas au
        # recours) repart aussi : sinon il attend une personne qui n'existe plus.
        orphelins = self.sudo().search([
            ("state", "!=", "clos"), ("recours_externe", "=", False),
            ("sans_destinataire", "=", False), ("id", "not in", en_attente.ids),
        ]).filtered(lambda s: not s._reception())
        (en_attente | orphelins)._acheminer()
        return True

    # ------------------------------------------------------------------
    # Confidentialité
    # ------------------------------------------------------------------

    def _consentir_levee(self):
        """La personne qui a signalé accepte que son nom soit partagé. Elle seule."""
        for sig in self.sudo().filtered(lambda s: s.identite == "confidentiel"
                                        and not s.levee_consentie):
            sig.write({"levee_consentie": True, "date_levee": fields.Datetime.now()})
            sig.with_user(SUPERUSER_ID).message_post(
                body=_("The person who reported agreed to their name being "
                       "shared with the people involved."),
                subtype_xmlid="mail.mt_note", message_type="notification")
        return True

    def message_subscribe(self, partner_ids=None, subtype_ids=None):
        """Personne ne s'abonne à un dossier, pas même la réception.

        🔴 Un abonné reçoit chaque échange par courriel ; abonner la personne
        visée, un gestionnaire ou une personne externe leur enverrait le travail
        de la réception. Et la table des abonnés se lit par tout le personnel :
        « le dossier 7 est suivi par Carmen et pas par moi » disait déjà qu'il me
        visait. La réception est prévenue par activité
        et par courriel, sans abonnement. Vaut aussi en superutilisateur, et
        dossier par dossier : il n'y a rien à additionner.
        """
        return True

    def _message_subscribe(self, partner_ids=None, subtype_ids=None, customer_ids=None):
        """🔴 `message_post` abonne l'auteur d'une note par cette méthode PRIVÉE, pas
        par `message_subscribe` : chaque note de la réception créait une ligne
        d'abonné lisible par tout le personnel."""
        return True

    def _notify_get_recipients(self, message, msg_vals, **kwargs):
        """Qui est notifié d'un message du dossier : la réception, dans Odoo seulement.

        🔴 Le chatter publie en `sudo()` (`/mail/message/post`) : une mention, un
        destinataire ajouté ou un Cc passaient la garde de `mail.message`. Ici,
        dernier filet : tout destinataire hors de la réception du dossier est
        retiré, et les autres sont notifiés dans Odoo, jamais par courriel. Un
        courriel de notification se recopie (historique courriel de
        `bf_email_management`) et se relit dans la file d'envoi.
        """
        destinataires = super()._notify_get_recipients(message, msg_vals, **kwargs)
        permis = set()
        for sig in self.sudo():
            permis |= set(sig._reception().partner_id.ids)
        gardes = []
        for destinataire in destinataires:
            if destinataire.get("id") in permis and destinataire.get("uid"):
                gardes.append(dict(destinataire, notif="inbox"))
        return gardes

    def _message_auto_subscribe_followers(self, updated_values, default_subtype_ids):
        # Aucun abonnement déduit d'un champ (responsable, etc.) : la garde
        # ci-dessus décide, explicitement.
        return []
