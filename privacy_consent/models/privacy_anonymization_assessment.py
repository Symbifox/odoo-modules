import logging
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


class PrivacyAnonymizationAssessment(models.Model):
    """Évaluation d'anonymisation (Règlement A-2.1, r. 0.1).

    Workflow d'évaluation des 3 critères du Règlement sur l'anonymisation
    des renseignements personnels (mai 2024) :
    1. Individualisation — impossibilité d'isoler une personne
    2. Corrélation — impossibilité de relier des jeux de données
    3. Inférence — impossibilité de déduire des RP

    🔴 L'évaluation était facultative : aucun exécuteur ne la
    lisait, et seul le tableau de bord la comptait. Elle est maintenant la
    condition de toute anonymisation faite par le module : la primitive
    (`privacy_destruction_ops`) et les travaux planifiés qui anonymisent lisent
    `_privacy_valid_for()` AVANT de toucher à quoi que ce soit, et refusent sans
    évaluation complétée, approuvée et à jour pour le modèle visé. Elle porte
    aussi ce que le règlement demande et qui manquait : les fins (art. 3), la
    personne qui supervise (art. 4), les autres renseignements disponibles
    (art. 5 et 7), les mesures de protection (art. 6) et les moyens nécessaires
    pour réidentifier (art. 7).
    """

    _name = "privacy.anonymization.assessment"
    _description = "Anonymization assessment"
    _inherit = ["mail.thread", "mail.activity.mixin", "privacy.framework.mixin"]
    _order = "create_date desc, id desc"

    # 🔴 Section 7 of the Regulation asks that the analysis show
    # VERY low residual risks of re-identification. The scale stopped at "low", and an
    # assessment rated "low" on the three criteria allowed an anonymization. "Very low"
    # is the level an anonymization now asks for. An assessment already rated "low" is
    # not renamed: it no longer allows an anonymization, and is assessed again.
    RISK_LEVELS = [
        ("very_low", "Very low"),
        ("low", "Low"),
        ("medium", "Medium"),
        ("high", "High"),
    ]

    name = fields.Char(
        string="Name",
        required=True,
        tracking=True,
    )
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("analysis", "Analysis in progress"),
            ("completed", "Completed"),
            ("reassessment_due", "Reassessment required"),
        ],
        string="State",
        default="draft",
        required=True,
        tracking=True,
        index=True,
    )
    dataset_description = fields.Text(
        string="Dataset description",
        required=True,
        help="Full description of the data to be anonymized",
    )

    # === What this assessment covers ===
    applies_to_model = fields.Char(
        string="Model covered",
        index=True,
        tracking=True,
        help="Technical name of the model whose records this assessment covers, for "
             "example \"resource.booking\". An anonymization reads the assessment of the "
             "model it is about to anonymize, and is refused when none is valid.",
    )
    retention_calendar_id = fields.Many2one(
        comodel_name="privacy.retention.calendar",
        string="Retention rule",
        ondelete="set null",
        help="The retention rule that anonymizes these records, when there is one.",
    )
    # === Section 3: purposes, established before the process starts ===
    intended_purposes = fields.Text(
        string="Purposes of the anonymized information",
        help="Section 3 of the Regulation: the purposes for which the organization "
             "intends to use the anonymized information, established before the "
             "anonymization process starts.",
    )
    # === Section 4: supervision by a competent person ===
    supervisor_partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Supervised by",
        tracking=True,
        ondelete="restrict",
        help="Section 4 of the Regulation: the person competent in the field under "
             "whose supervision the anonymization process is carried out.",
    )
    supervisor_competence = fields.Char(
        string="Competence of the supervising person",
        help="What makes this person competent in the field: function, training, "
             "experience.",
    )
    # === Sections 5 and 7: what else could identify, and at what cost ===
    other_information_analysis = fields.Text(
        string="Other reasonably available information",
        help="Sections 5 and 7 of the Regulation: the risk that other reasonably "
             "available information, in particular in the public space, be used to "
             "identify a person directly or indirectly.",
    )
    reidentification_means = fields.Text(
        string="Means needed to re-identify",
        help="Section 7 of the Regulation: the means needed to re-identify the persons, "
             "considering in particular the effort, the resources and the know-how they "
             "require.",
    )
    # === Section 6: protection and security measures ===
    protection_measures = fields.Text(
        string="Protection and security measures",
        help="Section 6 of the Regulation: the reasonable protection and security "
             "measures established to reduce the re-identification risks.",
    )

    # === Step 1: Direct identifier removal ===
    direct_identifiers_removed = fields.Boolean(
        string="Direct identifiers removed",
        help="Direct identifiers have been removed from the dataset",
    )
    identifiers_list = fields.Text(
        string="List of removed identifiers",
        help="Name, SIN, email, phone, address, etc.",
    )
    removal_technique = fields.Selection(
        selection=[
            ("deletion", "Deletion"),
            ("masking", "Masking"),
            ("pseudonymization", "Pseudonymization"),
            ("generalization", "Generalization"),
        ],
        string="Removal technique",
    )

    # === Step 2: Individualization criterion ===
    individualization_risk = fields.Selection(
        selection=RISK_LEVELS,
        string="Individualization risk",
        help="Can a person be singled out or distinguished within the dataset?",
    )
    individualization_analysis = fields.Text(
        string="Individualization analysis",
        help="Detailed assessment of the individualization risk",
    )
    individualization_mitigations = fields.Text(
        string="Measures: individualization",
        help="Techniques applied to prevent individualization",
    )

    # === Step 3: Correlation criterion ===
    correlation_risk = fields.Selection(
        selection=RISK_LEVELS,
        string="Correlation risk",
        help="Can datasets concerning the same person be linked?",
    )
    correlation_analysis = fields.Text(
        string="Correlation analysis",
        help="Detailed assessment of the correlation risk",
    )
    correlation_mitigations = fields.Text(
        string="Measures: correlation",
        help="Techniques applied to prevent correlation",
    )

    # === Step 4: Inference criterion ===
    inference_risk = fields.Selection(
        selection=RISK_LEVELS,
        string="Inference risk",
        help="Can personal information be inferred from other data?",
    )
    inference_analysis = fields.Text(
        string="Inference analysis",
        help="Detailed assessment of the inference risk",
    )
    inference_mitigations = fields.Text(
        string="Measures: inference",
        help="Techniques applied to prevent inference",
    )

    # === Overall result ===
    overall_risk = fields.Selection(
        selection=RISK_LEVELS,
        string="Overall risk",
        compute="_compute_overall_risk",
        store=True,
        help="Highest risk level of the 3 criteria",
    )
    is_effectively_anonymous = fields.Boolean(
        string="Effectively anonymous",
        compute="_compute_overall_risk",
        store=True,
        help="True only if all 3 criteria are rated very low risk, which is what "
             "section 7 of the Regulation asks the analysis to show",
    )
    techniques_used = fields.Text(
        string="Techniques used",
        help="k-anonymity, l-diversity, differential privacy, noise, etc.",
    )

    # === Assessment metadata ===
    assessed_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Assessed by",
        default=lambda self: self.env.user,
        tracking=True,
    )
    assessment_date = fields.Date(
        string="Assessment date",
        tracking=True,
    )
    approved_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Approved by (privacy officer)",
        tracking=True,
        copy=False,
        ondelete="restrict",
        help="The person in charge of the protection of personal "
             "information (title depends on the applicable framework: "
             "RPRP, DPO, Privacy Officer, etc.)",
    )
    approval_date = fields.Date(
        string="Approval date",
        tracking=True,
        copy=False,
    )

    # === Reassessment (Section 8 of Regulation) ===
    reassessment_interval_months = fields.Integer(
        string="Reassessment interval (months)",
        default=12,
        help="Number of months between periodic reassessments",
    )
    next_reassessment_date = fields.Date(
        string="Next reassessment",
        compute="_compute_next_reassessment_date",
        store=True,
    )
    parent_assessment_id = fields.Many2one(
        comodel_name="privacy.anonymization.assessment",
        string="Previous assessment",
        ondelete="restrict",
        help="Assessment that this one reassesses",
    )
    child_assessment_ids = fields.One2many(
        comodel_name="privacy.anonymization.assessment",
        inverse_name="parent_assessment_id",
        string="Reassessments",
    )

    # === Does it allow an anonymization? ===
    anonymization_ready = fields.Boolean(
        string="Allows anonymization",
        compute="_compute_anonymization_readiness",
        help="True when an anonymization of the model covered may rely on this "
             "assessment: completed, approved, up to date and with nothing missing.",
    )
    anonymization_gaps = fields.Text(
        string="Missing before anonymizing",
        compute="_compute_anonymization_readiness",
    )
    job_request_date = fields.Date(
        string="Asked for by a scheduled job on",
        readonly=True,
        copy=False,
        help="The day a scheduled job that anonymizes this model found no valid "
             "assessment and asked for this one. It asks once.",
    )

    # Company
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
    )

    # Valid state transitions (from → set of allowed to states)
    _STATE_TRANSITIONS = {
        "draft": {"analysis"},
        "analysis": {"completed"},
        "completed": {"reassessment_due"},
        "reassessment_due": {"analysis", "completed"},
    }

    # 🔴 Since an anonymization relies on the approval, the approval has to
    # mean something: only the approval action writes it, and it covers what was written
    # when it was given.
    _APPROVAL_FIELDS = ("approved_by_id", "approval_date")
    # What the approval covers. Changing one of these after the approval withdraws it.
    # 🔴 Who assessed, when, under which framework, under which name and as
    # the reassessment of which assessment are part of it too. They were not, and an
    # approved assessment could be redated or attributed to someone else and stay approved.
    _APPROVAL_COVERS = (
        "name", "assessed_by_id", "assessment_date", "framework_id", "parent_assessment_id",
        "dataset_description", "applies_to_model", "retention_calendar_id", "company_id",
        "intended_purposes", "supervisor_partner_id", "supervisor_competence",
        "direct_identifiers_removed", "identifiers_list", "removal_technique",
        "individualization_risk", "individualization_analysis", "individualization_mitigations",
        "correlation_risk", "correlation_analysis", "correlation_mitigations",
        "inference_risk", "inference_analysis", "inference_mitigations",
        "techniques_used", "other_information_analysis", "reidentification_means",
        "protection_measures", "reassessment_interval_months",
    )

    # 🔴 Section 8 asks for a PERIODIC reassessment and leaves the
    # period to the organization, according to the residual risks. An interval of 1200
    # months satisfied the module and reassessed nothing. The bound is a proposal of this
    # module, not a figure of the Regulation: 60 months, or the system parameter below.
    _MAX_INTERVAL_KEY = "privacy_consent.assessment_max_reassessment_months"
    _MAX_INTERVAL_DEFAULT = 60
    # A scheduled job that still finds no valid assessment asks again after this many days,
    # when no task is open on the assessment.
    JOB_REQUEST_REPEAT_DAYS = 30

    @api.model
    def _privacy_max_reassessment_months(self):
        raw = self.env["ir.config_parameter"].sudo().get_param(
            self._MAX_INTERVAL_KEY, self._MAX_INTERVAL_DEFAULT)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = self._MAX_INTERVAL_DEFAULT
        return value if value > 0 else self._MAX_INTERVAL_DEFAULT

    @api.constrains("reassessment_interval_months")
    def _check_reassessment_interval(self):
        maximum = self._privacy_max_reassessment_months()
        for record in self:
            if not 1 <= record.reassessment_interval_months <= maximum:
                raise ValidationError(self.env._(
                    "The reassessment interval must be between 1 and %(max)s months: an "
                    "anonymization is reassessed periodically (section 8 of the "
                    "Regulation), and this module does not let the period exceed "
                    "%(max)s months.", max=maximum))

    @api.constrains("applies_to_model")
    def _check_applies_to_model(self):
        # 🔴 " res.partner " (with spaces) or "Res.Partner" showed
        # "allows anonymization" on the form and covered nothing; a model that does not
        # exist did the same. The name is normalized when it is written (`_privacy_clean`)
        # and has to be a model of this database.
        for record in self:
            name = record.applies_to_model
            if name and name not in self.env:
                raise ValidationError(self.env._(
                    "\"%(name)s\" is not a model of this database. Give the technical "
                    "name of the model whose records are anonymized, for example "
                    "\"resource.booking\".", name=name))

    @api.model
    def _privacy_clean(self, vals):
        """`vals` with the model name normalized: no spaces around it, lower case."""
        if isinstance(vals.get("applies_to_model"), str):
            vals = dict(vals, applies_to_model=vals["applies_to_model"].strip().lower() or False)
        return vals

    def _privacy_refuse_hand_written_approval(self, vals_list):
        """Only `action_approve` names who approved, and when.

        `readonly` would hold on the screen only, and the write access of a privacy
        manager is enough to name an approver by RPC. The context flag alone is not a
        guard, a caller sets its own context: `su` is also asked for, which an RPC call
        never has. Emptying the approval stays allowed: it only stops what relied on it.
        """
        if self.env.su and self.env.context.get("privacy_assessment_approving"):
            return
        if any(vals.get(name) for vals in vals_list for name in self._APPROVAL_FIELDS):
            raise UserError(self.env._(
                "The approval of an anonymization assessment is given with the "
                "\"Approve\" button, by the privacy officer: the approver and the "
                "approval date cannot be set by hand."))

    def _privacy_approval_no_longer_covers(self, vals):
        """The approved assessments of `self` that `vals` changes under their approval."""
        covered = [name for name in self._APPROVAL_COVERS if name in vals]
        reopening = vals.get("state") in ("analysis", "completed")
        changed = self.browse()
        for record in self.filtered("approved_by_id"):
            if reopening and record.state == "reassessment_due":
                # Analysed again: the former approval does not cover the new analysis.
                changed |= record
                continue
            for name in covered:
                current = record._fields[name].convert_to_write(record[name], record)
                if (current or False) != (vals[name] or False):
                    changed |= record
                    break
        return changed

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create([self._privacy_clean(vals) for vals in vals_list])
        # 🔴 The RECORDS are judged, not the values. Reading `vals`
        # only, a `default_approved_by_id` in the caller's context gave birth to an
        # approved assessment, and an anonymization went through on it.
        if not (self.env.su and self.env.context.get("privacy_assessment_approving")):
            if records.filtered(lambda r: r.approved_by_id or r.approval_date):
                raise UserError(self.env._(
                    "The approval of an anonymization assessment is given with the "
                    "\"Approve\" button, by the privacy officer: the approver and the "
                    "approval date cannot be set by hand."))
        return records

    def write(self, vals):
        """Enforce valid state transitions."""
        vals = self._privacy_clean(vals)
        self._privacy_refuse_hand_written_approval([vals])
        # 🔴 The flag is honoured for the system account only. A
        # caller sets its own context, and a privacy manager skipped the analysis with it.
        skip = self.env.context.get("skip_state_validation") and self.env.uid == SUPERUSER_ID
        if "state" in vals and not skip:
            new_state = vals["state"]
            for record in self:
                allowed = self._STATE_TRANSITIONS.get(record.state, set())
                if new_state != record.state and new_state not in allowed:
                    raise UserError(
                        self.env._('Invalid state transition: "%(old)s" → "%(new)s". Use the action buttons.', old=record.state, new=new_state)
                    )
        withdrawn = self.browse()
        if not any(name in vals for name in self._APPROVAL_FIELDS):
            withdrawn = self._privacy_approval_no_longer_covers(vals)
        res = super().write(vals)
        if withdrawn:
            super(PrivacyAnonymizationAssessment, withdrawn).write({
                "approved_by_id": False,
                "approval_date": False,
            })
            for record in withdrawn:
                # `_message_log` notifies nobody: the trace is for whoever opens the form.
                record._message_log(body=self.env._(
                    "Approval withdrawn: the assessment was changed after it was "
                    "approved. It no longer allows any anonymization until the privacy "
                    "officer approves it again."))
        return res

    # ------------------------------------------------------------------
    # What an anonymization reads before it touches anything
    # ------------------------------------------------------------------

    def _privacy_anonymization_gaps(self):
        """What is missing before an anonymization may rely on this assessment.

        A list of short phrases, empty when nothing is missing. Each one names what the
        Regulation respecting the anonymization of personal information asks for, or what
        this module asks for on top of it (the privacy officer's approval).
        """
        self.ensure_one()
        _ = self.env._
        gaps = []
        if self.state != "completed":
            gaps.append(_("the assessment is not completed"))
        if not self.approved_by_id:
            gaps.append(_("the privacy officer has not approved it"))
        if not (self.applies_to_model or "").strip():
            gaps.append(_("the model covered"))
        if not (self.intended_purposes or "").strip():
            gaps.append(_("the purposes of the anonymized information (section 3)"))
        if not self.supervisor_partner_id:
            gaps.append(_("the person who supervises the process (section 4)"))
        if not self.direct_identifiers_removed:
            gaps.append(_("the removal of the direct identifiers (section 5)"))
        if not (self.other_information_analysis or "").strip():
            gaps.append(_("the other reasonably available information (sections 5 and 7)"))
        if not (self.techniques_used or "").strip():
            gaps.append(_("the anonymization techniques (section 6)"))
        if not (self.protection_measures or "").strip():
            gaps.append(_("the protection and security measures (section 6)"))
        if not (self.reidentification_means or "").strip():
            gaps.append(_("the means needed to re-identify (section 7)"))
        if not self.is_effectively_anonymous:
            gaps.append(_("the three criteria are not all rated very low risk (section 7 "
                          "asks the analysis to show very low residual risks)"))
        if not self.assessment_date:
            gaps.append(_("the date the analysis was completed (section 9)"))
        if not 1 <= self.reassessment_interval_months <= self._privacy_max_reassessment_months():
            gaps.append(_("a reassessment interval between 1 and %s months (section 8)",
                          self._privacy_max_reassessment_months()))
        if not self.next_reassessment_date:
            gaps.append(_("the date of the next periodic reassessment (section 8)"))
        elif self.next_reassessment_date <= fields.Date.context_today(self):
            gaps.append(_("the periodic reassessment is due since %s (section 8)",
                          self.next_reassessment_date))
        return gaps

    def _compute_anonymization_readiness(self):
        for record in self:
            gaps = record._privacy_anonymization_gaps()
            record.anonymization_ready = not gaps
            record.anonymization_gaps = "\n".join("- %s" % gap for gap in gaps) or False

    @api.model
    def _privacy_scope_domain(self, model_name, company=None):
        """The assessments that cover `model_name` for `company`.

        🔴 Without a company, EVERY company's assessment matched, and
        a rule shared between companies anonymized under the assessment of another one.
        No company given means the current one; an assessment of another company never
        counts. One without a company covers them all.
        """
        company = company or self.env.company
        return [("applies_to_model", "=", model_name),
                ("company_id", "in", [company.id, False])]

    @api.model
    def _privacy_valid_for(self, model_name, company=None):
        """The assessment that allows anonymizing `model_name`, or an empty recordset.

        Read by every path that anonymizes, BEFORE it touches a record: a refusal at the
        register would come after the anonymization. `sudo()`: the reader is often a
        scheduled job, or someone who destroys without belonging to the privacy groups.
        """
        candidates = self.sudo().search(
            self._privacy_scope_domain(model_name, company)
            + [("state", "=", "completed"), ("approved_by_id", "!=", False)],
            order="approval_date desc, id desc")
        for assessment in candidates:
            if not assessment._privacy_anonymization_gaps():
                return assessment
        return self.sudo().browse()

    @api.model
    def _privacy_refusal_for(self, model_name, company=None):
        """The sentence that refuses an anonymization of `model_name`; '' when it is allowed."""
        if self._privacy_valid_for(model_name, company):
            return ""
        label = self.env["ir.model"].sudo()._get(model_name).name or model_name
        latest = self.sudo().search(
            self._privacy_scope_domain(model_name, company), order="id desc", limit=1)
        if latest:
            return self.env._(
                "Anonymizing \"%(label)s\" (%(model)s) is refused: the anonymization "
                "assessment \"%(name)s\" does not allow it yet. Missing: %(gaps)s. "
                "Nothing was anonymized.",
                label=label, model=model_name, name=latest.name,
                gaps="; ".join(latest._privacy_anonymization_gaps()))
        return self.env._(
            "Anonymizing \"%(label)s\" (%(model)s) is refused: no anonymization "
            "assessment covers this model. The Regulation respecting the anonymization "
            "of personal information (sections 3 to 7) asks for purposes set "
            "beforehand, a competent supervisor and an analysis of the "
            "re-identification risks; this module reads them in an assessment that is "
            "completed and that the privacy officer has approved. Nothing was "
            "anonymized. Write the assessment under Privacy, Anonymization "
            "assessments, or choose \"Deletion\".",
            label=label, model=model_name)

    @api.model
    def _privacy_ask_for(self, model_name, company=None, rule=None):
        """A scheduled job found no valid assessment for `model_name`: ask for one.

        The job runs every day and stays stopped until the assessment is approved. The
        request is remembered on the assessment (`job_request_date`), not on the task: a
        task marked done without the assessment being written does not come back the next
        day. When no assessment covers the model at all, a draft is created to carry the
        request. When nobody can be asked, nothing is created nor remembered, and the
        request is made at the first run after a privacy officer is named. An approval
        forgets the request (`_privacy_forget_job_request`): the day that assessment
        lapses, the job asks again.

        🔴 It asked ONCE. The task ticked off without the assessment
        being written, the job stayed stopped for good and nobody was told again. It now
        asks again when the assessment is still missing, no task is open on it and the
        last request is `JOB_REQUEST_REPEAT_DAYS` days old.

        Returns the assessment that carries the request, or an empty recordset.
        """
        Assessment = self.sudo()
        company = company or self.env.company
        scope = self._privacy_scope_domain(model_name, company)
        Request = self.env["privacy.destruction.request"]
        asked = Assessment.search(
            scope + [("job_request_date", "!=", False)], order="id desc", limit=1)
        latest = asked or Assessment.search(scope, order="id desc", limit=1)
        user = Request._privacy_responsible_user(latest or Assessment, company=company,
                                                 operation="write")
        if not user:
            if not asked:
                _logger.warning(
                    "privacy_consent: no valid anonymization assessment for %s and nobody "
                    "to ask for one: name a privacy officer", model_name)
            return asked or Assessment.browse()
        today = fields.Date.context_today(self.with_context(tz=user.tz or "UTC"))
        if asked:
            again = asked.job_request_date + timedelta(days=self.JOB_REQUEST_REPEAT_DAYS)
            if today < again or asked.activity_ids:
                return asked
        label = self.env["ir.model"].sudo()._get(model_name).name or model_name
        if not latest:
            latest = Assessment.create({
                "name": self.env._("Anonymization of %(label)s (%(rule)s)",
                                   label=label, rule=rule.code if rule else model_name),
                "dataset_description": self.env._(
                    "Records of \"%(label)s\" (%(model)s) that a scheduled job "
                    "anonymizes at the end of their retention. To be completed: what "
                    "these records contain and what remains once anonymized.",
                    label=label, model=model_name),
                "applies_to_model": model_name,
                "retention_calendar_id": rule.id if rule else False,
                "company_id": company.id,
                "assessed_by_id": user.id,
            })
        latest.job_request_date = today
        latest.activity_schedule(
            "mail.mail_activity_data_todo",
            summary=self.env._("Anonymization stopped: assessment required"),
            note=self.env._(
                "A scheduled job is due to anonymize \"%(label)s\" (%(model)s) and no "
                "anonymization assessment allows it. It anonymizes nothing until this "
                "assessment is completed and approved by the privacy officer. This task "
                "comes back every %(days)s days as long as the assessment is missing.",
                label=label, model=model_name, days=self.JOB_REQUEST_REPEAT_DAYS),
            user_id=user.id,
            date_deadline=today,
        )
        return latest

    def _privacy_forget_job_request(self):
        """An assessment was approved: the request a stopped job made is answered."""
        for record in self.sudo():
            if not record.applies_to_model:
                continue
            record.search(
                record._privacy_scope_domain(record.applies_to_model, record.company_id)
                + [("job_request_date", "!=", False)]
            ).write({"job_request_date": False})

    @api.depends("individualization_risk", "correlation_risk", "inference_risk")
    def _compute_overall_risk(self):
        risk_order = {"high": 4, "medium": 3, "low": 2, "very_low": 1, False: 0}
        risk_reverse = {4: "high", 3: "medium", 2: "low", 1: "very_low", 0: False}
        for record in self:
            risks = [
                risk_order.get(record.individualization_risk, 0),
                risk_order.get(record.correlation_risk, 0),
                risk_order.get(record.inference_risk, 0),
            ]
            max_risk = max(risks)
            record.overall_risk = risk_reverse[max_risk]
            record.is_effectively_anonymous = (
                max_risk == 1
                and all(r == 1 for r in risks)
            )

    @api.depends("approval_date", "reassessment_interval_months")
    def _compute_next_reassessment_date(self):
        for record in self:
            if record.approval_date and record.reassessment_interval_months:
                record.next_reassessment_date = (
                    record.approval_date
                    + relativedelta(months=record.reassessment_interval_months)
                )
            else:
                record.next_reassessment_date = False

    def action_start_analysis(self):
        """Move to analysis state."""
        for record in self:
            if record.state != "draft":
                raise UserError(self.env._('Only draft assessments can be started.'))
            record.write({"state": "analysis"})
            record.message_post(
                body="Analyse d'anonymisation démarrée.",
                message_type="notification",
            )
        return True

    def action_complete(self):
        """Complete the analysis — validates all 3 criteria are filled."""
        for record in self:
            if record.state not in ("analysis", "reassessment_due"):
                raise UserError(self.env._('The assessment must be under analysis to be completed.'))
            # Validate all 3 criteria
            missing = []
            if not record.individualization_risk:
                missing.append("individualisation")
            if not record.correlation_risk:
                missing.append("corrélation")
            if not record.inference_risk:
                missing.append("inférence")
            if missing:
                raise UserError(
                    "Les critères suivants doivent être évalués avant de compléter : "
                    + ", ".join(missing)
                )
            record.write({
                "state": "completed",
                "assessment_date": fields.Date.today(),
            })
            # Post summary
            record.message_post(
                body=(
                    f"Évaluation complétée. Risque global : {record.overall_risk}. "
                    f"Effectivement anonyme : {'Oui' if record.is_effectively_anonymous else 'Non'}."
                ),
                message_type="notification",
            )
        return True

    def action_approve(self):
        """Privacy Officer approval (Privacy Officer only)."""
        # The group is read on the PERSON, not on the access rights
        # that `sudo()` lifts. Only the system account itself goes without it.
        if self.env.uid != SUPERUSER_ID and not self.env.user.has_group(
            "privacy_consent.group_privacy_officer"
        ):
            raise UserError(
                self.env._('Only the privacy officer can approve an anonymization assessment.')
            )
        for record in self:
            if record.state != "completed":
                raise UserError(self.env._('Only completed assessments can be approved.'))
            # The group was checked above: `su` and the flag open the one door that
            # `_privacy_refuse_hand_written_approval` keeps shut.
            record.sudo().with_context(privacy_assessment_approving=True).write({
                "approved_by_id": self.env.user.id,
                "approval_date": fields.Date.today(),
            })
            record._privacy_forget_job_request()
            record.message_post(
                body=f"Évaluation approuvée par {self.env.user.name}.",
                message_type="notification",
            )
        return True

    def action_create_reassessment(self):
        """Create a new assessment linked to this one for periodic reassessment."""
        self.ensure_one()
        new = self.copy({
            "name": f"Réévaluation — {self.name}",
            "state": "draft",
            "parent_assessment_id": self.id,
            "assessed_by_id": self.env.user.id,
            "assessment_date": False,
            "approved_by_id": False,
            "approval_date": False,
        })
        return {
            "type": "ir.actions.act_window",
            "res_model": "privacy.anonymization.assessment",
            "res_id": new.id,
            "views": [[False, "form"]],
            "target": "current",
        }

    @api.model
    def cron_check_reassessment_due(self):
        """Flag assessments past their reassessment date."""
        # Travail planifié : contexte sans langue, donc la SOURCE (anglaise depuis 18.0.6.1.0)
        # pour le suivi, les activités et les journaux. On écrit dans la langue de la maison.
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue).cron_check_reassessment_due()
        today = fields.Date.today()
        due = self.search([
            ("state", "=", "completed"),
            ("next_reassessment_date", "<=", today),
            ("next_reassessment_date", "!=", False),
        ])
        Request = self.env["privacy.destruction.request"]
        for assessment in due:
            # Only flag if no child reassessment already exists
            if not assessment.child_assessment_ids:
                # The author of the assessment when a person reads
                # that account, else the privacy officer. It used to fall back on the
                # current user, which is the system account under this job.
                user = (Request._privacy_person(assessment.assessed_by_id)
                        or Request._privacy_responsible_user(assessment))
                if not user:
                    # Nobody to tell: left as it is, so it is flagged at the first run
                    # after a privacy officer is named. It allows no anonymization in the
                    # meantime: `_privacy_anonymization_gaps` reads the date itself.
                    _logger.warning(
                        "Anonymization assessment %s is due for reassessment and nobody "
                        "can be told: name a privacy officer", assessment.id)
                    continue
                assessment.write({"state": "reassessment_due"})
                assessment.activity_schedule(
                    "mail.mail_activity_data_todo",
                    note=(
                        f"La réévaluation d'anonymisation « {assessment.name} » "
                        f"est due depuis le {assessment.next_reassessment_date}."
                    ),
                    user_id=user.id,
                )
                _logger.info(
                    "Anonymization assessment %s flagged for reassessment", assessment.name
                )
