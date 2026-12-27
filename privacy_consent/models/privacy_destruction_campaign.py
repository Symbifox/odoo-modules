import logging

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError

from . import privacy_destruction_ops as destruction_ops

_logger = logging.getLogger(__name__)


class _LineNotCertifiable(Exception):
    """La ligne ne s'est pas détruite : rien ne doit être inscrit au registre.

    Interne à ``action_execute``. Elle sert à sortir du point de sauvegarde
    sans laisser passer la création de l'entrée, tout en distinguant ce cas
    d'une vraie erreur — l'exécuteur s'est déjà expliqué dans l'état de la
    ligne, il n'y a pas de trace de pile à produire.
    """


class PrivacyDestructionCampaign(models.Model):
    """Campagne de destruction en lot (Art. 23 LPRPSP).

    Permet d'exécuter des purges périodiques basées sur le calendrier
    de conservation. Le processus : scan → révision → approbation → exécution.
    Chaque document détruit génère une entrée au registre de destruction.
    """

    _name = "privacy.destruction.campaign"
    _description = "Destruction campaign"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "create_date desc, id desc"

    name = fields.Char(
        string="Name",
        required=True,
        tracking=True,
    )
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("scanning", "Scanning"),
            ("review", "Review"),
            ("approved", "Approved"),
            ("executing", "In progress"),
            ("completed", "Completed"),
            ("cancelled", "Cancelled"),
        ],
        string="State",
        default="draft",
        required=True,
        tracking=True,
        index=True,
    )

    # Scope
    retention_calendar_id = fields.Many2one(
        comodel_name="privacy.retention.calendar",
        string="Retention rule",
        help="Limit to a specific rule (empty = all rules)",
    )
    cutoff_date = fields.Date(
        string="Cut-off date",
        required=True,
        default=fields.Date.today,
        help="Destroy the documents whose retention period expires before "
             "this date",
    )

    # Lines
    line_ids = fields.One2many(
        comodel_name="privacy.destruction.campaign.line",
        inverse_name="campaign_id",
        string="Identified documents",
    )
    line_count = fields.Integer(
        string="Total",
        compute="_compute_line_stats",
    )
    executed_count = fields.Integer(
        string="Executed",
        compute="_compute_line_stats",
    )
    failed_count = fields.Integer(
        string="Failures",
        compute="_compute_line_stats",
    )
    skipped_count = fields.Integer(
        string="Skipped",
        compute="_compute_line_stats",
    )

    # Approval
    created_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Created by",
        default=lambda self: self.env.user,
    )
    # 🔴 Written by the approval and by nothing else (see `write`):
    # every register entry of the campaign names this person as its approver, and a
    # sealed entry cannot be corrected. `restrict`: the account that approved is not
    # deleted from under its approval.
    approved_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Approved by",
        tracking=True,
        readonly=True,
        copy=False,
        ondelete="restrict",
    )
    approved_date = fields.Datetime(
        string="Approval date",
        readonly=True,
        copy=False,
    )

    # Execution timestamps
    started_at = fields.Datetime(
        string="Started on",
    )
    completed_at = fields.Datetime(
        string="Completed on",
    )

    # Company
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
    )
    notes = fields.Text(string="Notes")

    _APPROVAL_FIELDS = ("approved_by_id", "approved_date")

    def _privacy_check_approver(self):
        """Who may approve a campaign: the privacy officer, in person.

        The group is read on the person, not on the access rights that `sudo()` lifts;
        only the system account itself goes without it.
        """
        if self.env.uid == SUPERUSER_ID:
            return
        if not self.env.user.has_group("privacy_consent.group_privacy_officer"):
            raise UserError(
                self.env._('Only the privacy officer can approve a destruction campaign.')
            )

    def _privacy_stamp_approval(self):
        return {"approved_by_id": self.env.user.id, "approved_date": fields.Datetime.now()}

    def write(self, vals):
        # The approver is whoever approves, at that moment. By hand
        # (the key alone: emptying it erases who approved), it is refused.
        if any(name in vals for name in self._APPROVAL_FIELDS):
            raise UserError(self.env._(
                "The approver and the approval date of a campaign are written by the "
                "approval itself: they cannot be set by hand."))
        if vals.get("state") == "approved":
            fresh = self.filtered(lambda c: c.state != "approved")
            if fresh:
                fresh._privacy_check_approver()
                super(PrivacyDestructionCampaign, fresh).write(
                    dict(vals, **self._privacy_stamp_approval()))
            if self - fresh:
                super(PrivacyDestructionCampaign, self - fresh).write(vals)
            return True
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if any(vals.get(name) for vals in vals_list for name in self._APPROVAL_FIELDS):
            raise UserError(self.env._(
                "The approver and the approval date of a campaign are written by the "
                "approval itself: they cannot be set by hand."))
        for vals in vals_list:
            # Explicit: a context default would fill what the refusal above reads in `vals`.
            vals.update(approved_by_id=False, approved_date=False)
        campaigns = super().create(vals_list)
        # The RECORDS are judged: a state can come from a context default.
        born_approved = campaigns.filtered(lambda c: c.state == "approved")
        if born_approved:
            born_approved._privacy_check_approver()
            super(PrivacyDestructionCampaign, born_approved).write(
                self._privacy_stamp_approval())
        return campaigns

    def _compute_line_stats(self):
        for record in self:
            lines = record.line_ids
            record.line_count = len(lines)
            record.executed_count = len(lines.filtered(lambda l: l.state == "done"))
            record.failed_count = len(lines.filtered(lambda l: l.state == "failed"))
            record.skipped_count = len(lines.filtered(lambda l: l.state == "skipped"))

    def action_scan(self):
        """Scan for documents past their retention period."""
        for campaign in self:
            if campaign.state != "draft":
                raise UserError(self.env._('Only draft campaigns can be scanned.'))
            campaign.write({"state": "scanning"})

            # Build domain
            domain = [
                ("retention_expiry_date", "<=", campaign.cutoff_date),
                ("retention_expiry_date", "!=", False),
                ("active", "=", True),
            ]
            if campaign.retention_calendar_id:
                domain.append(
                    ("retention_calendar_id", "=", campaign.retention_calendar_id.id)
                )
            if campaign.company_id:
                domain.append(("company_id", "=", campaign.company_id.id))

            classifications = self.env["privacy.document.classification"].search(domain)

            # Filter out documents that already have a pending/done campaign line
            existing_lines = self.env["privacy.destruction.campaign.line"].search([
                ("classification_id", "in", classifications.ids),
                ("state", "in", ["pending", "done"]),
            ])
            existing_cls_ids = set(existing_lines.mapped("classification_id").ids)
            new_classifications = classifications.filtered(
                lambda c: c.id not in existing_cls_ids
            )

            # Create campaign lines
            line_vals = []
            for cls in new_classifications:
                method = "delete"
                if cls.retention_calendar_id:
                    method = cls.retention_calendar_id.destruction_method or "delete"
                line_vals.append({
                    "campaign_id": campaign.id,
                    "classification_id": cls.id,
                    "res_model": cls.res_model,
                    "res_id": cls.res_id,
                    "res_name": cls.res_name or f"{cls.res_model},{cls.res_id}",
                    "retention_calendar_id": cls.retention_calendar_id.id if cls.retention_calendar_id else False,
                    "retention_expiry_date": cls.retention_expiry_date,
                    "destruction_method": method,
                    "state": "pending",
                })

            if line_vals:
                self.env["privacy.destruction.campaign.line"].create(line_vals)

            campaign.write({"state": "review"})
            campaign.message_post(
                body=f"Balayage terminé : {len(line_vals)} document(s) identifié(s) pour destruction.",
                message_type="notification",
            )
        return True

    def action_approve(self):
        """Approve campaign for execution (Privacy Officer only)."""
        self._privacy_check_approver()
        for campaign in self:
            if campaign.state != "review":
                raise UserError(self.env._('Only campaigns under review can be approved.'))
            if not campaign.line_ids:
                raise UserError(self.env._('The campaign contains no document to destroy.'))
            # `write` names the approver and the date.
            campaign.write({"state": "approved"})
            campaign.message_post(
                body=f"Campagne approuvée par {self.env.user.name}.",
                message_type="notification",
            )
        return True

    def action_execute(self):
        """Execute destruction for all pending lines (Privacy Officer only)."""
        if not self.env.su and not self.env.user.has_group(
            "privacy_consent.group_privacy_officer"
        ):
            raise UserError(
                self.env._('Only the privacy officer can execute a destruction campaign.')
            )
        # Le registre scelle ce que l'anonymisation écrit (« Personne anonymisée… ») : dans la
        # langue du registre, pas dans celle de qui lance la campagne (comme une demande).
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue, privacy_caller_lang=self.env.lang or "en_US").action_execute()
        for campaign in self:
            if campaign.state != "approved":
                raise UserError(self.env["privacy.destruction.register"]._env_appelant()._('Only approved campaigns can be executed.'))
            campaign.write({
                "state": "executing",
                "started_at": fields.Datetime.now(),
            })

            # `sudo()` : seul le code du serveur écrit au registre (voir
            # `privacy.destruction.register.create`). L'exécutant reste la personne.
            Register = self.env["privacy.destruction.register"].sudo()

            for line in campaign.line_ids.filtered(lambda l: l.state == "pending"):
                # 🔴 Ce qu'il faut savoir avant de toucher à cette boucle.
                #
                # 1. `_execute_destruction` NE LÈVE PAS toujours quand il
                #    échoue : plusieurs de ses sorties écrivent « échec » ou
                #    « ignoré » dans l'état de la ligne et rendent la main
                #    normalement. La version d'avant la 18.0.5.0.0 enchaînait alors sur
                #    la création de l'entrée de registre et RÉÉCRIVAIT l'état à
                #    « fait ». Une ligne sautée était donc certifiée détruite.
                #    On relit donc l'état après l'appel, et on refuse de
                #    certifier ce que l'exécuteur vient de dire non fait.
                #
                # 2. Le point de sauvegarde n'est pas un ornement. Un `unlink`
                #    sur un enregistrement retenu par une clé étrangère lève une
                #    `IntegrityError` qui AVORTE la transaction : sans
                #    savepoint, l'`except` attrapait bien l'erreur mais toutes
                #    les instructions suivantes — y compris l'écriture de
                #    l'état d'échec — mouraient sur « current transaction is
                #    aborted », et la campagne entière tombait sur sa première
                #    ligne récalcitrante.
                #
                # 3. Ce que le savepoint garantit en plus : ou bien la ligne est
                #    détruite ET certifiée, ou bien ni l'un ni l'autre. Une
                #    destruction à moitié faite ne peut plus survivre à
                #    l'échec de sa certification.
                outcome = {"state": "failed", "error": "", "entry": False,
                           "applied": None}
                try:
                    with self.env.cr.savepoint():
                        line._execute_destruction()
                        if line.state != "pending":
                            # L'exécuteur s'est marqué lui-même. On garde SON
                            # verdict et son message, on annule le reste.
                            outcome["state"] = line.state
                            outcome["error"] = line.error_message or ""
                            # ⚠ Relevé AVANT la levée, qui annule le point de
                            # sauvegarde : sans ça, une ligne « Ignoré » ne
                            # garde aucune trace de ce que la primitive a
                            # répondu, et le responsable ne lit que l'erreur.
                            outcome["applied"] = {
                                "applied_label": line.applied_label or False,
                                "applied_scope": line.applied_scope or False,
                                "applied_fields": line.applied_fields or False,
                            }
                            raise _LineNotCertifiable()
                        # Create register entry
                        register_vals = {
                            "campaign_id": campaign.id,
                            "destruction_date": fields.Datetime.now(),
                            "destroyed_by_id": self.env.user.id,
                            "approved_by_id": campaign.approved_by_id.id,
                            "res_model": line.res_model,
                            "res_id": line.res_id,
                            "res_name": line.res_name,
                            "document_description": (
                                f"Destruction par campagne « {campaign.name} ». "
                                f"Document : {line.res_name}."
                            ),
                            "pi_categories": line.classification_id.pi_category if line.classification_id else "",
                            "subject_count": 1,
                            "destruction_method": line.destruction_method,
                            # 🔴 La portée vient de ce qui a été fait,
                            # pas du défaut du champ. Un pont qui surcharge
                            # `_execute_destruction` sans la renseigner retombe
                            # sur « entier », et la garde du registre l'arrête
                            # si son effet ne la justifie pas.
                            **({"destruction_scope": line.applied_scope,
                                "res_field": line.applied_fields}
                               if line.applied_scope else {}),
                            "legal_basis": self._build_line_legal_basis(line),
                            "retention_calendar_id": line.retention_calendar_id.id if line.retention_calendar_id else False,
                            "company_id": campaign.company_id.id or self.env.company.id,
                        }
                        entry = Register.create(register_vals)
                        outcome["state"] = "done"
                        outcome["entry"] = entry.id
                except _LineNotCertifiable:
                    _logger.info(
                        "Campaign %s: line %s (%s,%s) not certified — executor "
                        "reported state %s",
                        campaign.name, line.id, line.res_model, line.res_id,
                        outcome["state"],
                    )
                except destruction_ops.ProofRetained as e:
                    # 🔴 La ligne vise un consentement qui justifie encore
                    # quelque chose, ou sa preuve. Refus motivé, pas un échec : la ligne est
                    # « ignorée », sa classification reste à traiter, et la revue des
                    # lignes ignorées la porte au responsable.
                    _logger.info(
                        "Campaign %s: line %s (%s,%s) held, still a proof",
                        campaign.name, line.id, line.res_model, line.res_id)
                    outcome["state"] = "skipped"
                    outcome["error"] = "Non détruit, retenu : %s" % e
                except Exception as e:
                    _logger.exception(
                        "Campaign %s: failed to destroy line %s (%s,%s): %s",
                        campaign.name, line.id, line.res_model, line.res_id, e
                    )
                    outcome["state"] = "failed"
                    outcome["error"] = str(e)
                # ⚠ HORS du point de sauvegarde : une écriture faite dedans
                # serait annulée avec lui, et la ligne resterait « en attente »
                # à jamais, prête à être rejouée par la campagne suivante.
                line.write({
                    "state": outcome["state"],
                    "error_message": outcome["error"] or False,
                    "register_entry_id": outcome["entry"] or False,
                    **(outcome["applied"] or {}),
                })

            campaign.write({
                "state": "completed",
                "completed_at": fields.Datetime.now(),
            })
            campaign.message_post(
                body=(
                    f"Campagne terminée. "
                    f"{campaign.executed_count} détruit(s), "
                    f"{campaign.failed_count} échec(s), "
                    f"{campaign.skipped_count} ignoré(s)."
                ),
                message_type="notification",
            )
            campaign._privacy_review_skipped_lines()
        return True

    def _privacy_review_skipped_lines(self):
        """Lève une activité de revue pour les lignes qui n'ont rien retiré.

        🔴 Depuis que « rien détruit, rien
        certifié » vaut sur la campagne, une ligne dont la méthode ne retire
        rien se marque « Ignoré » et sa classification reste ACTIVE, pour ne pas
        disparaître des campagnes suivantes. Sans geste, la campagne suivante la
        rebalaye, la réignore, et personne n'est jamais saisi : des centaines de
        lignes ignorées par mois sur une base réelle, dont le défaut réel est la
        règle de conservation, pas la campagne.

        ⚠ Pas d'état terminal dédupliqué à `action_scan` : il ferait
        disparaître la classification de toutes les campagnes à venir, et
        l'obligation ne serait plus jamais honorée, en silence. Ce qui ferme la
        boucle est une décision sur la RÈGLE (choisir « Supprimer », ou déclarer
        un anonymiseur pour le modèle), donc une personne. L'activité le dit, et
        l'écart se redira tant que la règle n'aura pas changé.
        """
        self.ensure_one()
        ignorees = self.line_ids.filtered(lambda l: l.state == "skipped")
        if not ignorees:
            return False
        motifs = []
        for motif in ignorees.mapped("error_message"):
            motif = (motif or "").strip()
            if motif and motif not in motifs:
                motifs.append(motif)
        regles = ", ".join(sorted(set(
            ignorees.mapped("retention_calendar_id.name")))) or "(aucune règle nommée)"
        # ⚠ Au responsable qui a APPROUVÉ la campagne, pas à l'exécutant : sous cron,
        # `env.user` est le compte système, et une activité qui lui est assignée n'est
        # lue par personne.
        # 🔴 L'approbateur lui-même peut être le compte système
        # (campagne approuvée par un automatisme) ou un compte archivé depuis. On retombe
        # alors sur le responsable de la société, puis sur la personne qui exécute si
        # c'en est une ; sinon aucune tâche n'est créée et le journal le dit.
        Request = self.env["privacy.destruction.request"]
        reviewer = (Request._privacy_person(self.approved_by_id)
                    or Request._privacy_responsible_user(self)
                    or Request._privacy_person(self.env.user))
        if not reviewer:
            _logger.warning(
                "privacy.destruction.campaign %s: %s line(s) skipped and nobody to tell, "
                "name a privacy officer", self.id, len(ignorees))
            return True
        self.activity_schedule(
            "mail.mail_activity_data_todo",
            summary=_("Destruction: %s document(s) skipped, nothing was "
                      "removed", len(ignorees)),
            note=_(
                "<p>The campaign \"%(nom)s\" finished with %(n)s line(s) "
                "left \"Skipped\": the requested method removes nothing, "
                "or the model cannot anonymize itself. Nothing was "
                "certified and nothing was entered in the register, and "
                "the classifications remain ACTIVE, so the next campaign "
                "will see them again.</p><p><b>Retention rule(s) "
                "involved:</b> %(regles)s</p><p><b>Reasons "
                "found:</b></p><ul>%(motifs)s</ul><p>To close the loop: "
                "choose \"Delete\" on the rule, or declare "
                "\"_privacy_anonymize()\" on the target model. The gap "
                "will be reported again at every campaign until this is "
                "settled.</p>",
                nom=self.name, n=len(ignorees), regles=regles,
                motifs="".join("<li>%s</li>" % m for m in motifs[:10]),
            ),
            user_id=reviewer.id,
        )
        return True

    def _build_line_legal_basis(self, line):
        """Build legal basis text for a campaign line."""
        parts = ["Art. 23 LPRPSP (obligation de destruction)"]
        if line.retention_calendar_id and line.retention_calendar_id.legal_basis:
            parts.append(line.retention_calendar_id.legal_basis)
        return " | ".join(parts)

    def action_cancel(self):
        """Cancel the campaign."""
        for campaign in self:
            if campaign.state == "completed":
                raise UserError(self.env._('A completed campaign cannot be cancelled.'))
            campaign.write({"state": "cancelled"})
            campaign.message_post(
                body="Campagne annulée.",
                message_type="notification",
            )
        return True


