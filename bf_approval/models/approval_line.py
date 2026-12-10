"""La réponse d'une personne à une demande d'approbation.

Une ligne par personne : c'est la ligne de l'Excel. L'approbateur est un
contact, qu'il ait un compte ou non. Ceux qui ont un compte interne répondent
dans Odoo et reçoivent une activité ; les autres répondront par un lien à leur
nom (`access_token`), qui ne s'affiche à personne.

Le lien : `/approbation/<ligne>/<jeton>`, voir controllers/main.py. Le
courriel qui le porte n'est rattaché à aucune fiche (`model` vide) : rattaché à
la ligne, son `mail.message` serait lisible par tous ceux qui voient la ligne,
les autres approbateurs compris, et le jeton d'un invité avec lui.
"""
import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import timedelta

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import formataddr

from .marque import marque

_logger = logging.getLogger(__name__)

DECISIONS = [
    ("pending", "Awaited"),
    ("approved", "Approved"),
    ("changes", "Changes requested"),
]
#: Le motif est la parole de l'approbateur : lui seul l'écrit.
CHAMPS_APPROBATEUR = {"comment"}
#: Composer le tour de table : le demandeur, un gestionnaire.
CHAMPS_COMPOSITION = {"partner_id", "required", "sequence"}
#: Ce qui ne bouge plus quand la réponse est donnée (l'ordre d'affichage, si).
CHAMPS_FIGES = {"partner_id", "required"}
#: Ce que seuls le lien et le serveur écrivent : la trace de la réponse par
#: lien, les relances, le code par courriel.
CHAMPS_DU_LIEN = {"invited_email", "answered_through", "answer_ip",
                  "answer_user_agent",
                  "link_opened_on", "reminder_count", "last_reminder_on",
                  "code_hash", "code_sent_on", "code_attempts",
                  "code_send_count", "code_verified_on"}
#: Ce qu'une ligne neuve porte vide : le reste vient des gestes.
CHAMPS_SYSTEME_LIGNE = {"decision_date", "decided_by_id", "activity_id",
                        "invited_on"} | CHAMPS_DU_LIEN

GROUPE_GESTION = "bf_approval.group_bf_approval_manager"

# Le code par courriel (patron de bf_sign) : 6 chiffres, 10 minutes, 5 essais
# par code, 30 secondes entre deux envois, 10 codes au plus par ligne (contre
# l'inondation de la boîte de l'invité).
CODE_LONGUEUR = 6
CODE_DUREE = 600
CODE_ESSAIS = 5
CODE_DELAI_RENVOI = 30
CODE_ENVOIS_MAX = 10
#: Le plafond des envois se rouvre une heure après le dernier : sinon un
#: courrier lent, ou un lien transféré qui brûle les envois, bloquait
#: l'invité pour de bon.
CODE_FENETRE_ENVOIS = 3600

RELANCE_JOURS = 3
RELANCE_MAX = 3


