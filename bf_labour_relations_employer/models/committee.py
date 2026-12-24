from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models

CADENCES = [
    ("none", "No set frequency"),
    ("monthly", "Monthly"),
    ("quarterly", "Quarterly"),
    ("semiannual", "Semi-annual"),
]

DELTAS = {
    "monthly": relativedelta(months=1),
    "quarterly": relativedelta(months=3),
    "semiannual": relativedelta(months=6),
}


class Committee(models.Model):
    """Le comité de relations de travail, ou tout comité à cadence imposée.

    La plupart des conventions en imposent la fréquence, et c'est cette
    fréquence qui se manque. Le comité porte donc sa cadence, et la date de sa
    prochaine rencontre se DÉDUIT de la dernière tenue : une cadence sans
    dernière rencontre ne réclame rien, ce qui est le bon comportement au
    premier jour.

    Sans unité, c'est un comité de la société : le comité de santé et de
    sécurité d'une firme non syndiquée a la même mécanique, une cadence et des
    rencontres qui se tiennent ou non.
    """

    _name = "bf.labour.committee"
    _description = "Labour relations committee"
    _inherit = ["bf.labour.employer.scope", "mail.thread"]
    _order = "company_id, unit_id, name"

    name = fields.Char(
        string="Name", required=True,
        default=lambda self: _("Labour relations committee"),
    )
    unit_id = fields.Many2one(
        help="If left empty, it is a company committee, for example the "
             "health and safety committee of a non-unionized firm.",
    )
    cadence = fields.Selection(CADENCES, string="Frequency", default="quarterly", required=True)
    employer_member_ids = fields.Many2many(
        "hr.employee", "bf_labour_committee_employer_rel", "committee_id", "employee_id",
        string="Employer representatives",
    )
    union_member_ids = fields.Many2many(
        "res.partner", "bf_labour_committee_union_rel", "committee_id", "partner_id",
        string="Union representatives",
        help="Partners, not employees: an outside union adviser often "
             "sits on the committee. Without a unit, the employees' "
             "representatives, whom they choose themselves.",
    )
    meeting_ids = fields.One2many(
        "bf.labour.committee.meeting", "committee_id", string="Meetings",
    )
    active = fields.Boolean(string="Active", default=True)

    # ⚠️ NON stockés : ils se jugent contre aujourd'hui.
    last_meeting_date = fields.Date(
        string="Last meeting", compute="_compute_cadence_state",
    )
    next_expected_date = fields.Date(
        string="Next expected", compute="_compute_cadence_state",
    )
    is_overdue = fields.Boolean(string="Overdue", compute="_compute_cadence_state")

    @api.depends("meeting_ids.date", "meeting_ids.state", "cadence")
    def _compute_cadence_state(self):
        today = fields.Date.context_today(self)
        for committee in self:
            held = committee.meeting_ids.filtered(
                lambda m: m.state == "held" and m.date
            ).sorted("date", reverse=True)
            committee.last_meeting_date = held[:1].date or False
            delta = DELTAS.get(committee.cadence)
            if not delta or not committee.last_meeting_date:
                committee.next_expected_date = False
                committee.is_overdue = False
                continue
            expected = committee.last_meeting_date + delta
            committee.next_expected_date = expected
            committee.is_overdue = expected < today


class CommitteeMeeting(models.Model):
    _name = "bf.labour.committee.meeting"
    _description = "Committee meeting"
    _inherit = ["mail.thread"]
    _order = "date desc, id desc"

    name = fields.Char(
        string="Subject", compute="_compute_name", store=True, readonly=False,
    )
    committee_id = fields.Many2one(
        "bf.labour.committee", string="Committee", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="committee_id.company_id",
        store=True, readonly=True, index=True,
    )
    committee_unit_id = fields.Many2one(
        "bf.labour.unit", string="Committee unit", related="committee_id.unit_id",
    )
    date = fields.Date(string="Date", required=True, default=fields.Date.context_today)
    state = fields.Selection(
        [
            ("planned", "Planned"),
            ("held", "Held"),
            ("cancelled", "Cancelled"),
        ],
        string="Status", default="planned", required=True, tracking=True,
    )
    agenda = fields.Html(string="Agenda", sanitize=True)
    minutes = fields.Html(string="Minutes", sanitize=True)
    grievance_ids = fields.Many2many(
        "bf.labour.grievance", "bf_labour_committee_grievance_rel",
        "meeting_id", "grievance_id", string="Grievances discussed",
        help="The same grievance as in the base module, not a copy.",
    )

    @api.depends("committee_id.name", "date")
    def _compute_name(self):
        for meeting in self:
            if meeting.name:
                continue
            meeting.name = "%s %s" % (
                meeting.committee_id.name or _("Committee"), meeting.date or "",
            )

    def action_hold(self):
        self.write({"state": "held"})
        return True
