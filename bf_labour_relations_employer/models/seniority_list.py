from odoo import _, api, fields, models
from odoo.exceptions import UserError


class SeniorityList(models.Model):
    """La liste d'ancienneté affichée, qui est une PHOTO, pas une vue.

    🔴 C'est la distinction qui fait tout le modèle. L'appartenance vit et
    change ; la liste affichée le 1er mars, elle, est celle contre laquelle les
    rangs se contestent, et elle doit rester lisible telle qu'elle était même
    après dix corrections d'ancienneté. Une liste qui se recalculerait donnerait
    raison rétroactivement à l'employeur dans chaque grief de rang.

    Une fois affichée, elle ne se récrit plus. Une erreur se corrige en
    affichant une liste corrigée, datée, qui remplace la précédente.
    """

    _name = "bf.labour.seniority.list"
    _description = "Posted seniority list"
    _inherit = ["mail.thread"]
    _order = "date_posted desc, id desc"

    name = fields.Char(
        string="Name", compute="_compute_name", store=True, readonly=False,
    )
    unit_id = fields.Many2one(
        "bf.labour.unit", string="Bargaining unit", required=True,
        ondelete="cascade", index=True, tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="unit_id.company_id",
        store=True, readonly=True, index=True,
    )
    reference_date = fields.Date(
        string="As of", required=True, default=fields.Date.context_today,
        help="The date on which seniority is fixed. It is not necessarily "
             "the day of posting.",
    )
    date_posted = fields.Date(string="Posted on", readonly=True, copy=False, tracking=True)
    date_contest_end = fields.Date(
        string="End of challenge period", tracking=True,
        help="Once this time limit has passed, the agreement usually "
             "makes the ranks final. The module does not compute it: it "
             "is written in the agreement, and it varies.",
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("posted", "Posted"),
            ("superseded", "Superseded"),
        ],
        string="Status", default="draft", required=True, tracking=True,
    )
    superseded_by_id = fields.Many2one(
        "bf.labour.seniority.list", string="Superseded by", readonly=True, copy=False,
    )
    line_ids = fields.One2many(
        "bf.labour.seniority.list.line", "list_id", string="Ranks",
    )
    headcount = fields.Integer(
        string="People", compute="_compute_headcount", store=True,
    )
    note = fields.Text(string="Note")

    @api.depends("unit_id.name", "reference_date")
    def _compute_name(self):
        for record in self:
            if record.name:
                continue
            bits = [_("Seniority list")]
            if record.unit_id:
                bits.append(record.unit_id.name)
            if record.reference_date:
                bits.append(str(record.reference_date))
            record.name = " ".join(bits)

    @api.depends("line_ids")
    def _compute_headcount(self):
        for record in self:
            record.headcount = len(record.line_ids)

    def action_build(self):
        """Composer les rangs depuis les appartenances, en brouillon seulement.

        Le classement est fait ici et RECOPIÉ dans les lignes : rang, date et
        heures. Les lignes ne pointent pas vers l'appartenance pour lire sa
        date, elles portent la leur.
        """
        for record in self:
            if record.state != "draft":
                raise UserError(_(
                    "A posted list cannot be rebuilt. Post a new, dated "
                    "one: that is what makes the correction visible."
                ))
            record.line_ids.unlink()
            memberships = record.unit_id.membership_ids.filtered(
                lambda m: m.covered
                and m.date_start <= record.reference_date
                and (not m.date_end or m.date_end >= record.reference_date)
            ).sorted(lambda m: (m.seniority_date, -m.seniority_hours, m.id))
            self.env["bf.labour.seniority.list.line"].create([
                {
                    "list_id": record.id,
                    "rank": index,
                    "employee_id": membership.employee_id.id,
                    "membership_id": membership.id,
                    "seniority_date": membership.seniority_date,
                    "seniority_hours": membership.seniority_hours,
                }
                for index, membership in enumerate(memberships, start=1)
            ])
        return True

    def action_post(self):
        """Afficher, et remplacer celle qui l'était."""
        for record in self:
            if not record.line_ids:
                raise UserError(_(
                    "An empty list cannot be posted. Build the ranks first."
                ))
            previous = self.search([
                ("unit_id", "=", record.unit_id.id),
                ("state", "=", "posted"),
                ("id", "!=", record.id),
            ])
            previous.write({
                "state": "superseded",
                "superseded_by_id": record.id,
            })
            record.write({
                "state": "posted",
                "date_posted": fields.Date.context_today(record),
            })
        return True


class SeniorityListLine(models.Model):
    """Un rang de la liste affichée. Figé dès l'affichage."""

    _name = "bf.labour.seniority.list.line"
    _description = "Seniority list rank"
    _order = "list_id, rank, id"

    list_id = fields.Many2one(
        "bf.labour.seniority.list", string="List", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="list_id.company_id",
        store=True, readonly=True, index=True,
    )
    state = fields.Selection(related="list_id.state", readonly=True)
    rank = fields.Integer(string="Rank", required=True)
    employee_id = fields.Many2one(
        "hr.employee", string="Person", required=True, ondelete="restrict",
    )
    membership_id = fields.Many2one(
        "bf.labour.membership", string="Unit membership", ondelete="set null",
        help="The original link, to trace back to the record. The date "
             "shown here is the one on the day of posting, not today's.",
    )
    # 🔴 Recopiées, pas liées. C'est tout l'intérêt de la photo.
    seniority_date = fields.Date(string="Seniority date", required=True)
    seniority_hours = fields.Float(string="Seniority hours")
    contested = fields.Boolean(
        string="Contested", help="A contested rank stays on record as is: "
                                "the challenge is settled through a "
                                "grievance.",
    )

    def write(self, vals):
        """Une ligne d'une liste affichée ne se récrit plus.

        Le drapeau de contestation, lui, reste ouvert : contester n'est pas
        récrire.
        """
        editable = {"contested"}
        if not set(vals) <= editable:
            frozen = self.filtered(lambda line: line.list_id.state != "draft")
            if frozen:
                raise UserError(_(
                    "This list is posted: its ranks can no longer be "
                    "changed. An error is corrected by posting a "
                    "corrected, dated list, which leaves a trace of the "
                    "correction."
                ))
        return super().write(vals)
