"""Une demande d'approbation : qui doit se prononcer, sur quoi, et où on en est.

Le besoin : remplacer le tableur de suivi des approbations. Une ligne par personne, sa réponse, sa date, et
quelqu'un qui relance. Ici la demande vit à côté de la fiche qu'elle vise,
n'importe laquelle, et chaque personne donne elle-même sa réponse.

Les choix :

* toute fiche (un seul mécanisme, une seule vue de suivi) ;
* une demande de correction ne ferme pas le tour : chacun rend son avis, la
  demande reste non approuvée tant qu'une demande de correction tient ;
  reprendre = un nouveau tour qui recopie les approbateurs.

Ce qui vient de `bf_document_approval` (1.1.0) et qu'il ne fallait pas
réapprendre : l'avis appartient à la personne nommée, il ne s'écrit jamais
directement, un avis donné ne s'efface pas, et ce qui affaiblit le verrou sur
une ligne en attente s'écrit au fil.
"""
import base64
import hashlib

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

GROUPE_GESTION = "bf_approval.group_bf_approval_manager"

ETATS = [
    ("draft", "Draft"),
    ("in_progress", "In progress"),
    ("approved", "Approved"),
    ("changes_requested", "Changes requested"),
    ("cancelled", "Cancelled"),
]
#: L'état ne s'écrit que par les gestes ; ces champs aussi.
CHAMPS_SYSTEME = {"state", "sent_on", "closed_on", "document_sha256",
                  "reference", "previous_id", "counts_for_lock"}
#: Ce qui ne bouge plus une fois la demande envoyée : on ne change pas la
#: fiche ni le fichier sous les pieds de ceux qui ont déjà répondu.
CHAMPS_FIGES_A_L_ENVOI = {"res_model", "res_id", "document_file",
                          "document_filename", "company_id", "requester_id",
                          "description", "method", "require_code"}
#: Modèles qu'on n'approuve pas : les nôtres, et ce qui ne dure pas.
MODELES_EXCLUS = {"bf.approval.request", "bf.approval.line",
                  "bf.approval.target"}


