import logging
from datetime import timedelta

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

FAMILIES = [
    ("off_process", "Off-process"),
    ("late", "Late"),
    ("hazard", "Hazardous"),
    ("silent", "Silent"),
    ("orphan", "Orphaned"),
    ("abnormal", "Abnormal"),
]
SEVERITIES = [
    ("info", "Info"),
    ("warning", "Warning"),
    ("critical", "Critical"),
]

# Comptes internes que personne n'ouvre. Y réassigner un rappel le perd exactement
# comme avant, et `mail.activity.write` abonne en plus le robot à l'enregistrement :
# le constat quitte le digest par deux chemins (résolu, et `owner_id` = le robot)
# alors que rien n'a été fait. Une tâche créée par une intégration a souvent ce
# compte comme seul assigné.
#
# 🔴 La liste est NOMMÉE, et c'est le seul critère honnête : une petite entreprise
# porte une poignée de comptes internes, dont peu d'humains, donc toute propriété
# qui « sépare » est ajustée à un échantillon minuscule. Ce qui ne tient pas, mesuré :
#   - `hr.employee` : une personne peut n'avoir aucune fiche employé ;
#   - `notification_type` : un compte d'intégration vaut « email », comme les humains ;
#   - `share`, type de partner : identiques sur tous les comptes internes ;
#   - convention de courriel : humains et robots partagent le domaine de la société ;
#   - les groupes séparent bien (p. ex. `bf_otp.group_otp_user`), mais une autorisation
#     se coche et se décoche pour des raisons qui n'ont rien à voir avec « est-ce une
#     personne » ;
#   - « n'a jamais ouvert de session » (`res.device.log`, que le GC d'Odoo ne purge
#     pas par âge) est le critère CAUSAL, mais il classerait robot tout compte créé
#     aujourd'hui : une recrue avant sa première ouverture, et chaque compte que les
#     essais fabriquent.
# `bf_follower_cleanup.always_remove_partner_ids` tient une liste de la même forme
# contre le même mal, pour garder les comptes d'intégration hors des abonnés.
PARAM_COMPTES_DE_SERVICE = "bf_irregularity.service_account_logins"


