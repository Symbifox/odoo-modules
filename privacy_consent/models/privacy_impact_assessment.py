from odoo import api, fields, models
from odoo.exceptions import UserError


class PrivacyImpactAssessment(models.Model):
    """Privacy impact assessment (in Québec: « évaluation des facteurs relatifs à la vie
    privée », EFVP).

    A register of the assessments that were made, not a tool to write them: most are
    written in a document, which is attached here with the facts that let the
    organisation show the assessment was done, when, on what, and with whom.

    Two triggers in the Québec private sector Act:

    * s. 3.3: any project to acquire, develop or overhaul an information system or an
      electronic service delivery involving personal information. The privacy officer
      is consulted from the start; the project must let a person receive their
      computerised information in a structured, commonly used format; the assessment is
      proportionate to the sensitivity, purpose, quantity, distribution and medium.
    * s. 17: BEFORE communicating personal information outside Québec, or entrusting it
      to someone outside Québec. The assessment weighs the sensitivity, the purpose, the
      protection measures (contractual ones included) and the legal regime of the State;
      the communication may take place if the protection is adequate, and it is covered
      by a written agreement.

    A completed assessment is not rewritten: the privacy officer reopens it, which is
    recorded, or a new one supersedes it.
    """

    _name = "privacy.impact.assessment"
    _description = "Privacy impact assessment"
    _inherit = ["mail.thread", "mail.activity.mixin", "privacy.framework.mixin"]
    _order = "completed_on desc, id desc"

    #: What a completed assessment no longer lets anyone but the system change.
    _FROZEN_WHEN_DONE = (
        "name", "trigger", "company_id", "purpose_ids", "description",
        "information_categories", "proportionality", "officer_partner_id",
        "officer_consulted_on", "portability_ok", "risks", "measures", "destination",
        "recipient_partner_id", "recipient_role", "legal_regime", "protection_measures",
        "adequate_protection", "agreement_date", "agreement_file", "agreement_filename",
        "conclusion", "document_file", "document_filename", "completed_on", "completed_by",
    )

    name = fields.Char(
        string="Project or communication assessed", required=True, tracking=True)
    company_id = fields.Many2one(
        comodel_name="res.company", string="Company", required=True,
        default=lambda self: self.env.company)
    trigger = fields.Selection(
        selection=[
            ("system", "Information system or electronic service project"),
            ("cross_border", "Communication outside the jurisdiction"),
            ("other", "Other"),
        ],
        string="Reason for the assessment", required=True, default="system", tracking=True,
        help="Why this assessment is made. In Québec: a project to acquire, develop or "
             "overhaul an information system or an electronic service delivery (s. 3.3), "
             "or a communication of personal information outside Québec (s. 17).",
    )
    state = fields.Selection(
        selection=[
            ("draft", "In progress"),
            ("done", "Completed"),
            ("superseded", "Superseded"),
        ],
        string="State", required=True, default="draft", tracking=True, index=True,
        copy=False,
    )
    purpose_ids = fields.Many2many(
        comodel_name="privacy.purpose",
        relation="privacy_impact_assessment_purpose_rel",
        column1="assessment_id", column2="purpose_id",
        string="Purposes concerned",
    )
    description = fields.Text(
        string="What the project does with personal information",
        help="Collection, use, communication, keeping and destruction involved.")
    information_categories = fields.Text(
        string="Personal information concerned")
    proportionality = fields.Text(
        string="Proportionality",
        help="The assessment is proportionate to the sensitivity of the information, the "
             "purpose of its use, its quantity, its distribution and its medium. Say here "
             "how each was weighed.",
    )
    officer_partner_id = fields.Many2one(
        comodel_name="res.partner", string="Privacy officer consulted", tracking=True)
    officer_consulted_on = fields.Date(
        string="Officer consulted on", tracking=True,
        help="The privacy officer is consulted from the start of the project.")
    portability_ok = fields.Boolean(
        string="Structured format available",
        help="The project lets a person receive the computerised information collected "
             "from them in a structured, commonly used technological format.",
    )
    risks = fields.Text(string="Risks identified")
    measures = fields.Text(string="Protection measures retained")

    # --- communication outside the jurisdiction -------------------------------------
    destination = fields.Char(
        string="Destination", tracking=True,
        help="The State (province, country) where the information would be communicated "
             "or kept.")
    recipient_partner_id = fields.Many2one(
        comodel_name="res.partner", string="Recipient", tracking=True)
    recipient_role = fields.Selection(
        selection=[
            ("recipient", "Receives the information for its own purposes"),
            ("processor", "Collects, uses, communicates or keeps it on our behalf"),
        ],
        string="Role of the recipient",
    )
    legal_regime = fields.Text(
        string="Legal regime of the destination",
        help="The legal regime applicable in the State of destination, in particular the "
             "personal information protection principles that apply there.")
    protection_measures = fields.Text(
        string="Protection the information would have",
        help="The protection measures, including contractual ones, the information would "
             "benefit from.")
    adequate_protection = fields.Selection(
        selection=[("yes", "Adequate"), ("no", "Not adequate")],
        string="Protection found", tracking=True,
        help="The communication may take place only if the assessment shows the "
             "information would have adequate protection.")
    agreement_date = fields.Date(
        string="Written agreement signed on", tracking=True,
        help="The communication is covered by a written agreement that takes the results "
             "of the assessment into account.")
    agreement_file = fields.Binary(string="Written agreement", attachment=True)
    agreement_filename = fields.Char(string="Agreement file name")

    # --- outcome ----------------------------------------------------------------------
    conclusion = fields.Text(string="Conclusion", tracking=True)
    document_file = fields.Binary(string="Assessment document", attachment=True)
    document_filename = fields.Char(string="Document file name")
    completed_on = fields.Date(string="Completed on", readonly=True, copy=False, tracking=True)
    completed_by = fields.Many2one(
        comodel_name="res.users", string="Completed by", readonly=True, copy=False)
    review_date = fields.Date(
        string="Review by",
        help="When the assessment should be looked at again (a change to the project, to "
             "the recipient or to the law of the destination).")
    superseded_by_id = fields.Many2one(
        comodel_name="privacy.impact.assessment", string="Superseded by", copy=False,
        tracking=True)
    # Reopening empties `completed_on`: this stays, so that an assessment that was
    # completed once is never deleted, even reopened.
    was_completed = fields.Boolean(
        string="Was completed once", readonly=True, copy=False,
        help="Set when the assessment is completed, and kept if it is reopened: an "
             "assessment that was completed once cannot be deleted.")

    #: Written by the buttons only, as the system: never by a user, in any state.
    _SYSTEM_ONLY = ("state", "superseded_by_id", "completed_on", "completed_by",
                    "was_completed")

    # ------------------------------------------------------------------ workflow

    def action_complete(self):
        """Complete the assessment: the facts that make it one must be there."""
        for record in self:
            if record.state != "draft":
                raise UserError(self.env._("Only an assessment in progress can be completed."))
            missing = []
            if not (record.conclusion or "").strip():
                missing.append(record._fields["conclusion"]._description_string(self.env))
            if not record.officer_consulted_on:
                missing.append(
                    record._fields["officer_consulted_on"]._description_string(self.env))
            if record.trigger == "cross_border":
                for name in ("destination", "adequate_protection"):
                    if not record[name]:
                        missing.append(record._fields[name]._description_string(self.env))
            if missing:
                raise UserError(self.env._(
                    "This assessment cannot be completed yet. Missing: %s.",
                    ", ".join(missing)))
        # Whoever completes must be allowed to WRITE the assessment: the
        # `sudo()` below let a user with read access only complete it.
        self.check_access("write")
        # As the system: the completion writes facts the guard freezes right after.
        self.sudo().write({
            "state": "done",
            "completed_on": fields.Date.context_today(self),
            "completed_by": self.env.user.id,
            "was_completed": True,
        })
        return True

    def action_reopen(self):
        """Reopen a completed assessment: the privacy officer only, and it is recorded."""
        if not self.env.su and not self.env.user.has_group(
                "privacy_consent.group_privacy_officer"):
            raise UserError(self.env._(
                "Only the privacy officer can reopen a completed assessment."))
        for record in self:
            if record.state != "done":
                raise UserError(self.env._("Only a completed assessment can be reopened."))
            record._message_log(body=self.env._(
                "Assessment reopened by %(user)s. It had been completed on %(date)s.",
                user=self.env.user.display_name,
                date=fields.Date.to_string(record.completed_on) or "?"))
        self.sudo().write({"state": "draft", "completed_on": False, "completed_by": False})
        return True

    def action_supersede(self):
        """Create the assessment that replaces this one, and mark this one superseded."""
        self.ensure_one()
        if self.state != "done":
            raise UserError(self.env._("Only a completed assessment can be superseded."))
        new = self.copy({"name": self.name})
        self.sudo().write({"state": "superseded", "superseded_by_id": new.id})
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": new.id,
            "view_mode": "form",
        }

    # ------------------------------------------------------------------ guards

    def write(self, vals):
        """A completed or superseded assessment is not rewritten.

        Lifted only for the system (`env.su`), which is how the three actions above
        write; never by a context key. Judged on the keys written: the form only sends
        what changed.
        """
        if not self.env.su:
            closed = self.filtered(lambda r: r.state != "draft")
            if any(name in vals for name in self._SYSTEM_ONLY) and (
                    closed or vals.get("state", "draft") != "draft"
                    or any(vals.get(name) for name in self._SYSTEM_ONLY[1:])
                    or "was_completed" in vals):
                raise UserError(self.env._(
                    "The state of an assessment changes through its buttons only."))
            if closed:
                touched = [name for name in self._FROZEN_WHEN_DONE if name in vals]
                if touched:
                    raise UserError(self.env._(
                        "This assessment is completed: it can no longer be changed "
                        "(%(fields)s). The privacy officer can reopen it, or a new "
                        "assessment can supersede it.",
                        fields=", ".join(
                            self._fields[name]._description_string(self.env)
                            for name in touched)))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        """An assessment is born in progress: nobody creates one already completed.

        Judged on the records CREATED, not on `vals`: a default from the
        context (`default_state`) or from `ir.default` never goes through `vals`.
        """
        records = super().create(vals_list)
        if not self.env.su and records.filtered(
                lambda r: r.state != "draft" or r.completed_on or r.completed_by
                or r.was_completed or r.superseded_by_id):
            raise UserError(self.env._(
                "An assessment is created in progress, then completed with its "
                "button."))
        return records

    @api.ondelete(at_uninstall=False)
    def _unlink_only_in_progress(self):
        if self.env.su:
            return
        if self.filtered(lambda r: r.state != "draft" or r.was_completed):
            raise UserError(self.env._(
                "A completed assessment is kept, even reopened: it shows the assessment "
                "was made. Only an assessment that was never completed can be deleted."))
