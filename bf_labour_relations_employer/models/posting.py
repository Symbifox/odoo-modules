from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

# Trois portes vers le même poste, et elles n'obéissent pas aux mêmes règles.
# Les distinguer évite le raccourci « le plus ancien gagne » qui est faux pour
# un rappel comme pour une supplantation.
POSTING_KINDS = [
    ("posting", "Job posting"),
    ("bump", "Bumping"),
    ("recall", "Recall"),
]


class Posting(models.Model):
    """Un affichage de poste, ou un mouvement de main d'oeuvre.

    🔴 L'ancienneté qui décide est celle du jour de l'affichage, pas celle
    d'aujourd'hui. Chaque mise en candidature porte donc son rang RECOPIÉ,
    de la même façon que la liste affichée. Une candidature de mars se juge
    avec les rangs de mars.

    Sans unité, l'affichage est interne à la société : aucune convention ne
    classe les candidatures, aucune liste affichée ne fait foi. Le rang et la
    date se saisissent alors à la main, s'il y en a un (voir
    `_most_senior_bid`).
    """

    _name = "bf.labour.posting"
    _description = "Job posting"
    _inherit = ["bf.labour.employer.scope", "mail.thread"]
    _order = "date_posted desc, id desc"

    name = fields.Char(string="Job position", required=True, tracking=True)
    unit_id = fields.Many2one(
        tracking=True,
        help="If left empty, the posting is internal to the company: no "
             "seniority list applies, and the rank of the bids is entered "
             "by hand, if there is one.",
    )
    company_id = fields.Many2one(tracking=True)
    job_id = fields.Many2one("hr.job", string="Odoo job position", ondelete="set null")
    kind = fields.Selection(
        POSTING_KINDS, string="Type", required=True, default="posting",
        tracking=True,
    )
    seniority_list_id = fields.Many2one(
        "bf.labour.seniority.list", string="Reference seniority list",
        domain="[('unit_id', '=', unit_id), ('state', '=', 'posted')]",
        ondelete="set null",
        help="The posted list that is authoritative for ranking the bids.",
    )
    date_posted = fields.Date(
        string="Date posted", required=True, default=fields.Date.context_today,
        tracking=True,
    )
    date_close = fields.Date(string="Bid closing date", tracking=True)
    description = fields.Text(string="Description")
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("open", "Open"),
            ("awarded", "Awarded"),
            ("cancelled", "Cancelled"),
        ],
        string="Status", default="draft", required=True, tracking=True,
    )
    bid_ids = fields.One2many("bf.labour.posting.bid", "posting_id", string="Bids")
    bid_count = fields.Integer(
        string="Number of bids", compute="_compute_bid_count",
    )
    awarded_bid_id = fields.Many2one(
        "bf.labour.posting.bid", string="Selected bid", readonly=True, copy=False,
    )
    award_reason = fields.Text(
        string="Reason for the award",
        help="Required when the position is not awarded to the most "
             "senior bid. This is the text that is reread in a grievance.",
    )

    # ⚠️ NON stocké : contre aujourd'hui.
    is_closed = fields.Boolean(string="Closed", compute="_compute_is_closed")

    @api.depends("bid_ids")
    def _compute_bid_count(self):
        for posting in self:
            posting.bid_count = len(posting.bid_ids)

    @api.depends("date_close")
    def _compute_is_closed(self):
        today = fields.Date.context_today(self)
        for posting in self:
            posting.is_closed = bool(posting.date_close and posting.date_close < today)

    @api.constrains("seniority_list_id", "unit_id")
    def _check_seniority_list_unit(self):
        # La liste de référence est celle de l'unité de l'affichage. Sans
        # unité, il n'y en a pas : une liste d'ancienneté appartient toujours
        # à une unité, et classer un affichage interne avec elle mêlerait une
        # ancienneté conventionnelle à des gens qu'elle ne couvre pas.
        for posting in self:
            if posting.seniority_list_id and posting.seniority_list_id.unit_id != posting.unit_id:
                raise ValidationError(_(
                    "The reference seniority list is not the one of this "
                    "posting's unit."
                ))

    @api.onchange("unit_id")
    def _onchange_unit_id(self):
        if self.seniority_list_id and self.seniority_list_id.unit_id != self.unit_id:
            self.seniority_list_id = False

    @api.constrains("date_posted", "date_close")
    def _check_dates(self):
        for posting in self:
            if posting.date_close and posting.date_close < posting.date_posted:
                raise ValidationError(_(
                    "The bid closing date precedes the posting."
                ))

    def action_open(self):
        self.write({"state": "open"})
        return True

    def action_award(self):
        """Octroyer à la candidature retenue, avec motif si on saute un rang.

        🔴 La garde ne bloque pas l'octroi hors rang : elle exige qu'il soit
        écrit. Un employeur a le droit d'écarter la personne la plus ancienne,
        il n'a pas le droit de le faire sans raison, et c'est cette raison
        qu'on relira.
        """
        for posting in self:
            if not posting.awarded_bid_id:
                raise UserError(_(
                    "Choose the selected bid before awarding."
                ))
            if posting.awarded_bid_id.posting_id != posting:
                raise UserError(_(
                    "The selected bid does not belong to this posting."
                ))
            senior = posting._most_senior_bid()
            skipped = senior and posting.awarded_bid_id != senior
            if skipped and not (posting.award_reason or "").strip():
                if posting.unit_id:
                    raise UserError(_(
                        "The position is awarded to %(retenue)s although "
                        "%(plus_ancienne)s has more seniority. Write the "
                        "reason: this is the text that is reread in a "
                        "grievance.",
                        retenue=posting.awarded_bid_id.employee_id.display_name,
                        plus_ancienne=senior.employee_id.display_name,
                    ))
                raise UserError(_(
                    "The position is awarded to %(retenue)s although "
                    "%(devant)s is ranked ahead according to the rank or "
                    "date entered. Write the reason: this is the text "
                    "that will be reread if the decision is challenged.",
                    retenue=posting.awarded_bid_id.employee_id.display_name,
                    devant=senior.employee_id.display_name,
                ))
            posting.state = "awarded"
        return True

    def action_cancel(self):
        self.write({"state": "cancelled"})
        return True

    def _most_senior_bid(self):
        """La candidature classée en tête, selon les rangs RECOPIÉS.

        Le rang d'abord, la date d'ancienneté ensuite. Les candidatures
        retirées ou jugées non admissibles ne comptent pas : une personne qui
        s'est retirée n'a pas été sautée.

        Sans unité, rien n'est proposé : ni liste affichée, ni appartenance,
        et l'ancienneté du contrat n'est pas celle d'une convention (le module
        ne dépend pas de `hr_contract`, exprès). Le classement est alors celui
        que l'employeur SAISIT, rang ou date. S'il en saisit un, la même garde
        s'applique (écarter la tête de liste s'écrit) ; s'il n'en saisit
        aucun, il n'y a pas de tête de liste, et l'octroi ne demande que la
        candidature retenue.

        ⚠️ Une candidature sans date ne se compare pas aux autres par date :
        elle ne peut ni passer devant, ni faire tomber le tri.
        """
        self.ensure_one()
        eligible = self.bid_ids.filtered(lambda b: b.state == "submitted")
        with_rank = eligible.filtered("seniority_rank")
        if with_rank:
            return with_rank.sorted(lambda b: (b.seniority_rank, b.id))[:1]
        with_date = eligible.filtered("seniority_date")
        if with_date:
            return with_date.sorted(lambda b: (b.seniority_date, b.id))[:1]
        return self.env["bf.labour.posting.bid"]


