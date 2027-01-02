"""Qualifier un événement de sécurité au regard des renseignements personnels des clients.

C'est cette qualification, et non le transport, qui déclenche l'obligation d'aviser
(art. 18.3 P-39.1). Le « non » se motive autant que le « oui » : un registre qui ne
garde que les oui ne prouve rien sur les autres.
"""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.http import request
from odoo.tools import html2plaintext

_logger = logging.getLogger(__name__)

# Un événement « fermé » : résolu, ou classé faux positif.
CLOSED_STATES = ("resolved", "false_positive")
ASSESSMENT_ACTIVITY = "privacy_breach_notice_hosting.mail_activity_type_privacy_assessment"


class HostingSecurityEvent(models.Model):
    _inherit = "hosting.security.event"

    privacy_assessment = fields.Selection([
        ("pending", "To assess"),
        ("no", "Affects no client information"),
        ("yes", "Affects a client's information"),
    ], string="Client information", default="pending", required=True, tracking=True)
    privacy_rationale = fields.Text(string="Grounds for the assessment", tracking=True)
    privacy_notice_type = fields.Selection([
        ("breach", "Breach"),
        ("attempt", "Targeted attempt"),
    ], string="Notice type", default="breach")
    privacy_partner_ids = fields.Many2many(
        "res.partner", "hosting_security_event_privacy_partner_rel", "event_id", "partner_id",
        string="Affected organizations",
        # Un client : une organisation, ou un particulier client en son propre nom. Jamais un
        # contact rattaché à une autre fiche (même domaine que le responsable d'un avis).
        domain="['|', ('is_company', '=', True), ('parent_id', '=', False)]")
    privacy_notice_ids = fields.One2many("privacy.breach.notice", "security_event_id",
                                         string="Breach notice", groups="privacy_consent.group_privacy_user")
    privacy_notice_count = fields.Integer(compute="_compute_privacy_notice_count", string="Notices",
                                          groups="privacy_consent.group_privacy_user")

    privacy_incident_ids = fields.One2many("privacy.incident", "security_event_id",
                                           string="Register entries",
                                           groups="privacy_consent.group_privacy_user")
    privacy_incident_count = fields.Integer(compute="_compute_privacy_incident_count",
                                            string="Register entries (count)",
                                            groups="privacy_consent.group_privacy_user")

    @api.depends("privacy_notice_ids")
    def _compute_privacy_notice_count(self):
        for event in self:
            event.privacy_notice_count = len(event.privacy_notice_ids)

    @api.depends("privacy_incident_ids")
    def _compute_privacy_incident_count(self):
        for event in self:
            # 🔴 `active_test=False` : une entrée archivée reste au registre.
            event.privacy_incident_count = len(event.with_context(active_test=False).privacy_incident_ids)

    @api.constrains("privacy_assessment", "privacy_rationale")
    def _check_privacy_rationale(self):
        for event in self:
            if event.privacy_assessment != "pending" and not (event.privacy_rationale or "").strip():
                raise ValidationError(_(
                    "An assessment needs grounds, either way: say why "
                    "this event does or does not affect a client's "
                    "information."))

    @api.onchange("privacy_assessment")
    def _onchange_privacy_assessment(self):
        if self.privacy_assessment == "yes" and not self.privacy_partner_ids:
            self.privacy_partner_ids = self._privacy_default_partners()

    def _privacy_default_partners(self):
        self.ensure_one()
        own = self.env.company.partner_id
        # `commercial_partner_id` : l'organisation d'un contact, ou le particulier lui-même.
        return self.service_ids.mapped("partner_id.commercial_partner_id").filtered(
            lambda p: p != own)

    def action_prepare_privacy_notices(self):
        """Un brouillon d'avis par organisation touchée qui n'en a pas encore pour cet événement."""
        self.ensure_one()
        if self.privacy_assessment != "yes":
            raise UserError(_("Assess the event first: does it affect a "
                              "client's information?"))
        partners = self.privacy_partner_ids.mapped("commercial_partner_id")
        if not partners:
            raise UserError(_("Specify the affected organizations."))
        Notice = self.env["privacy.breach.notice"]
        done = self.privacy_notice_ids.mapped("responsible_id")
        circumstances = "\n\n".join(filter(None, [
            self.name, html2plaintext(self.description or "").strip()]))
        measures = html2plaintext(self.resolution or "").strip()
        for partner in partners - done:
            Notice.create({
                "responsible_id": partner.id,
                "security_event_id": self.id,
                "notice_type": self.privacy_notice_type or "breach",
                "circumstances": circumstances,
                "discovered_at": self.event_date,
                "measures_taken": measures or False,
            })
        return self.action_view_privacy_notices()

    def action_view_privacy_notices(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": _("Breach notice"),
            "res_model": "privacy.breach.notice", "view_mode": "list,form",
            "domain": [("security_event_id", "=", self.id)],
            "context": {"default_security_event_id": self.id},
        }

    # --- Le registre des incidents de confidentialité ----------------------------------
    def _privacy_incident_values(self):
        """Ce que l'événement sait déjà, et rien de plus.

        Les faits passent : le titre, les circonstances, la date où nous l'avons constaté (la
        même lecture que l'avis au responsable, `discovered_at`), la résolution consignée. Ce
        qui est un JUGEMENT reste vide : la nature de l'incident, les renseignements visés, la
        date où il a eu lieu, le nombre de personnes, le risque de préjudice sérieux. Le
        témoin de l'entrée dira ce qui manque.
        """
        self.ensure_one()
        circumstances = "\n\n".join(filter(None, [
            self.name, html2plaintext(self.description or "").strip()]))
        vals = {
            "title": self.name,
            "security_event_id": self.id,
            # Le registre de la société elle-même : aucune organisation sur la fiche.
            "company_id": self.env.company.id,
            "partner_id": False,
            "awareness_date": fields.Date.context_today(self, self.event_date),
            "circumstances": circumstances or False,
        }
        resolution = html2plaintext(self.resolution or "").strip()
        if resolution:
            done = self.resolved_date and fields.Date.context_today(self, self.resolved_date)
            vals["measure_ids"] = [(0, 0, {
                "name": self.env._("Resolution recorded on the security event"),
                "description": resolution,
                "date_done": done or False,
                "state": "done" if done else "planned",
            })]
        return vals

    def action_log_to_register(self):
        """« Consigner au registre » : UNE entrée du registre des incidents, liée à l'événement.

        L'entrée se CRÉE sous les droits de la personne (le rôle Vie privée crée les
        entrées), sans sudo. Elle se CHERCHE en sudo, archivées comprises : la règle de
        société cacherait à une personne l'entrée qu'une autre société a déjà consignée, et
        elle en créerait une seconde pour le même événement. Cliqué deux fois, le bouton
        ouvre l'entrée existante ; si la personne ne peut pas la lire, il le dit sans rien
        montrer d'elle.
        """
        self.ensure_one()
        Incident = self.env["privacy.incident"]
        existing = Incident.sudo().with_context(active_test=False).search(
            [("security_event_id", "=", self.id)], order="id", limit=1)
        entry = existing.with_env(self.env)
        if existing and not entry.has_access("read"):
            raise UserError(self.env._(
                "This event already has its entry in the confidentiality "
                "incident register, kept in a register you cannot read: an "
                "event is recorded once. Ask the person in charge of the "
                "protection of personal information."))
        if not entry:
            entry = Incident.create(self._privacy_incident_values())
        return {
            "type": "ir.actions.act_window", "name": self.env._("Register entry"),
            "res_model": "privacy.incident", "res_id": entry.id,
            "view_mode": "form", "target": "current",
        }

    def action_view_privacy_incidents(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Register entries"),
            "res_model": "privacy.incident", "view_mode": "list,form",
            "domain": [("security_event_id", "=", self.id)],
            "context": {"active_test": False},
        }

    # --- Fermer un événement non qualifié ----------------------------------------------
    # Résoudre un événement (ou le classer faux positif) alors que sa qualification est
    # encore « à évaluer », c'est fermer le dossier sans avoir dit s'il touche les
    # renseignements d'un client : l'obligation d'aviser (art. 18.3) ne se déclenche jamais.
    #
    # * Une PERSONNE à l'écran est refusée, avec ce qu'il faut faire.
    # * Une AUTOMATISATION (tâche planifiée, script par l'API, console, superutilisateur)
    #   n'est pas bloquée : elle passe, et UNE activité demande la qualification.
    #
    # ⚠️ Ce que cette garde ne tient pas : une personne qui écrit par l'API avec une clé
    # passe comme une automatisation. L'activité et la note au fil en sont la trace.

    @api.model
    def _privacy_actor_is_a_person(self):
        """Vrai pour une personne dans sa session de navigateur.

        Jugé sur la session HTTP, pas sur une clé de contexte (que tout appelant pose) : une
        session ouverte porte l'usager, et c'est lui qui agit. Un appel par `/xmlrpc` ou
        `/jsonrpc` s'authentifie dans la charge utile et n'a pas de session ; une tâche
        planifiée ou une console n'ont pas de requête du tout.
        """
        if self.env.su:
            return False
        try:
            session_uid = request.session.uid if request else None
        except (RuntimeError, AttributeError):
            session_uid = None
        return bool(session_uid) and session_uid == self.env.uid

    def _privacy_closed_unassessed(self):
        return self.filtered(lambda e: e.state in CLOSED_STATES and e.privacy_assessment == "pending")

    def _privacy_refuse_closing(self):
        event = self[:1]
        return UserError(self.env._(
            "%(event)s cannot be resolved, nor classified as a false "
            "positive, while its assessment is still \"To assess\". Open the "
            "\"Privacy\" tab and say whether the event affects a client's "
            "information, with the grounds: the answer \"no\" is recorded "
            "with its grounds too.", event=event.display_name or self.env._("This event")))

    def _privacy_assessment_responsible(self):
        """Qui qualifie : la personne désignée par la société, sinon le rôle Vie privée.

        Parmi elles, la première qui peut MODIFIER l'événement : une activité sur une fiche
        qu'on ne peut pas qualifier ne sert à rien.
        """
        self.ensure_one()
        candidates = self.env.company.sudo().partner_id.privacy_officer_partner_id.user_ids
        for xmlid in ("privacy_consent.group_privacy_officer", "privacy_consent.group_privacy_manager"):
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                candidates |= group.sudo().users.sorted("id")
        for user in candidates:
            # « write » : qualifier, c'est écrire sur l'événement.
            if user.active and not user.share and self.with_user(user).has_access("write"):
                return user
        return self.env["res.users"]

    def _privacy_request_assessment(self):
        """UNE activité par événement fermé sans qualification, pas une par passe.

        Ne lève jamais : une automatisation qui résout ne doit pas échouer ici. Aucun courriel
        d'attribution (`mail_activity_quick_update`) : l'activité paraît dans la liste de la
        personne, rien ne part.
        """
        activity_type = (self.env.ref(ASSESSMENT_ACTIVITY, raise_if_not_found=False)
                         or self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False))
        for event in self.sudo():
            try:
                with self.env.cr.savepoint():
                    if activity_type and self.env["mail.activity"].sudo().search_count([
                            ("res_model", "=", event._name), ("res_id", "=", event.id),
                            ("activity_type_id", "=", activity_type.id)]):
                        continue  # déjà demandée, toujours ouverte
                    user = event._privacy_assessment_responsible()
                    house = self.env["privacy.destruction.register"]._langue_du_registre()
                    if user and activity_type:
                        # Dans la langue de la personne à qui on le demande. Le contexte de
                        # l'appelant ne doit ni couper l'activité, ni la faire notifier.
                        to_user = event.with_context(lang=user.lang or house, mail_activity_quick_update=True,
                                                     mail_activity_automation_skip=False)
                        to_user.activity_schedule(
                            activity_type_id=activity_type.id, user_id=user.id,
                            summary=to_user.env._("Assess the event: does it affect a client's information?"),
                            note=to_user.env._(
                                "This event was resolved, or classified as a false "
                                "positive, by an automated process while its "
                                "assessment was still \"To assess\". Open the "
                                "\"Privacy\" tab and say whether it affects a "
                                "client's information, with the grounds."))
                        asked = True
                    else:
                        asked = False
                    # La trace au fil, que l'activité soit posée ou non, dans la langue de la
                    # maison : une note de journal, sans destinataire.
                    log = event.with_context(lang=house)
                    if asked:
                        body = log.env._(
                            "Resolved, or classified as a false positive, by an "
                            "automated process while the assessment was still "
                            "\"To assess\": an activity asks %(user)s for the "
                            "assessment.", user=user.name)
                    else:
                        body = log.env._(
                            "Resolved, or classified as a false positive, by an "
                            "automated process while the assessment was still "
                            "\"To assess\". Nobody with the Privacy role can "
                            "edit this event: no activity was created. The "
                            "assessment remains to be done.")
                    log._message_log(body=body)
            except Exception:  # noqa: BLE001 - voir la docstring : ne jamais faire échouer l'appelant
                _logger.exception("demande de qualification non posée pour l'événement %s", event.id)

    @api.model_create_multi
    def create(self, vals_list):
        person = self._privacy_actor_is_a_person()
        if person:
            # AVANT la création : celle de hosting_management pousse une alerte externe pour
            # les sévérités hautes, qu'un refus tardif ne rattraperait pas. Les défauts du
            # contexte et d'`ir.default` sont lus ici, parce que `vals` ne les montre pas.
            defaults = self.default_get(["state", "privacy_assessment"])
            for vals in vals_list:
                state = vals.get("state", defaults.get("state"))
                assessment = vals.get("privacy_assessment", defaults.get("privacy_assessment") or "pending")
                if state in CLOSED_STATES and assessment == "pending":
                    raise self._privacy_refuse_closing()
        events = super().create(vals_list)
        unassessed = events._privacy_closed_unassessed()
        if unassessed:
            if person:
                raise unassessed._privacy_refuse_closing()  # filet : jugé sur le résultat
            unassessed._privacy_request_assessment()
        return events

    def write(self, vals):
        if "state" not in vals and "privacy_assessment" not in vals:
            return super().write(vals)
        # Le PASSAGE à « fermé sans qualification », lu avant l'écriture : un événement qui
        # l'était déjà (l'historique) ne redéclenche rien quand on y écrit autre chose.
        before = self._privacy_closed_unassessed()
        person = self._privacy_actor_is_a_person()
        if person:
            blocked = (self - before).filtered(
                lambda e: vals.get("state", e.state) in CLOSED_STATES
                and vals.get("privacy_assessment", e.privacy_assessment) == "pending")
            if blocked:
                raise blocked._privacy_refuse_closing()
        res = super().write(vals)
        newly = self._privacy_closed_unassessed() - before
        if newly:
            if person:
                raise newly._privacy_refuse_closing()  # filet : jugé sur le résultat
            newly._privacy_request_assessment()
        if vals.get("privacy_assessment") in ("yes", "no"):
            # Qualifié : la demande n'a plus d'objet. Retirée sans message (rien ne part) ; le
            # suivi du champ et la note au fil gardent la trace.
            self.sudo().activity_unlink([ASSESSMENT_ACTIVITY])
        return res

    def unlink(self):
        # La même garde qu'à la fermeture : une personne refusée à « Résoudre » ne supprime
        # pas l'événement à la place. Tant que la qualification est « à évaluer », quel que
        # soit l'état de l'événement. Une automatisation n'est pas bloquée, comme ailleurs.
        if self._privacy_actor_is_a_person():
            pending = self.filtered(lambda e: e.privacy_assessment == "pending")
            if pending:
                raise UserError(self.env._(
                    "%(event)s cannot be deleted while its assessment is still "
                    "\"To assess\". Open the \"Privacy\" tab and say whether the "
                    "event affects a client's information, with the grounds: "
                    "the answer \"no\" is recorded with its grounds too.",
                    event=pending[0].display_name or self.env._("This event")))
        return super().unlink()