class BfApprovalRequest(models.Model):
    _name = "bf.approval.request"
    _description = "Approval request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _rec_names_search = ["name", "reference", "res_name"]
    # Un approbateur commente au fil sans pouvoir modifier la demande.
    _mail_post_access = "read"

    reference = fields.Char(readonly=True, copy=False, index=True,
                            default=lambda self: _("New"))
    name = fields.Char(string="Subject", required=True, tracking=True)
    description = fields.Html(
        string="Message to approvers",
        help="What you are asking, and what they should look at.")
    state = fields.Selection(ETATS, string="Status", default="draft",
                             required=True, readonly=True, copy=False,
                             tracking=True, index=True)

    # ------------------------------------------------------- la fiche visée
    res_model = fields.Char(string="Model", index=True, readonly=True)
    res_id = fields.Many2oneReference(string="Record ID",
                                      model_field="res_model", index=True,
                                      readonly=True)
    res_name = fields.Char(
        string="Record", compute="_compute_res_name", store=True,
        help="The record's name when the request was created.")
    res_model_name = fields.Char(string="Record type",
                                 compute="_compute_res_model_name")

    requester_id = fields.Many2one(
        "res.users", string="Requested by", required=True, tracking=True,
        default=lambda self: self.env.user, index=True)
    company_id = fields.Many2one(
        "res.company", required=True, index=True,
        default=lambda self: self.env.company)
    deadline = fields.Date(string="Answer by", tracking=True)
    method = fields.Selection(
        [("click", "Approve or request changes")],
        string="How approvers answer", default="click", required=True,
        help="Approve or request changes: one click, with a reason for a "
             "request for changes.")

    # ------------------------------------------------- invités externes
    require_code = fields.Boolean(
        string="Ask outside guests for a code",
        help="Before answering, an outside guest types a code emailed to "
             "them. A forwarded link then opens nothing for someone else. "
             "Fixed when the request is sent.")
    send_reminders = fields.Boolean(
        string="Remind outside guests", default=True,
        help="Outside guests who have not answered get their link again by "
             "email, a few days apart. Colleagues have their activity.")

    # ------------------------------------------- ce qui est approuvé, figé
    document_file = fields.Binary(
        string="Document", attachment=True, copy=False,
        help="Optional. The file approvers are answering on. It is "
             "fingerprinted when the request is sent and can no longer "
             "change.")
    document_filename = fields.Char(string="File name", copy=False)
    document_sha256 = fields.Char(string="SHA-256", readonly=True,
                                  copy=False)

    sent_on = fields.Datetime(string="Sent on", readonly=True, copy=False)
    closed_on = fields.Datetime(string="Closed on", readonly=True,
                                copy=False)
    previous_id = fields.Many2one(
        "bf.approval.request", string="Previous round", readonly=True,
        copy=False, index=True)
    counts_for_lock = fields.Boolean(
        string="Holds the record", readonly=True, copy=False,
        help="True when the requester could edit the record when asking. "
             "Only such a request can hold back or clear a step of the "
             "record: anyone who can merely read it may still ask for "
             "opinions, without locking or unlocking anything.")

    line_ids = fields.One2many("bf.approval.line", "request_id",
                               string="Approvers", copy=False)

    # ---------------------------------------------------------- compteurs
    required_count = fields.Integer(string="Required answers",
                                    compute="_compute_compteurs", store=True)
    pending_count = fields.Integer(string="Awaited",
                                   compute="_compute_compteurs", store=True)
    approved_count = fields.Integer(string="Approvals",
                                    compute="_compute_compteurs", store=True)
    changes_count = fields.Integer(string="Requests for changes",
                                   compute="_compute_compteurs", store=True)
    progress = fields.Char(string="Answers", compute="_compute_compteurs",
                           store=True,
                           help="Required answers received, out of the "
                                "required answers.")
    can_compose = fields.Boolean(compute="_compute_can_compose")

    # ------------------------------------------------------------ calculs
    @api.depends("reference", "name")
    def _compute_display_name(self):
        # La référence d'abord : deux tours sur la même fiche portent le même
        # objet, et le Suivi regroupe par demande.
        for rec in self:
            rec.display_name = " ".join(
                filter(None, [rec.reference, rec.name])) or False

    @api.depends("res_model", "res_id")
    def _compute_res_name(self):
        for rec in self:
            cible = rec._cible()
            rec.res_name = cible.display_name if cible else False

    @api.depends("res_model")
    def _compute_res_model_name(self):
        for rec in self:
            modele = self.env["ir.model"]._get(rec.res_model) \
                if rec.res_model else False
            rec.res_model_name = modele.name if modele else False

    @api.depends("line_ids.decision", "line_ids.required")
    def _compute_compteurs(self):
        for rec in self:
            lignes = rec.line_ids
            requis = lignes.filtered("required")
            rec.required_count = len(requis)
            rec.pending_count = len(
                requis.filtered(lambda l: l.decision == "pending"))
            rec.approved_count = len(
                lignes.filtered(lambda l: l.decision == "approved"))
            rec.changes_count = len(
                lignes.filtered(lambda l: l.decision == "changes"))
            rec.progress = (
                f"{rec.required_count - rec.pending_count}/{rec.required_count}")

    @api.depends("requester_id")
    @api.depends_context("uid")
    def _compute_can_compose(self):
        for rec in self:
            rec.can_compose = rec._peut_composer()

    # ---------------------------------------------------------- la cible
    def _cible(self):
        """La fiche visée, lue en sudo : son nom s'affiche à des
        approbateurs qui n'y ont pas forcément accès. Vide si elle a disparu."""
        self.ensure_one()
        if not self.res_model or not self.res_id \
                or self.res_model not in self.env:
            return False
        cible = self.env[self.res_model].sudo().browse(self.res_id).exists()
        return cible or False

    def _poster_sur_cible(self, corps):
        """Le fil de la fiche dit aussi où en est l'approbation."""
        for rec in self:
            cible = rec._cible()
            if cible and hasattr(cible, "message_post"):
                cible.message_post(
                    body=corps, author_id=self.env.user.partner_id.id,
                    subtype_xmlid="mail.mt_note")

    def _verifier_cible(self):
        for rec in self:
            if not rec.res_model:
                continue
            if rec.res_model in MODELES_EXCLUS or rec.res_model not in self.env:
                raise UserError(_("An approval cannot be requested on "
                                  "this kind of record."))
            Modele = self.env[rec.res_model]
            if Modele.is_transient() or Modele._abstract:
                raise UserError(_("An approval cannot be requested on "
                                  "this kind of record."))
            if not self.env.su:
                # Demander l'avis des autres sur une fiche qu'on ne peut pas
                # lire, ce serait se servir d'eux pour la lire. Lu AVANT
                # l'existence : sinon le message dit si un id existe.
                Modele.browse(rec.res_id).check_access("read")
            cible = Modele.sudo().browse(rec.res_id).exists()
            if not cible:
                raise UserError(_("The record to approve no longer "
                                  "exists."))
            if "company_id" in cible._fields and cible.company_id \
                    and cible.company_id != rec.company_id:
                raise UserError(_(
                    "The request must belong to the company of the record "
                    "(%(societe)s).", societe=cible.company_id.name))

    # ------------------------------------------------------------- droits
    def _champs_proteges(self):
        """Ce qui ne s'écrit jamais de l'extérieur : les champs système, et
        tout champ calculé sans inverse (compteurs, nom de la fiche…). Un
        calculé stocké en lecture seule s'écrit quand même par RPC, et un
        compteur forgé ferait conclure la demande."""
        return CHAMPS_SYSTEME | {
            nom for nom, champ in self._fields.items()
            if champ.compute and not champ.inverse}

    def _sans_defauts_proteges(self):
        """Le contexte sans `default_state` et consorts : les défauts du
        contexte sont ajoutés APRÈS `vals`, au cœur de `create`, et une
        garde qui ne lit que `vals` les laisse passer."""
        proteges = self._champs_proteges() | {"requester_id"}
        contexte = {cle: valeur for cle, valeur in self.env.context.items()
                    if not (cle.startswith("default_")
                            and cle[len("default_"):] in proteges)}
        return self.with_context(contexte) if len(contexte) != len(
            self.env.context) else self

    @api.model
    def default_get(self, fields_list):
        if self.env.su:
            return super().default_get(fields_list)
        return super(BfApprovalRequest,
                     self._sans_defauts_proteges()).default_get(fields_list)

    def _peut_composer(self):
        """Qui compose la demande et le tour de table : son demandeur, et
        les gestionnaires des approbations. Pas un approbateur : il choisirait
        qui le juge et pourrait retirer celui qui tarde."""
        if self.env.su or self.env.user.has_group(GROUPE_GESTION):
            return True
        return all(rec.requester_id == self.env.user for rec in self.sudo())

    def _verifier_composition(self):
        if not self._peut_composer():
            raise AccessError(_(
                "Only the person who requested the approval, or an "
                "approvals manager, can change this request."))

    @api.model_create_multi
    def create(self, vals_list):
        modele = self
        if not self.env.su:
            modele = self._sans_defauts_proteges()
            proteges = self._champs_proteges()
            for vals in vals_list:
                interdits = set(vals) & proteges
                if interdits:
                    raise AccessError(_(
                        "These fields are set by the request itself: "
                        "%(champs)s.", champs=", ".join(sorted(interdits))))
        sequence = self.env["ir.sequence"].sudo()
        for vals in vals_list:
            vals["reference"] = sequence.next_by_code(
                "bf.approval.request") or _("New")
            self._aligner_societe(vals)
        demandes = super(BfApprovalRequest, modele).create(vals_list)
        if not self.env.su:
            gestion = self.env.user.has_group(GROUPE_GESTION)
            # Contrôlé sur les demandes créées, pas seulement sur `vals`.
            if demandes.filtered(lambda d: d.state != "draft" or d.sent_on
                                 or d.closed_on or d.document_sha256
                                 or d.previous_id):
                raise AccessError(_(
                    "A request is created as a draft; its status is set by "
                    "its own steps."))
            if not gestion and demandes.filtered(
                    lambda d: d.requester_id != self.env.user):
                raise AccessError(_(
                    "You can only request an approval in your own name."))
        demandes._verifier_cible()
        for demande in demandes:
            demande.sudo().counts_for_lock = demande._demandeur_peut_ecrire()
        return demandes

    def _aligner_societe(self, vals):
        """Une demande vit dans la société de la fiche qu'elle vise."""
        modele, ident = vals.get("res_model"), vals.get("res_id")
        if not modele or not ident or modele not in self.env \
                or "company_id" not in self.env[modele]._fields:
            return
        societe = self.env[modele].sudo().browse(ident).exists().company_id
        if societe and not vals.get("company_id"):
            vals["company_id"] = societe.id

    def _demandeur_peut_ecrire(self):
        self.ensure_one()
        cible = self._cible()
        if not cible:
            return False
        if hasattr(cible, "_approval_peut_tenir"):
            # Une fiche qui hérite du mixin dit elle-même qui la tient.
            return cible._approval_peut_tenir(self.requester_id)
        try:
            cible.with_user(self.requester_id).check_access("write")
        except AccessError:
            return False
        return True

    def write(self, vals):
        if self.env.su or not self:
            return super().write(vals)
        interdits = set(vals) & self._champs_proteges()
        if interdits:
            raise AccessError(_(
                "These fields are set by the request itself: %(champs)s.",
                champs=", ".join(sorted(interdits))))
        self._verifier_composition()
        if "requester_id" in vals and not self.env.user.has_group(
                GROUPE_GESTION):
            raise AccessError(_(
                "Only an approvals manager can hand a request over to "
                "someone else."))
        if set(vals) & CHAMPS_FIGES_A_L_ENVOI and self.filtered(
                lambda r: r.state != "draft"):
            raise UserError(_(
                "Once sent, a request no longer changes record, file, "
                "company or requester: approvers have answered on what "
                "they were sent. Start a new round instead."))
        if self.filtered(lambda r: r.state in (
                "approved", "changes_requested", "cancelled")):
            raise UserError(_("A closed request no longer changes."))
        res = super().write(vals)
        if "res_model" in vals or "res_id" in vals:
            self._verifier_cible()
            for demande in self:
                demande.sudo().counts_for_lock = \
                    demande._demandeur_peut_ecrire()
        if "deadline" in vals:
            # Les activités suivent l'échéance de la demande.
            for demande in self.filtered(lambda d: d.state == "in_progress"):
                demande.sudo().line_ids.activity_id.write({
                    "date_deadline": demande.deadline
                    or fields.Date.context_today(demande)})
        return res

    def unlink(self):
        if not self.env.su:
            self._verifier_composition()
            if self.filtered(lambda r: r.state != "draft"):
                raise UserError(_(
                    "A sent request is kept as a record of who answered "
                    "what: cancel it instead."))
        return super().unlink()

    # -------------------------------------------------------------- gestes
    def action_send(self):
        self._verifier_composition()
        for rec in self:
            if rec.state != "draft":
                raise UserError(_("Only a draft request can be sent."))
            if not rec.line_ids.filtered("required"):
                raise UserError(_(
                    "Name at least one approver whose answer is required: "
                    "otherwise the request would be approved by no one."))
            rec.line_ids._verifier_courriel()
            vals = {"state": "in_progress", "sent_on": fields.Datetime.now()}
            if rec.document_file:
                vals["document_sha256"] = hashlib.sha256(
                    base64.b64decode(rec.document_file)).hexdigest()
            rec.sudo().write(vals)
            rec.line_ids._inviter()
            noms = ", ".join(rec.line_ids.mapped("partner_id.display_name"))
            rec.message_post(body=_(
                "Approval requested from %(qui)s.", qui=noms),
                subtype_xmlid="mail.mt_note")
            rec._poster_sur_cible(_(
                "%(ref)s: approval requested from %(qui)s.",
                ref=rec.reference, qui=noms))
        return True

    def action_cancel(self):
        self._verifier_composition()
        for rec in self:
            if rec.state not in ("draft", "in_progress"):
                raise UserError(_(
                    "Only a draft or ongoing request can be cancelled."))
            envoyee = rec.state == "in_progress"
            rec.sudo().write({"state": "cancelled",
                              "closed_on": fields.Datetime.now()})
            rec._retirer_activites()
            if envoyee:
                rec._poster_sur_cible(_(
                    "%(ref)s: approval request cancelled by %(qui)s.",
                    ref=rec.reference, qui=self.env.user.name))
        return True

    def action_new_round(self):
        """Un nouveau tour : mêmes approbateurs, tout en attente.

        La demande d'origine reste telle quelle, avec ses réponses : c'est la
        trace de ce qui a été demandé et de ce qui a été répondu."""
        self.ensure_one()
        self._verifier_composition()
        if self.state not in ("changes_requested", "approved", "cancelled"):
            raise UserError(_(
                "A new round starts from a closed request."))
        nouvelle = self.sudo().copy({
            "name": self.name,
            "requester_id": self.env.user.id,
            "previous_id": self.id,
            "deadline": False,
            "document_file": self.document_file,
            "document_filename": self.document_filename,
        })
        self.env["bf.approval.line"].sudo().create([{
            "request_id": nouvelle.id,
            "partner_id": ligne.partner_id.id,
            "required": ligne.required,
            "sequence": ligne.sequence,
        } for ligne in self.line_ids])
        self.message_post(body=_("New round started: %(ref)s.",
                                 ref=nouvelle.reference),
                          subtype_xmlid="mail.mt_note")
        return nouvelle._action_ouvrir()

    def action_open_record(self):
        self.ensure_one()
        if not self._cible():
            raise UserError(_("The record no longer exists."))
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "view_mode": "form",
            "target": "current",
        }

    def _action_ouvrir(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
        }

    @api.model
    def action_new_for(self, records):
        """« Demander une approbation » depuis le menu Action d'une fiche."""
        if len(records) != 1:
            raise UserError(_(
                "Request an approval on one record at a time."))
        records.check_access("read")
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "view_mode": "form",
            "target": "current",
            "context": {
                "default_res_model": records._name,
                "default_res_id": records.id,
                "default_name": records.display_name,
            },
        }

    @api.model
    def _derniere_pour(self, fiche):
        """La demande qui compte pour une fiche : la plus récente non
        annulée, lancée par quelqu'un qui pouvait modifier la fiche. Sans
        cette condition, quiconque LIT la fiche bloquerait un geste par un
        brouillon, ou le débloquerait en s'approuvant seul. Lue en sudo : le verrou ne dépend pas de qui consulte."""
        fiche.ensure_one()
        return self.sudo().search([
            ("res_model", "=", fiche._name), ("res_id", "=", fiche.id),
            ("state", "!=", "cancelled"), ("counts_for_lock", "=", True),
        ], order="id desc", limit=1)

    # ---------------------------------------------------------- l'état
    def _recalculer_etat(self):
        """L'état se lit sur les réponses requises, jamais ailleurs.

        Tant qu'une réponse requise manque : en cours, même si quelqu'un a
        demandé une correction (le tour continue). Quand plus rien ne manque :
        approuvée s'il n'y a aucune demande de correction, sinon correction
        demandée. Une demande de correction d'une personne facultative bloque
        aussi : elle a été demandée, elle tient.
        """
        for rec in self.filtered(lambda r: r.state == "in_progress"):
            if rec.pending_count:
                continue
            etat = "changes_requested" if rec.changes_count else "approved"
            rec.sudo().write({"state": etat,
                              "closed_on": fields.Datetime.now()})
            rec._retirer_activites()
            if etat == "approved":
                corps = _("%(ref)s: approved by everyone whose answer was "
                          "required.", ref=rec.reference)
            else:
                qui = ", ".join(rec.line_ids.filtered(
                    lambda l: l.decision == "changes"
                ).mapped("partner_id.display_name"))
                corps = _("%(ref)s: changes requested by %(qui)s.",
                          ref=rec.reference, qui=qui)
            rec.message_post(body=corps, subtype_xmlid="mail.mt_note")
            rec._poster_sur_cible(corps)

    def _desabonner(self, partenaire):
        """La personne retirée du tour ne garde pas la vue par l'abonnement
        que son activité lui avait donné."""
        self.ensure_one()
        if partenaire and partenaire != self.requester_id.partner_id \
                and partenaire not in self.line_ids.partner_id:
            self.sudo().message_unsubscribe(partner_ids=partenaire.ids)

    def _exiger_une_reponse_requise(self):
        """Une demande en cours garde au moins une réponse requise : retirer
        tous ceux qui manquent, ou les rendre facultatifs, la ferait
        approuver par personne."""
        for demande in self.filtered(lambda d: d.state == "in_progress"):
            if not demande.line_ids.filtered("required"):
                raise UserError(_(
                    "An ongoing request keeps at least one approver whose "
                    "answer is required: otherwise it would be approved by "
                    "no one. Cancel it instead."))

    def _retirer_activites(self):
        """Plus personne n'a à répondre : les activités en attente tombent."""
        self.sudo().line_ids.activity_id.unlink()
