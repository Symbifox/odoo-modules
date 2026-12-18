import calendar
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .membership import keep_trace

MONTHS = [
    ("1", "January"), ("2", "February"), ("3", "March"), ("4", "April"),
    ("5", "May"), ("6", "June"), ("7", "July"), ("8", "August"),
    ("9", "September"), ("10", "October"), ("11", "November"), ("12", "December"),
]


class MembershipType(models.Model):
    """La catégorie d'adhésion : ce qu'on paie, pour combien de temps, et ce
    que ça donne.

    🔴 La période se décrit, elle ne se saisit pas à chaque adhésion. Une
    association qui vit sur un exercice du 1er avril au 31 mars ne veut pas
    taper « 2027-03-31 » huit cents fois ; une autre compte douze mois depuis
    l'adhésion. Les deux existent, souvent dans la même région, et le module
    `membership` d'Odoo ne connaît que des dates fixes posées sur un article,
    donc un article par année.
    """

    _name = "bf.membership.type"
    _description = "Membership category"
    _inherit = ["mail.thread"]
    _order = "sequence, name, id"

    @api.model_create_multi
    def create(self, vals_list):
        # Le droit de vote, le prix, la période d'une catégorie : jamais en silence.
        return super(MembershipType, keep_trace(self)).create(vals_list)

    def write(self, vals):
        return super(MembershipType, keep_trace(self)).write(vals)

    name = fields.Char(string="Category", required=True, translate=True, tracking=True)
    code = fields.Char(
        string="Code",
        help="Short code used in imports (“Category” column) and on the "
             "membership card.",
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, tracking=True)
    company_id = fields.Many2one(
        "res.company", string="Company", required=True, index=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(related="company_id.currency_id", readonly=True)
    description = fields.Html(string="What the category provides")

    member_kind = fields.Selection(
        [("person", "A person"),
         ("organization", "An organization"),
         ("both", "Either")],
        string="Who can join", required=True, default="person", tracking=True,
        help="A member organization (an organization in a coalition, a "
             "business in a trade association) votes through its "
             "delegates, never in its own name.",
    )
    fee = fields.Monetary(string="Fee", tracking=True)

    period_mode = fields.Selection(
        [("fixed", "Fixed fiscal year"),
         ("rolling", "Rolling, from the joining date"),
         ("lifetime", "Lifetime")],
        string="Period", required=True, default="fixed", tracking=True,
    )
    period_start_month = fields.Selection(
        MONTHS, string="Fiscal year start month", default="1",
    )
    period_start_day = fields.Integer(string="Fiscal year start day", default=1)
    duration_months = fields.Integer(string="Duration (months)", default=12)

    voting = fields.Boolean(
        string="Voting rights", default=True, tracking=True,
        help="At least one category must vote (s. 154 of the Canada "
             "Not-for-profit Corporations Act). A supporting or honorary "
             "member often does not vote.",
    )
    delegate_count = fields.Integer(
        string="Designated delegates", default=1,
        help="For a member organization: how many persons it can "
             "designate at a time to represent it. It has only one vote, "
             "carried by a single one of its delegates (s. 154(6) of the "
             "Canada Not-for-profit Corporations Act). 0: no limit.",
    )
    admission = fields.Selection(
        [("automatic", "Automatic"),
         ("decision", "By decision")],
        string="Admission", required=True, default="automatic", tracking=True,
        help="By decision: the application waits for someone to accept it "
             "(the board of directors, most often). Automatic: it is "
             "accepted as soon as it is created.",
    )
    grace_days = fields.Integer(
        string="Grace period (days)", default=30,
        help="After the due date, a member who has not renewed stays “in "
             "grace period” for this time before becoming a former member.",
    )
    renewal_days_before = fields.Integer(
        string="Prepare renewal (days before)", default=30,
    )

    membership_ids = fields.One2many("bf.membership", "type_id", string="Memberships")
    membership_count = fields.Integer(compute="_compute_membership_count")

    _sql_constraints = [
        ("code_company_uniq", "unique(code, company_id)",
         "This category code already exists in this company."),
    ]

    @api.depends("membership_ids")
    def _compute_membership_count(self):
        groups = self.env["bf.membership"]._read_group(
            [("type_id", "in", self.ids)], ["type_id"], ["__count"])
        counts = {t.id: n for t, n in groups}
        for rec in self:
            rec.membership_count = counts.get(rec.id, 0)

    @api.constrains("period_mode", "period_start_month", "period_start_day", "duration_months")
    def _check_period(self):
        for rec in self:
            if rec.period_mode == "fixed":
                if not rec.period_start_month:
                    raise ValidationError(_("A fixed fiscal year requires "
                                            "its start month."))
                last = calendar.monthrange(2000, int(rec.period_start_month))[1]  # année bissextile : le 29 février est permis
                if not 1 <= rec.period_start_day <= last:
                    raise ValidationError(_(
                        "The fiscal year start day must be between 1 and %s.", last))
            if rec.period_mode == "rolling" and rec.duration_months < 1:
                raise ValidationError(_("A rolling period lasts at least "
                                        "one month."))

    @api.constrains("delegate_count", "grace_days", "renewal_days_before")
    def _check_counts(self):
        for rec in self:
            if rec.delegate_count < 0 or rec.grace_days < 0 or rec.renewal_days_before < 0:
                raise ValidationError(_("Lead times and the number of "
                                        "delegates cannot be negative."))

    # ------------------------------------------------------------------
    # La période
    # ------------------------------------------------------------------

    def _fiscal_start(self, year):
        """Le premier jour de l'exercice qui commence pendant l'année `year`.

        Un 29 février demandé une année non bissextile retombe au 28.
        """
        self.ensure_one()
        month = int(self.period_start_month or 1)
        day = min(self.period_start_day or 1, calendar.monthrange(year, month)[1])
        return date(year, month, day)

    def _period_end(self, date_start):
        """La fin de la période d'une adhésion qui commence le `date_start`.

        * exercice fixe : la veille du début de l'exercice suivant. Une
          adhésion prise en cours d'exercice finit avec lui, sans prorata
          (le prorata, s'il existe, est une affaire de prix, pas de dates) ;
        * glissante : `duration_months` plus tard, la veille ;
        * à vie : pas de fin.
        """
        self.ensure_one()
        if not date_start:
            return False
        if self.period_mode == "lifetime":
            return False
        if self.period_mode == "rolling":
            return date_start + relativedelta(months=self.duration_months, days=-1)
        start = self._fiscal_start(date_start.year)
        if start > date_start:
            start = self._fiscal_start(date_start.year - 1)
        return self._fiscal_start(start.year + 1) - relativedelta(days=1)

    def _period_label(self, date_start, date_end):
        self.ensure_one()
        if not date_start:
            return ""
        if not date_end:
            return _("since %s", date_start.isoformat())
        if self.period_mode == "fixed":
            if date_start.year == date_end.year:
                return str(date_start.year)
            return "%s-%s" % (date_start.year, date_end.year)
        return _("from %(start)s to %(end)s", start=date_start.isoformat(), end=date_end.isoformat())

    def action_view_memberships(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("bf_membership.action_membership")
        action["domain"] = [("type_id", "=", self.id)]
        action["context"] = {"default_type_id": self.id}
        return action
