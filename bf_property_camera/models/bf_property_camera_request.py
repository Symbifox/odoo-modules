"""Demande d'accès aux images : une personne filmée demande à voir ce qui la montre.

LPRPSP art. 27 (droit d'accès), art. 32 (réponse dans les 30 jours, sinon la
demande est réputée refusée) et art. 34 (un refus se motive par écrit, avec la
disposition invoquée et le recours). Le masquage des tiers se fait hors du
logiciel, qui ne touche aucune image : la demande consigne qu'il a été fait.

Le piège propre à la vidéo : l'enregistreur efface les images au bout de sa
durée de conservation, souvent avant l'échéance de 30 jours. La fiche le dit
dès la réception, pour qu'on extraie avant l'effacement.
"""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

REQUEST_STATES = [
    ("received", "Reçue"),
    ("granted", "Accès donné"),
    ("partial", "Accès partiel"),
    ("refused", "Refusée"),
    ("no_images", "Aucune image (déjà effacées ou jamais captées)"),
    ("withdrawn", "Retirée par la personne"),
]
CLOSED_STATES = ("granted", "partial", "refused", "no_images", "withdrawn")
RESPONSE_DAYS = 30


class BfPropertyCameraRequest(models.Model):
    _name = "bf.property.camera.request"
    _description = "Demande d'accès aux images"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_received desc, id desc"
    _rec_name = "requester_name"

    requester_name = fields.Char(string="Personne qui demande", required=True, tracking=True)
    partner_id = fields.Many2one(
        "res.partner", string="Contact", tracking=True,
        help="Facultatif : une personne filmée n'est pas toujours au dossier "
             "(visiteur, livreur).")
    organisation_id = fields.Many2one(
        "bf.property.organisation", string="Organisation", required=True,
        ondelete="restrict", index=True, tracking=True)
    company_id = fields.Many2one(
        related="organisation_id.company_id", store=True, string="Société")
    camera_ids = fields.Many2many(
        "bf.property.camera", "bf_property_camera_request_rel", "request_id", "camera_id",
        string="Caméras visées", required=True,
        domain="[('organisation_id', '=', organisation_id)]")
    date_received = fields.Date(
        string="Reçue le", required=True, default=fields.Date.context_today, tracking=True)
    date_due = fields.Date(
        string="Réponse due le", compute="_compute_date_due", store=True,
        help="30 jours après la réception (art. 32 LPRPSP). Sans réponse à "
             "cette date, la demande est réputée refusée.")
    period_from = fields.Datetime(string="Images du", required=True, tracking=True)
    period_to = fields.Datetime(string="Images au", required=True, tracking=True)
    images_erased_on = fields.Date(
        string="Premières images effacées le", compute="_compute_images_erased_on",
        help="Le début de la période demandée, plus la conservation la plus courte "
             "des caméras visées : à cette date, l'enregistreur commence à effacer "
             "les images demandées.")
    erasure_warning = fields.Char(compute="_compute_images_erased_on", string="Avertissement")
    user_id = fields.Many2one(
        "res.users", string="Responsable", required=True, tracking=True,
        default=lambda self: self.env.user, domain=[("share", "=", False)])
    state = fields.Selection(
        REQUEST_STATES, string="État", required=True, default="received", tracking=True)
    date_decision = fields.Date(string="Répondu le", tracking=True)
    decision_note = fields.Text(
        string="Réponse", tracking=True,
        help="Pour un refus ou un accès partiel : le motif, la disposition de la "
             "loi invoquée, et le recours devant la Commission d'accès à "
             "l'information (art. 34).")
    third_parties_masked = fields.Boolean(
        string="Les tiers ont été masqués", tracking=True,
        help="Fait hors du logiciel, avant de remettre les images : les autres "
             "personnes visibles ne doivent pas être reconnaissables. L'accès ne "
             "se refuse, pour ce qui les révélerait, que si cela risque de leur "
             "nuire sérieusement et qu'elles n'y consentent pas (art. 40).")
    # Posée par le serveur au passage à un état de réponse, jamais prise dans
    # les valeurs reçues : c'est elle, et non la date saisie, qui décide de la
    # purge. Une date que l'usager écrit ne doit pas pouvoir avancer un
    # effacement.
    closed_at = fields.Datetime(string="Close le", readonly=True, copy=False)
    recourse_pending = fields.Boolean(
        string="Recours en cours devant la CAI", tracking=True,
        help="Tant qu'il est coché, la demande et son journal ne sont jamais "
             "purgés : ce qui fait l'objet d'une demande d'accès se garde le "
             "temps d'épuiser les recours.")
    # Le journal n'est lisible que du Gestionnaire : le champ aussi, sinon la
    # fiche de la demande tomberait en AccessError chez la Consultation.
    log_ids = fields.One2many(
        "bf.property.camera.log", "request_id", string="Gestes consignés",
        groups="bf_property_core.group_bf_property_manager")

    @api.depends("date_received")
    def _compute_date_due(self):
        for req in self:
            req.date_due = (req.date_received + relativedelta(days=RESPONSE_DAYS)
                            if req.date_received else False)

    @api.depends("period_from", "camera_ids.retention_days", "camera_ids.recording_mode",
                 "state", "date_received", "date_decision", "recourse_pending")
    def _compute_images_erased_on(self):
        today = fields.Date.context_today(self)
        for req in self:
            cams = req.camera_ids.filtered(lambda c: c.recording_mode != "live_only")
            if not (req.period_from and cams):
                req.images_erased_on = False
                req.erasure_warning = (
                    _("Aucune caméra visée n'enregistre : il n'y a pas d'images à "
                      "remettre.") if req.camera_ids and req.state == "received" else "")
                continue
            shortest = min(cams.mapped("retention_days"))
            # L'effacement commence par les plus vieilles images : c'est le
            # début de la période qui part en premier.
            start = fields.Datetime.context_timestamp(req, req.period_from).date()
            req.images_erased_on = start + timedelta(days=shortest) if shortest else False
            if req.state in ("refused", "partial") and (
                    req.recourse_pending or (req.date_decision and
                                             req.date_decision + timedelta(days=30) >= today)):
                req.erasure_warning = _(
                    "Refus ou accès partiel : gardez une copie des images demandées "
                    "tant que la personne peut s'adresser à la Commission d'accès à "
                    "l'information (30 jours après la réponse) et pendant tout "
                    "recours. L'enregistreur, lui, les effacera.")
            elif req.state != "received":
                req.erasure_warning = ""
            elif not shortest:
                req.erasure_warning = _(
                    "Une caméra visée enregistre sans conservation déclarée : "
                    "vérifiez dans l'enregistreur combien de temps les images sont "
                    "gardées, et extrayez-les d'abord.")
            elif req.images_erased_on < today:
                req.erasure_warning = _(
                    "Les images de cette période ont probablement déjà été effacées "
                    "(conservation de %(days)d jours). Vérifiez l'enregistreur.") % {
                        "days": shortest}
            elif req.date_due and req.images_erased_on <= req.date_due:
                req.erasure_warning = _(
                    "L'enregistreur commencera à effacer ces images le %(date)s, avant "
                    "l'échéance de la réponse. Extrayez-les d'ici là.") % {
                        "date": fields.Date.to_string(req.images_erased_on)}
            else:
                req.erasure_warning = ""

    @api.constrains("camera_ids", "organisation_id")
    def _check_cameras(self):
        for req in self:
            if not req.camera_ids:
                raise ValidationError(_("Choisissez au moins une caméra."))
            if req.camera_ids.organisation_id != req.organisation_id:
                raise ValidationError(_("Les caméras visées doivent toutes être "
                                        "à l'organisation de la demande."))

    @api.constrains("period_from", "period_to")
    def _check_period(self):
        for req in self:
            if req.period_from and req.period_to and req.period_to < req.period_from:
                raise ValidationError(_("La fin de la période précède son début."))

    @api.constrains("state", "decision_note", "date_decision", "date_received")
    def _check_decision(self):
        today = fields.Date.context_today(self)
        for req in self:
            # Une date hors de ces bornes décide de la purge : antidatée, elle
            # ferait effacer la nuit même ce qui documente la demande.
            if req.date_received and req.date_received > today:
                raise ValidationError(_("Une demande ne peut pas être reçue dans le futur."))
            if req.date_decision and (req.date_decision > today
                                      or req.date_decision < req.date_received):
                raise ValidationError(_("La date de la réponse se situe entre la "
                                        "réception de la demande et aujourd'hui."))
            if req.state == "received" and req.date_decision:
                raise ValidationError(_("Une demande à répondre n'a pas de date de réponse."))
            if req.state in ("refused", "partial") and not (req.decision_note or "").strip():
                raise ValidationError(_(
                    "Un refus ou un accès partiel se motive par écrit : la "
                    "disposition invoquée et le recours devant la Commission "
                    "d'accès à l'information (art. 34)."))
            if req.state in CLOSED_STATES and not req.date_decision:
                raise ValidationError(_("Indiquez la date de la réponse."))

    @api.constrains("user_id")
    def _check_user_can_read(self):
        for req in self:
            if req.user_id.share or not req.user_id.has_group(
                    "bf_property_core.group_bf_property_user"):
                raise ValidationError(_(
                    "%s n'a pas l'accès Immobilier / Consultation : il ne "
                    "pourrait pas ouvrir cette demande.") % req.user_id.name)

    @api.onchange("camera_ids")
    def _onchange_camera_ids(self):
        if self.camera_ids and not self.organisation_id:
            self.organisation_id = self.camera_ids[:1].organisation_id
        # Seul un gestionnaire confie une demande à autrui : la Consultation
        # garde la sienne, sinon sa saisie échouerait à l'enregistrement.
        if (self.camera_ids and self.user_id == self.env.user
                and self.env.user.has_group("bf_property_core.group_bf_property_manager")):
            self.user_id = self.camera_ids[:1].user_id

    def _check_can_answer(self):
        """La Consultation lit les demandes des caméras dont elle voit les
        images, mais seul le responsable de la demande y répond (et le
        Gestionnaire). Lire n'est pas répondre."""
        if self.env.su or self.env.user.has_group("bf_property_core.group_bf_property_manager"):
            return
        for req in self:
            if req.user_id != self.env.user:
                raise AccessError(_("Seul le responsable de la demande, ou un "
                                    "gestionnaire, la modifie."))

    def _is_manager(self):
        return self.env.su or self.env.user.has_group(
            "bf_property_core.group_bf_property_manager")

    def write(self, vals):
        self._check_can_answer()
        vals = dict(vals)
        vals.pop("closed_at", None)
        manager = self._is_manager()
        if "user_id" in vals and not manager:
            raise AccessError(_("Seul un gestionnaire confie une demande à quelqu'un d'autre."))
        if "recourse_pending" in vals and not vals["recourse_pending"] and not manager:
            raise AccessError(_("Seul un gestionnaire constate la fin d'un recours."))
        if "date_received" in vals:
            if not manager:
                raise AccessError(_("Seul un gestionnaire corrige la date de réception."))
            if any(req.state != "received" for req in self) and not self.env.su:
                raise UserError(_("La date de réception d'une demande répondue ne "
                                  "change plus : l'échéance de 30 jours en dépend."))
        if "state" in vals:
            closing = vals["state"] in CLOSED_STATES
            if closing:
                vals["closed_at"] = fields.Datetime.now()
            else:
                vals["closed_at"] = False
        if "user_id" in vals:
            self = self.with_context(mail_auto_subscribe_no_notify=True)
        res = super().write(vals)
        if {"user_id", "date_received"} & set(vals):
            self._reschedule_answer_activity()
        return res

    def _reschedule_answer_activity(self):
        activity_type = self.env.ref(
            "bf_property_camera.mail_activity_camera_request", raise_if_not_found=False)
        for req in self.filtered(lambda r: r.state == "received"):
            req.activity_ids.filtered(
                lambda a: a.activity_type_id == activity_type
            ).sudo().write({"date_deadline": req.date_due, "user_id": req.user_id.id,
                            "summary": req._answer_summary()})

    def unlink(self):
        # Le contexte se choisit au client RPC : seul le superutilisateur (la
        # purge planifiée) peut s'en prévaloir.
        if not (self.env.su and self.env.context.get("bf_camera_purge")):
            for req in self:
                if req.state == "received" or req.sudo().log_ids or req.recourse_pending:
                    raise UserError(_(
                        "Une demande à répondre, en recours, ou que le journal "
                        "documente ne se supprime pas : la purge de nuit la "
                        "retire à son délai."))
        return super().unlink()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.pop("closed_at", None)
            if vals.get("state", "received") != "received":
                raise UserError(_("Une demande se crée reçue, puis on y répond."))
        if not self._is_manager():
            for vals in vals_list:
                if vals.get("user_id", self.env.uid) != self.env.uid:
                    raise AccessError(_("Seul un gestionnaire confie une demande à "
                                        "quelqu'un d'autre."))
        # Un seul avis à la personne responsable : celui de l'activité « Répondre ».
        # Sans ce contexte, Odoo y ajoute « vous avez été assigné » au même instant.
        requests = super(BfPropertyCameraRequest, self.with_context(
            mail_auto_subscribe_no_notify=True)).create(vals_list)
        activity_type = self.env.ref(
            "bf_property_camera.mail_activity_camera_request", raise_if_not_found=False)
        for req in requests:
            if activity_type:
                req.activity_schedule(
                    activity_type_id=activity_type.id,
                    date_deadline=req.date_due,
                    user_id=req.user_id.id,
                    summary=req._answer_summary(),
                )
        return requests.with_env(self.env)

    def _answer_summary(self):
        """Dans la langue de la personne qui répond : l'avis part à elle."""
        self.ensure_one()
        lang = self.user_id.lang or self.env.lang
        return self.with_context(lang=lang).env._("Répondre dans les 30 jours (art. 32)")

    def _close(self, state):
        self.write({"state": state,
                    "date_decision": fields.Date.context_today(self)})
        self.activity_ids.filtered(
            lambda a: a.activity_type_id == self.env.ref(
                "bf_property_camera.mail_activity_camera_request",
                raise_if_not_found=False)
        ).action_feedback(feedback=dict(REQUEST_STATES)[state])

    def action_grant(self):
        self._close("granted")

    def action_partial(self):
        self._close("partial")

    def action_refuse(self):
        self._close("refused")

    def action_no_images(self):
        self._close("no_images")

    def action_withdrawn(self):
        self._close("withdrawn")

    def action_reopen(self):
        self.write({"state": "received", "date_decision": False})