class BfIrregularityDetector(models.Model):
    """Un détecteur = une règle nommée, réglable, qui renvoie des constats.

    La logique vit dans une méthode ``_detect_<code>`` ajoutée par le module
    qui connaît le modèle visé (au besoin un pont). Elle renvoie une liste de
    dicts ``{"record", "key", "message", "owner"}``, ou un tuple
    ``(constats, clés_vérifiées)`` quand elle ne balaie qu'une fenêtre : seules
    les irrégularités dont la clé a été vérifiée peuvent alors se résoudre.
    """

    _name = "bf.irregularity.detector"
    _description = "Irregularity detector"
    _order = "sequence, name"

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, help="Links the record to the method _detect_<code>.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(translate=True)
    family = fields.Selection(FAMILIES, required=True)
    severity = fields.Selection(SEVERITIES, required=True, default="warning")
    threshold = fields.Integer(help="Detector-specific threshold, usually a number of days.")
    threshold_label = fields.Char(translate=True)
    default_owner_id = fields.Many2one(
        "res.users", string="Fallback owner",
        default=lambda self: self.env.ref("base.user_admin", raise_if_not_found=False),
        help="Receives the irregularities for which no responsible person can be found.",
    )
    notify_activity = fields.Boolean(
        string="Schedule an activity",
        help="When a new irregularity appears, schedule a to-do for its owner on the affected record.",
    )
    auto_repair = fields.Boolean(
        string="Repair automatically",
        help="When the detector knows how to fix what it finds, fix it instead of only "
             "reporting it. Each repair is filed as a resolved irregularity naming what "
             "was done, so nothing happens silently.",
    )
    last_run = fields.Datetime(readonly=True)
    last_error = fields.Text(readonly=True)
    irregularity_ids = fields.One2many("bf.irregularity", "detector_id")
    open_count = fields.Integer(compute="_compute_open_count")

    _sql_constraints = [
        ("code_unique", "unique(code)", "A detector code must be unique."),
    ]

    @api.depends("irregularity_ids.state")
    def _compute_open_count(self):
        groups = self.env["bf.irregularity"]._read_group(
            [("detector_id", "in", self.ids), ("state", "=", "open")],
            ["detector_id"], ["__count"],
        )
        counts = {detector.id: count for detector, count in groups}
        for detector in self:
            detector.open_count = counts.get(detector.id, 0)

    # ------------------------------------------------------------------ run

    @api.model
    def _cron_run_all(self):
        for detector in self.search([]):
            detector._run()

    def action_run(self):
        """Lance les détecteurs sélectionnés.

        ⚠️ Méthode publique, donc atteignable par ``/web/dataset/call_kw`` : la
        garde du menu ne protège rien. Les détecteurs écrivent en ``sudo()`` et
        peuvent planifier des activités pour d'autres personnes, donc on exige
        ici le droit d'écriture sur le détecteur, que l'ACL ne donne qu'à
        ``base.group_system``.
        """
        self.check_access("write")
        for detector in self:
            detector._run()
        return True

    def action_open_irregularities(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("bf_irregularity.action_bf_irregularity")
        action["domain"] = [("detector_id", "=", self.id)]
        action["context"] = {"search_default_filter_active": 1}
        return action

    def _run(self):
        self.ensure_one()
        method = getattr(self, "_detect_%s" % self.code, None)
        if method is None:
            self.sudo().write({"last_error": _("No method _detect_%s is installed.", self.code)})
            return
        try:
            with self.env.cr.savepoint():
                result = method()
                if isinstance(result, tuple):
                    detections, checked_keys = result
                else:
                    detections, checked_keys = result, None
                detections, repairs = self._auto_repair(detections)
                self._sync(detections, checked_keys)
                self._trace_repairs(repairs)
        except Exception as exc:  # un détecteur cassé ne doit pas bloquer les autres
            # Rien à invalider ici : `env.cr.savepoint()` rend un `_FlushingSavepoint`,
            # dont `rollback()` fait `cr.clear()` AVANT le ROLLBACK (sql_db.py). Et un
            # `invalidate_all()` ici serait pire qu'inutile : il vide par défaut, donc
            # il peut lever DANS le gestionnaire, et faire mourir `_cron_run_all` avec
            # tous les détecteurs suivants.
            _logger.exception("Irregularity detector %s failed", self.code)
            self.sudo().write({"last_run": fields.Datetime.now(), "last_error": str(exc)})
            return
        self.sudo().write({"last_run": fields.Datetime.now(), "last_error": False})

    def _sync(self, detections, checked_keys=None):
        self.ensure_one()
        Irregularity = self.env["bf.irregularity"].sudo()
        now = fields.Datetime.now()
        today = fields.Date.context_today(self)
        existing = {
            irr.key: irr
            for irr in Irregularity.with_context(active_test=False).search([("detector_id", "=", self.id)])
        }
        seen = set()
        for det in detections:
            record = det["record"]
            key = det.get("key") or "%s,%s" % (record._name, record.id)
            if key in seen:
                continue
            seen.add(key)
            owner = det.get("owner") or self.default_owner_id
            vals = {
                "name": det["message"],
                "res_model": record._name,
                "res_id": record.id,
                "owner_id": owner.id if owner else False,
                "severity": det.get("severity") or self.severity,
                "last_seen": now,
            }
            irr = existing.get(key)
            if irr is None:
                irr = Irregularity.create(dict(vals, detector_id=self.id, key=key, first_seen=now))
                irr._notify_new()
                continue
            if irr.state == "resolved" or (irr.state == "muted" and irr.mute_until and irr.mute_until <= today):
                vals.update(state="open", first_seen=now if irr.state == "resolved" else irr.first_seen,
                            resolved_date=False, mute_until=False)
            irr.write(vals)
        stale = [
            irr for key, irr in existing.items()
            if key not in seen and irr.state != "resolved"
            and (checked_keys is None or key in checked_keys)
        ]
        if stale:
            Irregularity.browse([irr.id for irr in stale]).write({"state": "resolved", "resolved_date": now})

    # ----------------------------------------------------------- réparation

    def _auto_repair(self, detections):
        """Sépare ce que le détecteur sait RÉPARER de ce qu'il ne sait que signaler.

        Renvoie ``(à signaler, réparé)``. Un détecteur sans méthode ``_repair_<code>``,
        ou dont la réparation est éteinte, ne répare rien et signale tout : c'est le
        comportement d'avant, et il reste le défaut.
        """
        if not self.auto_repair:
            return detections, []
        repair = getattr(self, "_repair_%s" % self.code, None)
        if repair is None:
            return detections, []
        muets, a_reparer = self._ecarter_les_muets(detections)
        result = repair(a_reparer)
        # Un futur `_repair_<code>` qui rendrait une simple liste ferait lever le
        # déballage, et le détecteur mourrait dans le `except` sans dire pourquoi.
        if not (isinstance(result, tuple) and len(result) == 2):
            raise ValueError(
                "_repair_%s must return (remaining, repaired), got %r"
                % (self.code, type(result).__name__))
        remaining, repaired = result
        # Les muets repartent vers `_sync`, qui les respecte déjà : ils gardent leur
        # état et leur date, et seul `last_seen` bouge.
        return list(remaining) + muets, repaired

    def _ecarter_les_muets(self, detections):
        """Met de côté les constats que l'opérateur a mis en MUET.

        🔴 La réparation ne lisait jamais l'état du constat existant, et
        ``_trace_repairs`` écrit ``state: resolved`` AVEC ``mute_until: False`` : une
        passe passait donc par-dessus un « muet 30 jours » posé à la main, réparait ce
        que l'opérateur avait décidé de laisser, et effaçait la décision sans trace.
        Une porte à sens unique dès que ``auto_repair`` est allumé. Garde
        générique : elle couvre aussi les futurs
        ``_repair_<code>``, qui n'ont donc pas à y penser.

        ⚠️ Même lecture du muet que ``_sync`` : un ``mute_until`` passé n'est plus un
        muet (le constat se rouvre), et un ``mute_until`` vide le rend définitif.
        """
        self.ensure_one()
        today = fields.Date.context_today(self)
        muets_par_cle = {
            irr.key: irr
            for irr in self.env["bf.irregularity"].sudo().with_context(active_test=False).search(
                [("detector_id", "=", self.id), ("state", "=", "muted")])
        }
        if not muets_par_cle:
            return [], detections
        muets, autres = [], []
        for det in detections:
            record = det["record"]
            key = det.get("key") or "%s,%s" % (record._name, record.id)
            irr = muets_par_cle.get(key)
            if irr is not None and not (irr.mute_until and irr.mute_until <= today):
                muets.append(det)
            else:
                autres.append(det)
        return muets, autres

    def _trace_repairs(self, repairs):
        """Classe chaque réparation en constat RÉSOLU, nommant ce qui a été fait.

        Réparer sans trace serait pire que signaler : le digest ne montre que les
        constats ouverts, donc une réparation muette ne se verrait nulle part. Le
        constat résolu, lui, se relit dans la liste et porte la cible retenue.
        """
        if not repairs:
            return
        Irregularity = self.env["bf.irregularity"].sudo()
        now = fields.Datetime.now()
        for repair in repairs:
            record = repair["record"]
            key = repair.get("key") or "%s,%s" % (record._name, record.id)
            owner = repair.get("owner") or self.default_owner_id
            vals = {
                "name": repair["message"],
                "res_model": record._name,
                "res_id": record.id,
                "owner_id": owner.id if owner else False,
                "severity": repair.get("severity") or self.severity,
                "last_seen": now,
                "state": "resolved",
                "resolved_date": now,
                "mute_until": False,
            }
            existing = Irregularity.with_context(active_test=False).search(
                [("detector_id", "=", self.id), ("key", "=", key)], limit=1)
            if existing:
                existing.write(vals)
            else:
                Irregularity.create(dict(vals, detector_id=self.id, key=key, first_seen=now))

    def _live_assignee(self, record):
        """Premier responsable VIVANT de l'enregistrement, sinon le repli du détecteur.

        ⚠️ Un many2one vers un compte archivé se lit sans erreur : c'est ``active``
        qu'il faut juger, pas la présence de la valeur. L'ordre des champs est l'ordre
        de priorité, et l'union de recordsets le préserve.

        🔴 ``not user.share`` n'est pas une précaution de style. ``res.partner.user_ids``
        rend les comptes PORTAIL du client, et la plupart des comptes portail ont un
        partner sans vendeur : sans ce filtre, la sonde désignerait le client lui-même.
        Or ``mail.activity.write`` abonne le nouvel assigné à l'enregistrement
        (``message_subscribe``), et cet abonnement est HORS de la garde
        ``mail_activity_quick_update`` : le client deviendrait abonné d'un dossier
        interne, et les notes publiques suivantes lui partiraient par courriel. Le reste
        de la maison filtre déjà ainsi (``bf_helpdesk``), mais cette sonde est la seule
        qui ÉCRIT.
        """
        candidates = self.env["res.users"]
        # `assigned_user_id` : le champ de responsable de `project.knowledge.item`,
        # oublié par la première version de cette liste.
        for name in ("owner_id", "user_id", "author_id", "responsible_id", "assigned_user_id"):
            field = record._fields.get(name)
            if field and field.type == "many2one" and field.comodel_name == "res.users":
                candidates |= record[name]
        field = record._fields.get("user_ids")
        if field and field.type in ("many2many", "one2many") and field.comodel_name == "res.users":
            candidates |= record["user_ids"]
        logins_de_service = self._service_account_logins()
        live = candidates.filtered(
            lambda user: self._est_une_personne(user, logins_de_service))
        if live:
            return live[:1]
        fallback = self.default_owner_id
        # Le repli n'est pas deviné : l'exploitant l'a nommé sur le détecteur. On ne
        # juge donc ici que ce qui ferait du tort (compte archivé, compte portail), et
        # pas la liste des robots : refuser un repli choisi à la main laisserait le
        # constat sans propriétaire, alors que le repli existe pour ne rien perdre.
        return fallback if fallback.active and not fallback.share else None

    # ------------------------------------------------------------ helpers

    def _days_ago(self, days):
        return fields.Date.context_today(self) - timedelta(days=days)

    @api.model
    def _service_account_logins(self):
        """Les logins que l'exploitant a nommés robots, en minuscules.

        Liste nommée, modifiable sans pose. Le commentaire de
        ``PARAM_COMPTES_DE_SERVICE`` dit quels critères mesurés ne tiennent pas, et
        pourquoi une liste reste le seul honnête.
        """
        brut = self.env["ir.config_parameter"].sudo().get_param(PARAM_COMPTES_DE_SERVICE, "")
        return {part.strip().lower() for part in (brut or "").split(",") if part.strip()}

    @api.model
    def _est_une_personne(self, user, logins_de_service=None):
        """Un compte qu'une PERSONNE ouvre : vivant, interne, et pas un robot nommé.

        🔴 ``not user.share`` : ``res.partner.user_ids`` rend les comptes PORTAIL du
        client. La liste des robots écarte les comptes d'intégration nommés.
        """
        if not user or not user.active or user.share:
            return False
        if logins_de_service is None:
            logins_de_service = self._service_account_logins()
        return (user.login or "").strip().lower() not in logins_de_service

    @api.model
    def _user_of_partner(self, partner):
        users = partner.with_context(active_test=False).user_ids if partner else self.env["res.users"]
        # `not user.share` : sans lui, l'auteur d'un message ou d'un courriel client
        # devient PROPRIÉTAIRE du constat, et `_notify_new` lui planterait l'activité
        # de suivi sur un dossier interne le jour où `notify_activity` est coché.
        return users.filtered(lambda user: user.active and not user.share)[:1]

    @api.model
    def _source_record(self, model, res_id):
        """Document visé par un message ou une activité, s'il existe encore."""
        if not model or not res_id or model not in self.env:
            return None
        record = self.env[model].browse(res_id).exists()
        return record or None

    # ------------------------------------------------------ core detectors

    def _detect_activity_overdue(self):
        limit = self._days_ago(self.threshold or 7)
        activities = self.env["mail.activity"].sudo().search([("date_deadline", "<", limit)])
        today = fields.Date.context_today(self)
        detections = []
        for act in activities:
            record = self._source_record(act.res_model, act.res_id) or act
            days = (today - act.date_deadline).days
            detections.append({
                "record": record,
                "key": "mail.activity,%s" % act.id,
                "owner": act.user_id if act.user_id.active else None,
                "message": _("Activity “%(summary)s” overdue for %(days)s days", summary=act.summary or act.activity_type_id.name, days=days),
            })
        return detections

    def _detect_activity_inactive_user(self):
        Users = self.env["res.users"].with_context(active_test=False)
        inactive = Users.search([("active", "=", False)])
        activities = self.env["mail.activity"].sudo().search([("user_id", "in", inactive.ids)])
        detections = []
        for act in activities:
            record = self._source_record(act.res_model, act.res_id) or act
            detections.append({
                "record": record,
                # L'activité elle-même, pour la réparation : elle n'a pas à relire la clé.
                "origin": act,
                "key": "mail.activity,%s" % act.id,
                "message": _("Activity “%(summary)s” is assigned to %(user)s, whose account is archived", summary=act.summary or act.activity_type_id.name, user=act.user_id.name),
            })
        return detections

    def _repair_activity_inactive_user(self, detections):
        """Réassigner au premier responsable vivant, plutôt que de le crier chaque matin.

        Le constat ne dit rien que la réassignation ne fasse : personne ne « traite »
        une activité posée sur un compte archivé. Et le cas de loin le plus fréquent
        n'est pas un départ, c'est l'uid 1 (``__system__``), que Odoo garde archivé dans
        toute base alors que TOUTES les tâches planifiées tournent sous lui : un
        générateur qui replie son assigné sur ``self.env.user`` vise donc un compte que
        personne n'ouvrira jamais.

        Ce qu'aucun responsable vivant ne peut recevoir reste signalé, jamais écrit.
        """
        remaining, repairs = [], []
        for det in detections:
            activity = det.get("origin")
            if not activity or not activity.exists():
                remaining.append(det)
                continue
            record = det["record"]
            # ⚠️ Quand le document visé n'existe plus, `_detect_` met l'activité
            # elle-même en `record`. Réassigner là écrirait sur une activité dont
            # `res_id` pointe dans le vide : abonnés orphelins sous le cron, et refus
            # d'accès (donc toute la passe défaite) depuis l'écran. Ces orphelines se
            # signalent, elles ne se réparent pas. `_notify_new` écartait déjà les
            # trois mêmes cas.
            if record._name == "mail.activity" or record._name not in self.env:
                remaining.append(det)
                continue
            target = self._live_assignee(record)
            if not target:
                remaining.append(det)
                continue
            # ⚠️ `mail.activity.write` notifie le nouvel assigné dès que `user_id`
            # change, sauf sous ce drapeau : une passe de réparation n'a pas à envoyer
            # un avis par constat réparé, et le constat résolu porte déjà la trace.
            activity.with_context(mail_activity_quick_update=True).write({"user_id": target.id})
            repairs.append(dict(
                det, owner=target,
                message=_("%(finding)s. Repaired: reassigned to %(user)s",
                          finding=det["message"], user=target.name),
            ))
        return remaining, repairs

    def _detect_scheduled_message_stuck(self):
        # Le cron natif poste chaque minute : une heure de retard, c'est un envoi coincé.
        limit = fields.Datetime.now() - timedelta(hours=self.threshold or 1)
        messages = self.env["mail.scheduled.message"].sudo().search([("scheduled_date", "<", limit)])
        detections = []
        for msg in messages:
            detections.append({
                "record": self._source_record(msg.model, msg.res_id) or msg,
                "key": "mail.scheduled.message,%s" % msg.id,
                "owner": self._user_of_partner(msg.author_id) or msg.create_uid,
                "message": _("Scheduled message “%(subject)s” should have gone out on %(date)s", subject=msg.subject or _("(no subject)"), date=fields.Datetime.to_string(msg.scheduled_date)),
            })
        return detections

    def _detect_mail_failed(self):
        mails = self.env["mail.mail"].sudo().search([("state", "=", "exception")])
        detections = []
        for mail in mails:
            reason = (mail.failure_reason or "").strip().splitlines()
            detections.append({
                "record": mail,
                "owner": self._user_of_partner(mail.author_id),
                "message": _("Email “%(subject)s” failed: %(reason)s", subject=mail.subject or _("(no subject)"), reason=reason[-1] if reason else _("unknown reason")),
            })
        return detections