class PrivacyDestructionCampaignLine(models.Model):
    """Ligne de campagne de destruction."""

    _name = "privacy.destruction.campaign.line"
    _description = "Destruction campaign line"
    _order = "state, id"

    campaign_id = fields.Many2one(
        comodel_name="privacy.destruction.campaign",
        string="Campaign",
        required=True,
        ondelete="cascade",
        index=True,
    )
    classification_id = fields.Many2one(
        comodel_name="privacy.document.classification",
        string="Classification",
        ondelete="set null",
    )

    # Snapshot (survives even if source record is deleted)
    res_model = fields.Char(string="Model")
    res_id = fields.Integer(string="ID")
    res_name = fields.Char(string="Document")

    retention_calendar_id = fields.Many2one(
        comodel_name="privacy.retention.calendar",
        string="Retention rule",
    )
    retention_expiry_date = fields.Date(
        string="End of retention",
    )

    state = fields.Selection(
        selection=[
            ("pending", "Pending"),
            ("done", "Destroyed"),
            ("failed", "Failed"),
            ("skipped", "Skipped"),
        ],
        string="State",
        default="pending",
        required=True,
        index=True,
    )
    destruction_method = fields.Selection(
        selection=[
            ("anonymize", "Anonymize"),
            ("delete", "Delete"),
            ("secure_wipe", "Secure erasure"),
            ("manual", "Manual"),
        ],
        string="Method",
        default="delete",
    )
    error_message = fields.Text(string="Error")
    # 🔴 Ce que la primitive a rendu, pour que l'entrée de registre le
    # reprenne au lieu de supposer une portée « enregistrement entier ».
    applied_label = fields.Char(string="Applied effect", readonly=True, copy=False)
    applied_scope = fields.Selection(
        selection=[("full", "Entire record"),
                   ("partial", "Part of the record")],
        string="Applied scope",
        readonly=True,
        copy=False,
    )
    applied_fields = fields.Char(
        string="Cleared fields", readonly=True, copy=False,
        help="What the anonymization removed, carried over by the register.",
    )
    register_entry_id = fields.Many2one(
        comodel_name="privacy.destruction.register",
        string="Register entry",
        ondelete="set null",
    )

    def _execute_destruction(self):
        """Execute destruction for this single line.

        Handles the actual record modification/deletion based on method.
        Validates access rights before using sudo() for the actual operation.

        ⚠ Un pont qui surcharge cette méthode DOIT relayer à ``super()`` pour
        les modèles qu'il ne possède pas. Cinq ponts la surchargent déjà et ne
        cohabitent que par ce relais ; un sixième qui l'oublierait ferait taire
        les gardes de tous les autres, en silence. La garde de
        ``privacy.destruction.register.create()`` est la seconde ligne, posée
        exprès sur une méthode que ce contournement n'atteint pas.
        """
        self.ensure_one()
        if not self.res_model or not self.res_id:
            return

        # Validate method
        valid_methods = {"anonymize", "delete", "secure_wipe", "manual"}
        if self.destruction_method and self.destruction_method not in valid_methods:
            self.write({"state": "failed", "error_message": f"Méthode invalide : {self.destruction_method}"})
            return

        try:
            record = self.env[self.res_model].browse(self.res_id)
        except KeyError:
            _logger.warning("Model %s not found, skipping", self.res_model)
            self.write({"state": "skipped", "error_message": f"Modèle {self.res_model} non trouvé"})
            return

        if not record.exists():
            _logger.info("Record %s,%s already deleted", self.res_model, self.res_id)
            self.write({"state": "skipped", "error_message": "Enregistrement déjà supprimé"})
            return

        # Verify write access before escalating to sudo
        try:
            record.check_access_rights("write")
            record.check_access_rule("write")
        except Exception as e:
            _logger.warning(
                "Access denied for %s on %s,%s: %s",
                self.env.user.login, self.res_model, self.res_id, e,
            )
            self.write({"state": "failed", "error_message": f"Accès refusé : {e}"})
            return

        # 🔴 Ce bloc portait le même défaut : « Suppression » se
        # contentait d'archiver dès que le modèle avait un champ `active`. La
        # primitive partagée supprime pour de bon, contrôle après coup, et lève
        # si l'enregistrement survit. Voir models/privacy_destruction_ops.py.
        applied = destruction_ops.destroy_record(
            record, self.destruction_method,
            company=self.campaign_id.company_id)

        # 🔴 La ligne garde la portée rendue par la primitive. Sans
        # elle, l'entrée de registre retombait sur la portée par défaut,
        # « enregistrement entier », qui affirme la disparition d'un
        # enregistrement qu'une anonymisation garde debout.
        self.write({
            "applied_label": applied.label,
            "applied_scope": applied.scope,
            "applied_fields": applied.fields or False,
        })

        # 🔴 Rien détruit, rien certifié sur la CAMPAGNE aussi, qui
        # est le chemin qui écrit le plus d'entrées au registre. Un calendrier
        # en méthode « Révision manuelle » ne touchait rien, la ligne passait à
        # « fait », la classification était archivée donc invisible aux
        # campagnes suivantes, et une entrée immuable était scellée. La ligne se
        # marque elle-même « Ignoré » : la boucle de la campagne relit son état
        # après l'appel et ne certifie pas ce qu'elle vient de dire non fait.
        if not applied.removed:
            self.write({"state": "skipped", "error_message": _(
                "%s: nothing was removed, so nothing is certified and the "
                "classification remains to be processed.", applied.label)})
            return

        # 🔴 Le nom se relit APRÈS l'anonymisation, sur la ligne et sur
        # la classification. Le socle recopie `res_name` dans l'entrée de
        # registre, la seule table qui refuse `write` et `unlink` : sur une
        # fiche devenue « Personne anonymisée », il y scellait le nom d'avant,
        # qui survivait ainsi à son propre effacement. Trois ponts le faisaient
        # déjà chacun pour son modèle ; le socle le fait pour tous.
        if applied.scope == "partial":
            destruction_ops.refresh_res_name(record, self, self.classification_id)

        # Deactivate the classification
        if self.classification_id:
            self.classification_id.write({"active": False})

    def action_skip(self):
        """Manually skip this line."""
        for line in self:
            if line.state != "pending":
                continue
            line.write({"state": "skipped", "error_message": "Ignoré manuellement"})
        return True