class PrivacyIncident(models.Model):
    _inherit = "privacy.incident"

    security_event_id = fields.Many2one(
        "hosting.security.event", string="Security event", index=True, ondelete="restrict",
        copy=False, tracking=True,
        help="The hosting security event this register entry was recorded from.")

    # UNE entrée du registre par événement. Deux étages :
    # * `create` et `write` refusent AVANT d'écrire, lisiblement, en cherchant en sudo et
    #   archivées comprises (la règle de société ne doit pas cacher l'entrée d'une autre
    #   société). Avant, parce qu'après, c'est l'index de la base qui parlerait le premier ;
    # * l'index unique partiel de `init` est le filet de la base, contre deux créations
    #   simultanées et contre une écriture qui ne passerait pas par l'ORM.
    _EVENT_UNIQUE_INDEX = "privacy_incident_security_event_uniq"

    def _check_event_free(self, event_ids):
        """Refuse si un de ces événements a déjà son entrée (autre que celles de `self`)."""
        event_ids = [event_id for event_id in event_ids if event_id]
        taken = len(event_ids) != len(set(event_ids))  # deux fois le même dans le même geste
        if event_ids and not taken:
            taken = self.sudo().with_context(active_test=False).search_count(
                [("security_event_id", "in", event_ids), ("id", "not in", self.ids)], limit=1)
        if taken:
            raise ValidationError(self.env._(
                "This security event already has its entry in the "
                "confidentiality incident register: an event is recorded "
                "once. Open the existing entry from the event."))

    @api.model_create_multi
    def create(self, vals_list):
        # Les défauts du contexte et d'`ir.default` sont lus ici : `vals` ne les montre pas.
        default = self.default_get(["security_event_id"]).get("security_event_id")
        self.browse()._check_event_free(
            [vals.get("security_event_id", default) for vals in vals_list])
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("security_event_id"):
            # Le même événement sur plusieurs entrées d'un coup en ferait autant de doublons.
            self._check_event_free([vals["security_event_id"]] * max(len(self), 1))
        return super().write(vals)

    def init(self):
        """Pose l'index unique partiel : une seule entrée par événement, dans la base.

        Rejouable (`IF NOT EXISTS`), et ne fait jamais échouer une montée : si la table porte
        déjà deux entrées pour un même événement, l'index n'est PAS posé, et le journal le
        dit avec les identifiants des événements en cause. Le refus de `create` et de `write`
        tient pendant ce temps.
        """
        super().init()
        cr = self.env.cr
        try:
            with cr.savepoint():
                cr.execute("""
                    SELECT security_event_id FROM privacy_incident
                     WHERE security_event_id IS NOT NULL
                     GROUP BY security_event_id HAVING count(*) > 1
                     ORDER BY security_event_id
                """)
                doubles = [row[0] for row in cr.fetchall()]
                if doubles:
                    _logger.warning(
                        "%s événement(s) de sécurité portent déjà plus d'une entrée au "
                        "registre des incidents (événements %s) : l'index unique %s n'est PAS "
                        "posé. Le module refuse toujours une entrée de plus à la création ; "
                        "rejouer la montée une fois ces doublons traités.",
                        len(doubles), doubles[:20], self._EVENT_UNIQUE_INDEX)
                    return
                cr.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS %s ON privacy_incident (security_event_id) "
                    "WHERE security_event_id IS NOT NULL" % self._EVENT_UNIQUE_INDEX)
        except Exception:  # noqa: BLE001 - voir la docstring : une montée n'échoue pas ici
            _logger.warning("index unique %s non posé", self._EVENT_UNIQUE_INDEX, exc_info=True)


class PrivacyBreachNotice(models.Model):
    _inherit = "privacy.breach.notice"

    security_event_id = fields.Many2one("hosting.security.event", string="Security "
                                                                         "event",
                                        index=True, ondelete="restrict", copy=True)

    def _breach_content_fields(self):
        return super()._breach_content_fields() | {"security_event_id"}