class BfApprovalLine(models.Model):
    _name = "bf.approval.line"
    _description = "Approver"
    _order = "request_id desc, sequence, id"
    _rec_name = "partner_id"

    request_id = fields.Many2one("bf.approval.request", required=True,
                                 ondelete="cascade", index=True,
                                 string="Request")
    sequence = fields.Integer(default=10)
    partner_id = fields.Many2one(
        "res.partner", string="Approver", required=True, index=True,
        help="A colleague or an outside guest: an account is not needed.")
    user_id = fields.Many2one(
        "res.users", string="User", compute="_compute_user_id", store=True,
        index=True,
        help="The approver's internal account, when they have one. They "
             "answer in Odoo; the others answer through a personal link.")
    is_external = fields.Boolean(string="Outside guest",
                                 compute="_compute_user_id", store=True)
    required = fields.Boolean(
        default=True,
        help="Unchecked, the answer is asked for but does not hold the "
             "request back.")
    decision = fields.Selection(DECISIONS, string="Answer", default="pending",
                                required=True, readonly=True, copy=False,
                                index=True)
    decision_date = fields.Datetime(string="Answered on", readonly=True,
                                    copy=False)
    decided_by_id = fields.Many2one(
        "res.users", string="Recorded by", readonly=True, copy=False,
        help="Who clicked. For an outside guest answering by link, empty.")
    comment = fields.Text(
        string="Reason", copy=False,
        help="Required for a request for changes: say what must change.")
    invited_on = fields.Datetime(string="Asked on", readonly=True,
                                 copy=False)
    activity_id = fields.Many2one("mail.activity", readonly=True, copy=False,
                                  ondelete="set null")
    access_token = fields.Char(
        copy=False, readonly=True, index=True, groups="base.group_system",
        default=lambda self: str(uuid.uuid4()))

    # ------------------------------------------------ le lien de l'invité
    email = fields.Char(related="partner_id.email", string="Email")
    invited_email = fields.Char(
        string="Link sent to", readonly=True, copy=False,
        help="The address the personal link was sent to. Reminders and "
             "codes go there only: changing the contact's address does not "
             "redirect them. To use a new address, send the link again: the "
             "previous link then stops working.")
    answered_through = fields.Selection(
        [("odoo", "In Odoo"), ("link", "Personal link")],
        string="Answered through", readonly=True, copy=False)
    answer_ip = fields.Char(string="Answer IP address", readonly=True,
                            copy=False, groups=GROUPE_GESTION)
    answer_user_agent = fields.Char(string="Answer browser", readonly=True,
                                    copy=False, groups=GROUPE_GESTION)
    link_opened_on = fields.Datetime(
        string="Link opened on", readonly=True, copy=False,
        help="First time the personal link was opened. Some mail filters "
             "open links to check them: this date may come from them.")
    reminder_count = fields.Integer(string="Reminders", readonly=True,
                                    copy=False)
    last_reminder_on = fields.Datetime(string="Last reminder", readonly=True,
                                       copy=False)
    code_hash = fields.Char(readonly=True, copy=False,
                            groups="base.group_system")
    code_sent_on = fields.Datetime(readonly=True, copy=False,
                                   groups="base.group_system")
    code_attempts = fields.Integer(readonly=True, copy=False,
                                   groups="base.group_system")
    code_send_count = fields.Integer(readonly=True, copy=False,
                                     groups="base.group_system")
    code_verified_on = fields.Datetime(
        string="Code checked on", readonly=True, copy=False,
        help="Last time the outside guest typed the code emailed to them.")

    # La demande, recopiée pour le tableau de suivi (filtres, regroupements).
    request_state = fields.Selection(related="request_id.state", store=True,
                                     string="Request status")
    request_reference = fields.Char(related="request_id.reference")
    res_name = fields.Char(related="request_id.res_name", string="Record")
    res_model_name = fields.Char(related="request_id.res_model_name",
                                 string="Record type")
    deadline = fields.Date(related="request_id.deadline", store=True)
    requester_id = fields.Many2one(related="request_id.requester_id",
                                   store=True)
    company_id = fields.Many2one(related="request_id.company_id", store=True)
    waiting_days = fields.Integer(
        string="Days waiting", compute="_compute_waiting_days",
        help="Days since this person was asked, while their answer is "
             "awaited.")
    is_mine = fields.Boolean(compute="_compute_is_mine",
                             search="_search_is_mine")
    can_answer = fields.Boolean(
        compute="_compute_is_mine",
        help="True for the named person, on an ongoing request, while their "
             "answer is awaited.")

    _sql_constraints = [
        ("une_ligne_par_personne", "unique (request_id, partner_id)",
         "This person is already an approver of this request."),
    ]

    @api.depends("partner_id", "partner_id.user_ids.share",
                 "partner_id.user_ids.active")
    def _compute_user_id(self):
        for rec in self:
            # Archivés compris : un collègue parti reste un collègue. Compté
            # externe, il recevait un lien à l'adresse d'un ex-employé.
            internes = rec.partner_id.sudo().with_context(
                active_test=False).user_ids.filtered(lambda u: not u.share)
            rec.user_id = internes[:1]
            rec.is_external = not internes

    @api.depends("invited_on", "decision")
    def _compute_waiting_days(self):
        maintenant = fields.Datetime.now()
        for rec in self:
            if rec.decision == "pending" and rec.invited_on:
                rec.waiting_days = (maintenant - rec.invited_on).days
            else:
                rec.waiting_days = 0

    @api.depends("user_id", "decision", "request_id.state")
    @api.depends_context("uid")
    def _compute_is_mine(self):
        for rec in self:
            rec.is_mine = rec.user_id == self.env.user
            rec.can_answer = bool(
                rec.is_mine and rec.decision == "pending"
                and rec.request_id.state == "in_progress")

    def _search_is_mine(self, operator, value):
        if operator not in ("=", "!=") or not isinstance(value, bool):
            raise UserError(_("Unsupported search."))
        positif = (operator == "=") == value
        return [("user_id", "=" if positif else "!=", self.env.uid)]

    # ------------------------------------------------------------ droits
    @api.model_create_multi
    def create(self, vals_list):
        lignes = super().create(vals_list)
        if not self.env.su:
            # Contrôlé sur les lignes créées, pas sur `vals` : un
            # `default_decision` du contexte ne figure pas dans `vals`. En
            # sudo : les champs du code ne se lisent pas autrement.
            if lignes.sudo().filtered(
                    lambda l: l.decision != "pending" or any(
                        l[champ] for champ in CHAMPS_SYSTEME_LIGNE)):
                raise AccessError(self._message_par_les_boutons())
            # Le jeton ne vient jamais de l'appelant : il deviendrait le lien
            # personnel de quelqu'un d'autre.
            for ligne in lignes.sudo():
                ligne.access_token = str(uuid.uuid4())
            if lignes.filtered(
                    lambda l: l.comment and l.user_id != self.env.user):
                raise AccessError(self._message_motif_a_soi())
            lignes.request_id._verifier_composition()
        fermees = lignes.request_id.filtered(
            lambda r: r.state not in ("draft", "in_progress"))
        if fermees:
            raise UserError(_("A closed request no longer changes."))
        lignes._verifier_societe()
        envoyees = lignes.filtered(
            lambda l: l.request_id.state == "in_progress")
        envoyees._inviter()
        # Une boucle et non une compréhension : `_()` lit la langue dans le
        # cadre de l'appelant (même piège que bf_document_approval).
        traces = []
        for ligne in envoyees:
            traces.append((ligne.request_id, _(
                "%(auteur)s added %(qui)s to the approvers.",
                auteur=self.env.user.name,
                qui=ligne.partner_id.display_name)))
        envoyees._tracer(traces)
        return lignes

    def write(self, vals):
        if self.env.su or not self:
            return super().write(vals)
        changes = self._champs_changes(vals)
        if changes & ({"decision", "decision_date", "decided_by_id",
                       "invited_on", "activity_id", "access_token",
                       "request_id"} | CHAMPS_DU_LIEN):
            raise AccessError(self._message_par_les_boutons())
        hors_champ = changes - CHAMPS_APPROBATEUR - CHAMPS_COMPOSITION
        if hors_champ:
            raise AccessError(_(
                "These fields of an approver line cannot be written "
                "directly: %(champs)s.",
                champs=", ".join(sorted(hors_champ))))
        if self.request_id.filtered(
                lambda r: r.state not in ("draft", "in_progress")):
            raise UserError(_("A closed request no longer changes."))
        if "comment" in changes:
            if self.filtered(lambda l: l.user_id != self.env.user):
                raise AccessError(self._message_motif_a_soi())
            if self.filtered(lambda l: l.decision != "pending"):
                raise UserError(_(
                    "An answer given no longer changes, nor does its "
                    "reason."))
        if changes & CHAMPS_COMPOSITION:
            self.request_id._verifier_composition()
            if changes & CHAMPS_FIGES:
                self._refuser_si_reponse_donnee()
        traces = self._traces_avant_ecriture(vals, changes)
        anciens = {l.id: l.partner_id for l in self}
        res = super().write(vals)
        if "partner_id" in changes:
            self._verifier_societe()
            # Un nouveau jeton pour la nouvelle personne : l'ancienne a reçu
            # le lien de la ligne et répondrait à sa place.
            # Le motif aussi : c'était la parole de la personne remplacée.
            for ligne in self.sudo():
                ligne.write(dict(
                    {champ: False for champ in CHAMPS_DU_LIEN},
                    comment=False, access_token=str(uuid.uuid4())))
            envoyees = self.filtered(
                lambda l: l.request_id.state == "in_progress")
            envoyees.activity_id.sudo().unlink()
            envoyees._inviter()
            for ligne in self:
                ligne.request_id._desabonner(anciens[ligne.id])
        if "required" in changes:
            self.request_id._exiger_une_reponse_requise()
        self._tracer(traces)
        if changes & CHAMPS_FIGES:
            self.request_id._recalculer_etat()
        return res

    def unlink(self):
        demandes = self.request_id
        traces = []
        if not self.env.su:
            demandes._verifier_composition()
            self._refuser_si_reponse_donnee()
            if demandes.filtered(
                    lambda r: r.state not in ("draft", "in_progress")):
                raise UserError(_("A closed request no longer changes."))
            for ligne in self.filtered(
                    lambda l: l.request_id.state == "in_progress"):
                traces.append((ligne.request_id, _(
                    "%(auteur)s removed %(qui)s from the approvers.",
                    auteur=self.env.user.name,
                    qui=ligne.partner_id.display_name)))
        partenaires = [(l.request_id, l.partner_id) for l in self.sudo()]
        self.sudo().activity_id.unlink()
        res = super().unlink()
        self._tracer(traces)
        for demande, partenaire in partenaires:
            if demande.exists():
                demande._desabonner(partenaire)
        if not self.env.su:
            demandes.exists()._exiger_une_reponse_requise()
        # Retirer la dernière personne qui manquait peut conclure la demande.
        demandes.exists()._recalculer_etat()
        return res

    def _champs_changes(self, vals):
        """Les champs que `vals` change vraiment sur au moins une ligne.

        Le client web renvoie parfois une valeur inchangée (la poignée de tri
        renumérote toute la liste) : refuser un geste vide bloquerait
        l'approbateur qui enregistre son motif.
        """
        changes = set()
        for nom, valeur in vals.items():
            champ = self._fields.get(nom)
            if champ is None:
                changes.add(nom)
                continue
            for ligne in self:
                nouvelle = champ.convert_to_record(
                    champ.convert_to_cache(valeur, ligne), ligne)
                if ligne[nom] != nouvelle:
                    changes.add(nom)
                    break
        return changes

    def _verifier_societe(self):
        """Un collègue répond dans Odoo : il doit avoir la société de la
        demande, sinon il reçoit une activité sur une demande qu'il ne peut
        pas ouvrir."""
        for ligne in self.sudo():
            utilisateur = ligne.user_id
            if utilisateur and ligne.request_id.company_id \
                    not in utilisateur.company_ids:
                raise UserError(_(
                    "%(qui)s has no access to %(societe)s, the company of "
                    "this request.", qui=utilisateur.name,
                    societe=ligne.request_id.company_id.name))

    def _refuser_si_reponse_donnee(self):
        donnees = self.filtered(lambda l: l.decision != "pending")
        if donnees:
            raise UserError(_(
                "%(qui)s has answered: the line can no longer be removed "
                "and no longer changes person or required status. To start "
                "over, start a new round.",
                qui=", ".join(donnees.mapped("partner_id.display_name"))))

    def _message_par_les_boutons(self):
        return _("An answer cannot be edited directly: the named person "
                 "gives it with the Approve and Request changes buttons.")

    def _message_motif_a_soi(self):
        return _("The reason belongs to the person who answers: no one "
                 "else writes it for them.")

    def _traces_avant_ecriture(self, vals, changes):
        """Ce qui affaiblit le verrou d'une ligne en attente, une fois la
        demande envoyée : remplacer la personne, rendre sa réponse
        facultative."""
        traces = []
        auteur = self.env.user.name
        nouveau = self.env["res.partner"].sudo().browse(
            self._fields["partner_id"].convert_to_cache(
                vals["partner_id"], self)
        ) if "partner_id" in changes else None
        for ligne in self.sudo().filtered(
                lambda l: l.request_id.state == "in_progress"):
            if nouveau is not None and ligne.partner_id != nouveau:
                traces.append((ligne.request_id, _(
                    "%(auteur)s replaced %(avant)s with %(apres)s among "
                    "the approvers.", auteur=auteur,
                    avant=ligne.partner_id.display_name,
                    apres=nouveau.display_name or "")))
            if "required" in changes and ligne.required \
                    and not vals["required"]:
                traces.append((ligne.request_id, _(
                    "%(auteur)s made the answer of %(qui)s optional: it no "
                    "longer holds the request back.", auteur=auteur,
                    qui=ligne.partner_id.display_name)))
        return traces

    def _tracer(self, traces):
        """Écrit au fil de la demande, au nom de qui a fait le geste."""
        auteur = self.env.user.partner_id.id
        for demande, corps in traces:
            demande.sudo().message_post(body=corps, author_id=auteur,
                                        subtype_xmlid="mail.mt_note")

    # --------------------------------------------------------- invitation
    def _inviter(self):
        """Demander la réponse. Un collègue reçoit une activité à son nom ;
        il la retrouve dans sa liste de choses à faire et le tableau de suivi
        la montre."""
        self._verifier_courriel()
        maintenant = fields.Datetime.now()
        for ligne in self.sudo():
            ligne.invited_on = maintenant
            if not ligne.user_id:
                ligne.invited_email = ligne.partner_id.email_normalized
                ligne._inviter_externe()
                continue
            demande = ligne.request_id
            ligne.activity_id = demande.activity_schedule(
                "mail.mail_activity_data_todo",
                date_deadline=demande.deadline or fields.Date.context_today(
                    ligne),
                summary=_("Approve: %(quoi)s", quoi=demande.name),
                user_id=ligne.user_id.id)

    # ------------------------------------------------------------ la réponse
    def _verifier_peut_repondre(self):
        self.ensure_one()
        if not self.env.su and self.user_id != self.env.user:
            raise AccessError(_(
                "This answer belongs to %(qui)s: no one else can give it "
                "for them.", qui=self.partner_id.display_name))
        if self.request_id.state != "in_progress":
            raise UserError(_("This request is not waiting for answers."))
        if self.decision != "pending":
            raise UserError(_(
                "An answer given no longer changes. To start over, the "
                "requester starts a new round."))

    def _repondre(self, decision, commentaire=None, par_lien=False, ip=None,
                  agent=None, canal=None):
        """La réponse, d'où qu'elle vienne. `par_lien` : le contrôleur du
        lien personnel, en sudo, après avoir vérifié le jeton (et le code si
        la demande l'exige). `canal` : un autre canal externe, déclaré par un
        pont (« signature »), qui écrit sa phrase au fil
        (`_phrase_de_reponse`)."""
        self.ensure_one()
        if decision not in ("approved", "changes"):
            raise UserError(_("Unknown answer."))
        auteur = self.env.user
        self._verifier_peut_repondre()
        demande = self.request_id
        motif = (commentaire or self.comment or "").strip()
        if decision == "changes" and not motif:
            raise UserError(_(
                "A request for changes without a reason cannot be acted "
                "on: say what must change."))
        vals = {"decision": decision,
                "decision_date": fields.Datetime.now(),
                "decided_by_id": auteur.id if not auteur._is_public()
                else False,
                "answered_through": canal or ("link" if par_lien
                                              else "odoo")}
        if par_lien:
            vals.update(answer_ip=(ip or "")[:64],
                        answer_user_agent=(agent or "")[:512])
        if commentaire:
            vals["comment"] = commentaire
        self.sudo().write(vals)
        # L'activité tombe sans « activité faite » au fil : la réponse s'y
        # écrit déjà, une fois.
        self.sudo().activity_id.unlink()
        quoi = _("approved") if decision == "approved" \
            else _("requested changes")
        motif = f" {motif}" if motif else ""
        if canal:
            corps = self._phrase_de_reponse(canal, quoi, motif)
        elif par_lien and not auteur._is_public() \
                and auteur.partner_id != self.partner_id:
            # Une session ouverte (un collègue) qui se sert du lien d'un
            # invité : le fil dit qui a consigné, pas « l'invité ».
            corps = _("%(auteur)s recorded, through the personal link of "
                      "%(qui)s: %(quoi)s.%(motif)s", auteur=auteur.name,
                      qui=self.partner_id.display_name, quoi=quoi,
                      motif=motif)
        elif par_lien:
            corps = _("%(qui)s %(quoi)s, through their personal link."
                      "%(motif)s", qui=self.partner_id.display_name,
                      quoi=quoi, motif=motif)
        elif auteur.partner_id == self.partner_id:
            corps = _("%(qui)s %(quoi)s.%(motif)s",
                      qui=self.partner_id.display_name, quoi=quoi,
                      motif=motif)
        else:
            # Seul un code serveur en sudo arrive ici. Le fil ne prête pas la
            # parole : il dit qui a consigné.
            corps = _("%(auteur)s recorded, for %(qui)s: %(quoi)s.%(motif)s",
                      auteur=auteur.name, qui=self.partner_id.display_name,
                      quoi=quoi, motif=motif)
        demande.sudo().message_post(
            body=corps, author_id=self.partner_id.id,
            subtype_xmlid="mail.mt_note")
        demande._recalculer_etat()
        return True

    def _phrase_de_reponse(self, canal, quoi, motif):
        """La phrase du fil pour une réponse venue d'un canal de pont."""
        self.ensure_one()
        return _("%(qui)s %(quoi)s.%(motif)s",
                 qui=self.partner_id.display_name, quoi=quoi, motif=motif)

    def action_approve(self):
        return self._repondre("approved")

    def action_request_changes(self):
        """Avec un motif déjà écrit sur la ligne, la réponse part ; sinon une
        petite fenêtre le demande. L'approbateur n'écrit pas la demande : il
        ne peut donc pas saisir son motif dans le formulaire de la demande."""
        self.ensure_one()
        if (self.comment or "").strip():
            return self._repondre("changes")
        self._verifier_peut_repondre()
        return {
            "type": "ir.actions.act_window",
            "name": _("Request changes"),
            "res_model": "bf.approval.answer",
            "view_mode": "form",
            "target": "new",
            "context": {"default_line_id": self.id},
        }

    # ------------------------------------------------------ lien personnel
    def _canal_externe(self):
        """Comment un invité externe répond : « link », la page de ce module.
        Un module pont en ajoute d'autres (`bf_approval_sign` : la
        signature) ; la page du lien, les relances et le renvoi ne servent
        alors que les lignes du canal « link »."""
        self.ensure_one()
        return "link"

    def _verifier_courriel(self):
        """Un invité externe reçoit son lien par courriel : sans adresse, il
        attendrait une réponse qu'il ne peut pas donner."""
        sans = self.sudo().filtered(
            lambda l: not l.user_id and not l.partner_id.email_normalized)
        if sans:
            raise UserError(_(
                "%(qui)s has no valid email address: an outside guest "
                "receives their personal link by email. Add the address on "
                "the contact, or remove them from the approvers.",
                qui=", ".join(sans.mapped("partner_id.display_name"))))

    def _url_lien(self):
        self.ensure_one()
        ligne = self.sudo()
        return (f"{ligne.request_id.get_base_url()}/approbation/"
                f"{ligne.id}/{ligne.access_token}")

    def _marque(self):
        self.ensure_one()
        return marque(self.sudo().request_id.company_id)

    def _langue_invite(self):
        """La langue du courriel et de la page : celle de l'invité, à défaut
        celle du demandeur, pourvu qu'elle soit installée."""
        self.ensure_one()
        installees = [code for code, _nom
                      in self.env["res.lang"].get_installed()]
        ligne = self.sudo()
        for lang in (ligne.partner_id.lang,
                     ligne.request_id.requester_id.lang):
            if lang in installees:
                return lang
        return installees[0] if installees else "en_US"

    def _envoyer_courriel(self, xmlid, force=False, contexte=None):
        """Un courriel à l'invité, à l'adresse où son lien est parti.

        Détaché de toute fiche (`model` vide) : ni la ligne ni la demande ne
        le voient dans leur fil, ni personne qui les lit. Et créé sous le
        superutilisateur : Odoo laisse lire un message à son `create_uid`,
        même sans fiche, et en sudo celui-ci restait l'auteur du geste. Le
        demandeur lisait donc le jeton de l'invité et pouvait répondre à sa
        place."""
        gabarit = self.env.ref(xmlid).with_user(SUPERUSER_ID)
        if contexte:
            gabarit = gabarit.with_context(**contexte)
        for ligne in self.sudo():
            if not ligne.invited_email:
                _logger.warning("bf_approval: ligne %s sans adresse "
                                "d'invitation, rien n'est envoyé", ligne.id)
                continue
            gabarit.send_mail(ligne.id, force_send=force, email_values={
                "model": False,
                "res_id": False,
                "author_id": ligne.request_id.company_id.partner_id.id,
                "email_to": formataddr((ligne.partner_id.name or "",
                                        ligne.invited_email)),
                "recipient_ids": [],
            })

    def _inviter_externe(self):
        """L'invitation d'un invité externe (en sudo, `invited_email` posé) :
        ici, son lien personnel. Un pont la remplace pour son canal."""
        self._envoyer_lien("bf_approval.mail_template_approval_invite")

    def _envoyer_lien(self, xmlid):
        self._envoyer_courriel(xmlid)

    def _relancer(self, manuel=False):
        maintenant = fields.Datetime.now()
        for ligne in self.sudo():
            ligne._envoyer_lien("bf_approval.mail_template_approval_reminder")
            ligne.write({"reminder_count": ligne.reminder_count + 1,
                         "last_reminder_on": maintenant})
            if manuel:
                corps = _("%(auteur)s sent the personal link again to "
                          "%(qui)s.", auteur=self.env.user.name,
                          qui=ligne.partner_id.display_name)
            else:
                corps = _("Reminder emailed to %(qui)s.",
                          qui=ligne.partner_id.display_name)
            ligne.request_id.message_post(body=corps,
                                          subtype_xmlid="mail.mt_note")

    def action_resend_link(self):
        """Le demandeur renvoie le lien d'un invité qui ne le trouve plus."""
        self.request_id._verifier_composition()
        for ligne in self:
            if ligne.user_id:
                raise UserError(_(
                    "%(qui)s answers in Odoo, from their activity: they have "
                    "no personal link.", qui=ligne.partner_id.display_name))
            if ligne.request_id.state != "in_progress" \
                    or ligne.decision != "pending":
                raise UserError(_(
                    "Only an awaited answer, on an ongoing request, is "
                    "chased."))
            # Une adresse changée depuis l'envoi : quiconque modifie le
            # contact (le demandeur compris) recevrait le lien et répondrait
            # à la place de l'invité. Un gestionnaire en répond.
            avant = ligne.sudo().invited_email
            apres = ligne.partner_id.email_normalized
            if avant and apres != avant \
                    and not self.env.user.has_group(GROUPE_GESTION):
                raise AccessError(_(
                    "The address of %(qui)s changed since the link was sent "
                    "(%(avant)s, now %(apres)s). Only an approvals manager "
                    "sends it to a new address: otherwise whoever edits the "
                    "contact would receive it.",
                    qui=ligne.partner_id.display_name, avant=avant,
                    apres=apres or "-"))
        self._verifier_courriel()
        # En un seul appel : un pont contrôle TOUTES les lignes avant le
        # premier envoi (un courriel parti ne se reprend pas au rollback).
        self.sudo()._renvoyer_externe()
        return True

    def _renvoyer_externe(self):
        """Renvoyer à un invité externe (en sudo, gardes passées) : ici, son
        lien personnel. Un pont la remplace pour son canal."""
        for ligne in self:
            nouvelle = ligne.partner_id.email_normalized
            vals = {"code_send_count": 0}  # le demandeur débloque le code
            if nouvelle != ligne.invited_email:
                # Adresse corrigée : un nouveau lien, et l'ancien ne vaut
                # plus rien (il est peut-être chez un inconnu).
                vals.update(access_token=str(uuid.uuid4()),
                            invited_email=nouvelle, code_hash=False,
                            code_sent_on=False, code_attempts=0)
                ligne.request_id.message_post(body=_(
                    "%(auteur)s sent a new personal link to %(qui)s at "
                    "%(adresse)s: the previous link no longer works.",
                    auteur=self.env.user.name,
                    qui=ligne.partner_id.display_name, adresse=nouvelle),
                    subtype_xmlid="mail.mt_note")
            ligne.write(vals)
            ligne._relancer(manuel=True)

    @api.model
    def _parametre_entier(self, cle, defaut):
        valeur = self.env["ir.config_parameter"].sudo().get_param(cle)
        try:
            return max(int(valeur), 0) if valeur not in (None, False, "") \
                else defaut
        except (TypeError, ValueError):
            return defaut

    @api.model
    def _cron_relancer(self):
        """Relancer les invités externes dont la réponse manque.

        Une relance tous les `bf_approval.reminder_interval_days` jours (3)
        depuis l'invitation ou la relance précédente, au plus
        `bf_approval.reminder_max` (3). Les collègues ont leur activité."""
        jours = max(self._parametre_entier(
            "bf_approval.reminder_interval_days", RELANCE_JOURS), 1)
        plafond = self._parametre_entier("bf_approval.reminder_max",
                                         RELANCE_MAX)
        seuil = fields.Datetime.now() - timedelta(days=jours)
        lignes = self.sudo().search([
            ("decision", "=", "pending"),
            ("request_state", "=", "in_progress"),
            ("user_id", "=", False),
            ("request_id.send_reminders", "=", True),
            ("reminder_count", "<", plafond),
            ("invited_on", "<=", seuil),
        ]).filtered(lambda l: (l.last_reminder_on or l.invited_on) <= seuil
                    and l.invited_email and l._canal_externe() == "link")
        lignes._relancer()
        if lignes:
            _logger.info("bf_approval: %s relance(s) envoyée(s).",
                         len(lignes))
        return True

    # -------------------------------------------------- code par courriel
    def _code_exige(self):
        self.ensure_one()
        return bool(self.sudo().request_id.require_code)

    def _code_hacher(self, code):
        # Lié au jeton de la ligne : le même code ne vaut rien ailleurs.
        return hashlib.sha256(
            f"{code}:{self.sudo().access_token}".encode()).hexdigest()

    def _code_envoyer(self):
        """Un code neuf, dont seule l'empreinte est gardée. Rend False au
        plafond des envois ou pendant le délai entre deux envois."""
        self.ensure_one()
        ligne = self.sudo()
        maintenant = fields.Datetime.now()
        if not ligne.invited_email:
            return False
        if ligne.code_sent_on and (
                maintenant - ligne.code_sent_on).total_seconds() \
                >= CODE_FENETRE_ENVOIS:
            ligne.code_send_count = 0
        if ligne.code_send_count >= CODE_ENVOIS_MAX:
            return False
        if ligne.code_sent_on and (
                maintenant - ligne.code_sent_on).total_seconds() \
                < CODE_DELAI_RENVOI:
            return False
        code = "".join(secrets.choice("0123456789")
                       for _i in range(CODE_LONGUEUR))
        ligne.write({"code_hash": self._code_hacher(code),
                     "code_sent_on": maintenant,
                     "code_attempts": 0,
                     "code_send_count": ligne.code_send_count + 1})
        self._envoyer_courriel("bf_approval.mail_template_approval_code",
                               force=True,
                               contexte={"bf_approval_code": code})
        return True

    def _code_verifier(self, code):
        """Vrai pour un bon code, pas expiré, essais non épuisés. Un code ne
        sert qu'une fois."""
        self.ensure_one()
        ligne = self.sudo()
        if not ligne.code_hash or not ligne.code_sent_on:
            return False
        if (fields.Datetime.now() - ligne.code_sent_on).total_seconds() \
                > CODE_DUREE:
            return False
        if ligne.code_attempts >= CODE_ESSAIS:
            return False
        saisi = "".join((code or "").split())
        if hmac.compare_digest(ligne.code_hash.encode(),
                               self._code_hacher(saisi).encode()):
            ligne.write({"code_hash": False,
                         "code_verified_on": fields.Datetime.now()})
            return True
        ligne.write({"code_attempts": ligne.code_attempts + 1})
        return False
