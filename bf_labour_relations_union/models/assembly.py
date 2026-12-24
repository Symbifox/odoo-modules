from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class Assembly(models.Model):
    """Une assemblée, et ce qu'on y vote.

    🔴 Le droit de vote suit l'ADHÉSION, jamais la couverture. C'est le miroir
    exact de la cotisation, qui suit la couverture et jamais l'adhésion. Les
    deux états que le socle sépare servent ici à des choses opposées, et c'est
    précisément pour ça qu'ils sont deux : une personne qui cotise sans avoir
    adhéré paie et ne vote pas.

    Le quorum se mesure donc sur les MEMBRES, pas sur l'effectif de l'unité.
    Le calculer sur les couverts le rendrait systématiquement inatteignable là
    où beaucoup de gens cotisent sans adhérer.
    """

    _name = "bf.labour.assembly"
    _description = "Union meeting"
    _inherit = ["mail.thread"]
    _order = "date desc, id desc"

    name = fields.Char(string="Subject", required=True, tracking=True)
    unit_id = fields.Many2one(
        "bf.labour.unit", string="Bargaining unit", required=True,
        ondelete="cascade", index=True, tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="unit_id.company_id",
        store=True, readonly=True, index=True,
    )
    union_id = fields.Many2one(
        "bf.labour.union", string="Union", related="unit_id.union_id",
        store=True, readonly=True,
    )
    date = fields.Date(string="Date", required=True, default=fields.Date.context_today)
    kind = fields.Selection(
        [
            ("general", "General"),
            ("special", "Special"),
            ("strike", "Strike or pressure tactics vote"),
            ("ratification", "Ratification"),
        ],
        string="Type", default="general", required=True,
    )
    location = fields.Char(string="Location")
    state = fields.Selection(
        [
            ("planned", "Convened"),
            ("held", "Held"),
            ("cancelled", "Cancelled"),
        ],
        string="Status", default="planned", required=True, tracking=True,
    )
    quorum_required = fields.Integer(
        string="Required quorum",
        help="As a number of members present. Zero means no quorum is "
             "required, not that it is automatically met.",
    )
    attendee_ids = fields.Many2many(
        "bf.labour.membership", "bf_labour_assembly_attendee_rel",
        "assembly_id", "membership_id", string="Attendance",
        domain="[('unit_id', '=', unit_id)]",
    )
    vote_ids = fields.One2many("bf.labour.assembly.vote", "assembly_id", string="Votes")
    minutes = fields.Html(string="Minutes", sanitize=True)

    eligible_count = fields.Integer(
        string="Members entitled to vote", compute="_compute_counts",
    )
    attendee_count = fields.Integer(
        string="Attendance count", compute="_compute_counts",
    )
    eligible_attendee_count = fields.Integer(
        string="Attendees entitled to vote", compute="_compute_counts",
    )
    quorum_met = fields.Boolean(string="Quorum met", compute="_compute_counts")

    @api.depends("unit_id", "attendee_ids.is_member", "attendee_ids.date_end",
                 "quorum_required", "date")
    def _compute_counts(self):
        for assembly in self:
            reference = assembly.date or fields.Date.context_today(assembly)
            eligible = assembly.unit_id.membership_ids.filtered(
                lambda m: m.is_member
                and m.date_start <= reference
                and (not m.date_end or m.date_end >= reference)
            )
            assembly.eligible_count = len(eligible)
            assembly.attendee_count = len(assembly.attendee_ids)
            present_eligible = assembly.attendee_ids & eligible
            assembly.eligible_attendee_count = len(present_eligible)
            assembly.quorum_met = (
                len(present_eligible) >= assembly.quorum_required
                if assembly.quorum_required
                else True
            )

    def action_hold(self):
        self.write({"state": "held"})
        return True

    def eligible_memberships(self):
        """Les appartenances en droit de voter à la date de l'assemblée."""
        self.ensure_one()
        reference = self.date or fields.Date.context_today(self)
        return self.unit_id.membership_ids.filtered(
            lambda m: m.is_member
            and m.date_start <= reference
            and (not m.date_end or m.date_end >= reference)
        )


class AssemblyVote(models.Model):
    """Un vote tenu en assemblée.

    Les résultats se SAISISSENT : un vote syndical se tient au scrutin secret
    ou à main levée, et prétendre le dépouiller dans Odoo ferait croire à une
    traçabilité individuelle que personne ne veut. Ce qui est enregistré, ce
    sont les totaux et la question.
    """

    _name = "bf.labour.assembly.vote"
    _description = "Meeting vote"
    _order = "assembly_id, sequence, id"

    sequence = fields.Integer(string="Sequence", default=10)
    assembly_id = fields.Many2one(
        "bf.labour.assembly", string="Meeting", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="assembly_id.company_id",
        store=True, readonly=True, index=True,
    )
    question = fields.Char(string="Question", required=True)
    method = fields.Selection(
        [("secret", "Secret ballot"), ("show", "Show of hands")],
        string="Mode", default="secret", required=True,
    )
    majority_required = fields.Float(
        string="Required majority (%)", default=50.0,
        help="A ratification is often decided by a simple majority, a "
             "strike mandate by a qualified majority. The threshold comes "
             "from the agreement or the bylaws; the module does not "
             "hard-code it.",
    )
    votes_for = fields.Integer(string="For")
    votes_against = fields.Integer(string="Against")
    votes_abstain = fields.Integer(string="Abstentions")

    total_cast = fields.Integer(string="Votes cast", compute="_compute_result")
    share_for = fields.Float(string="Share in favour (%)", compute="_compute_result")
    passed = fields.Boolean(string="Adopted", compute="_compute_result")

    @api.depends("votes_for", "votes_against", "votes_abstain", "majority_required")
    def _compute_result(self):
        for vote in self:
            # ⚠️ L'abstention ne compte PAS dans l'assiette de la majorité.
            # L'y inclure ferait échouer des votes que l'assemblée a adoptés,
            # et c'est l'erreur de calcul classique sur un mandat de grève.
            cast = (vote.votes_for or 0) + (vote.votes_against or 0)
            vote.total_cast = cast
            vote.share_for = (vote.votes_for / cast * 100.0) if cast else 0.0
            vote.passed = bool(cast and vote.share_for > vote.majority_required)

    @api.constrains("votes_for", "votes_against", "votes_abstain")
    def _check_counts_against_attendance(self):
        """On ne compte pas plus de votes que de présences en droit de voter.

        C'est la garde qui attrape la saisie faite de mémoire, une semaine
        après l'assemblée.
        """
        for vote in self:
            total = (vote.votes_for or 0) + (vote.votes_against or 0) + (vote.votes_abstain or 0)
            if any(v < 0 for v in (vote.votes_for, vote.votes_against, vote.votes_abstain)):
                raise ValidationError(_("A vote count cannot be negative."))
            present = vote.assembly_id.eligible_attendee_count
            if present and total > present:
                raise ValidationError(_(
                    "%(total)s votes counted for %(present)s people "
                    "present who are entitled to vote. Correct the "
                    "attendance or the count.",
                    total=total, present=present,
                ))

    def action_record(self):
        for vote in self:
            if vote.assembly_id.state != "held":
                raise UserError(_(
                    "The meeting is not marked as held: a vote cannot be "
                    "recorded before it has taken place."
                ))
        return True
