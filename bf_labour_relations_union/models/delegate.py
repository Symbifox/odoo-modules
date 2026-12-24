from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class Delegate(models.Model):
    """Un délégué syndical, et sa banque de libérations.

    La convention accorde un nombre d'heures de libération par période. Ce qui
    se conteste, ce n'est pas le principe, c'est le solde : combien il en
    restait le jour où l'employeur a refusé une libération. D'où une banque
    datée, et non un compteur qui se remet à zéro sans laisser de trace.
    """

    _name = "bf.labour.delegate"
    _description = "Union steward"
    _inherit = ["mail.thread"]
    _order = "unit_id, date_start desc, id desc"

    membership_id = fields.Many2one(
        "bf.labour.membership", string="Unit membership", required=True,
        ondelete="cascade", index=True,
    )
    employee_id = fields.Many2one(
        "hr.employee", string="Person", related="membership_id.employee_id",
        store=True, readonly=True,
    )
    unit_id = fields.Many2one(
        "bf.labour.unit", string="Unit", related="membership_id.unit_id",
        store=True, readonly=True, index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="membership_id.company_id",
        store=True, readonly=True, index=True,
    )
    role = fields.Selection(
        [
            ("delegate", "Steward"),
            ("chief_delegate", "Chief steward"),
            ("executive", "Executive"),
            ("health_safety", "Health and safety"),
        ],
        string="Role", default="delegate", required=True,
    )
    date_start = fields.Date(
        string="From", required=True, default=fields.Date.context_today,
    )
    date_end = fields.Date(string="Until")
    hours_granted = fields.Float(
        string="Hours granted",
        help="What the agreement grants for the term of office.",
    )
    release_ids = fields.One2many(
        "bf.labour.delegate.release", "delegate_id", string="Release time",
    )
    hours_taken = fields.Float(string="Hours taken", compute="_compute_hours")
    hours_left = fields.Float(string="Hours left", compute="_compute_hours")
    is_over = fields.Boolean(string="Bank exceeded", compute="_compute_hours")

    # ⚠️ NON stocké : contre aujourd'hui.
    is_current = fields.Boolean(string="In office", compute="_compute_is_current")

    @api.depends("release_ids.hours", "release_ids.state", "hours_granted")
    def _compute_hours(self):
        for delegate in self:
            taken = sum(
                delegate.release_ids.filtered(lambda r: r.state == "taken").mapped("hours")
            )
            delegate.hours_taken = taken
            delegate.hours_left = (delegate.hours_granted or 0.0) - taken
            delegate.is_over = bool(
                delegate.hours_granted and taken > delegate.hours_granted
            )

    @api.depends("date_start", "date_end")
    def _compute_is_current(self):
        today = fields.Date.context_today(self)
        for delegate in self:
            delegate.is_current = bool(
                delegate.date_start <= today
                and (not delegate.date_end or delegate.date_end >= today)
            )

    @api.constrains("date_start", "date_end")
    def _check_dates(self):
        for delegate in self:
            if delegate.date_end and delegate.date_end < delegate.date_start:
                raise ValidationError(_(
                    "A term of office cannot end before it begins."
                ))


class DelegateRelease(models.Model):
    """Une libération syndicale, demandée puis prise.

    🔴 Une libération REFUSÉE compte pour zéro heure mais reste au dossier :
    c'est elle qu'on ressort en grief, et la supprimer effacerait le refus.
    """

    _name = "bf.labour.delegate.release"
    _description = "Union release time"
    _order = "date desc, id desc"

    delegate_id = fields.Many2one(
        "bf.labour.delegate", string="Steward", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="delegate_id.company_id",
        store=True, readonly=True, index=True,
    )
    date = fields.Date(string="Date", required=True, default=fields.Date.context_today)
    hours = fields.Float(string="Hours", required=True)
    reason = fields.Char(string="Reason", required=True)
    grievance_id = fields.Many2one(
        "bf.labour.grievance", string="Related grievance", ondelete="set null",
        help="The base module's grievance, not a copy.",
    )
    state = fields.Selection(
        [
            ("requested", "Requested"),
            ("taken", "Taken"),
            ("refused", "Refused"),
        ],
        string="Status", default="requested", required=True,
    )
    refusal_reason = fields.Text(string="Refusal reason")

    @api.constrains("state", "refusal_reason")
    def _check_refusal_reason(self):
        for release in self:
            if release.state == "refused" and not (release.refusal_reason or "").strip():
                raise ValidationError(_(
                    "Refusing release time requires a written reason: "
                    "this is the text that is reread in a grievance."
                ))

    @api.constrains("hours")
    def _check_hours(self):
        for release in self:
            if release.hours <= 0:
                raise ValidationError(_("Release time is counted in "
                                        "positive hours."))