class PostingBid(models.Model):
    """Une mise en candidature, avec son rang au moment de l'affichage."""

    _name = "bf.labour.posting.bid"
    _description = "Job bid"
    _order = "posting_id, seniority_rank, seniority_date, id"

    posting_id = fields.Many2one(
        "bf.labour.posting", string="Posting", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="posting_id.company_id",
        store=True, readonly=True, index=True,
    )
    employee_id = fields.Many2one(
        "hr.employee", string="Person", required=True, ondelete="restrict",
    )
    date_bid = fields.Date(
        string="Submitted on", required=True, default=fields.Date.context_today,
    )
    # 🔴 Recopiés à la création, jamais relus. Une candidature de mars se juge
    # avec les rangs de mars.
    seniority_rank = fields.Integer(
        string="Rank at time of posting",
        help="Taken from the reference posted list when the posting "
             "concerns a unit. Zero if the person was not on it. Without "
             "a unit, it is entered by hand, or stays at zero.",
    )
    seniority_date = fields.Date(
        string="Seniority date used",
        help="Taken from the list or the unit membership when the posting "
             "concerns a unit. Without a unit, the one the employer uses, "
             "entered by hand.",
    )
    state = fields.Selection(
        [
            ("submitted", "Submitted"),
            ("withdrawn", "Withdrawn"),
            ("ineligible", "Not eligible"),
        ],
        string="Status", default="submitted", required=True,
    )
    ineligibility_reason = fields.Text(string="Reason for ineligibility")

    _sql_constraints = [
        (
            "one_bid_per_person",
            "unique(posting_id, employee_id)",
            "This person has already submitted a bid on this posting.",
        ),
    ]

    @api.onchange("employee_id", "posting_id")
    def _onchange_employee_id(self):
        """Proposer le rang depuis la liste de référence.

        Proposé, pas imposé : une personne peut avoir un rang que la liste
        affichée ne reflète pas encore, et c'est justement le genre de cas qui
        finit en grief.
        """
        posting = self.posting_id
        if not (posting and self.employee_id):
            return
        if not posting.unit_id:
            # Rien à proposer : sans unité, le classement se saisit.
            return
        line = posting.seniority_list_id.line_ids.filtered(
            lambda l: l.employee_id == self.employee_id
        )[:1]
        if line:
            self.seniority_rank = line.rank
            self.seniority_date = line.seniority_date
            return
        membership = posting.unit_id.membership_ids.filtered(
            lambda m: m.employee_id == self.employee_id and m.covered
        )[:1]
        self.seniority_date = membership.seniority_date or False

    @api.constrains("state", "ineligibility_reason")
    def _check_ineligibility_reason(self):
        for bid in self:
            if bid.state == "ineligible" and not (bid.ineligibility_reason or "").strip():
                raise ValidationError(_(
                    "Setting aside a bid requires a written reason."
                ))
