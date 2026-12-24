from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Les récurrences qu'une convention emploie réellement. Pas de moteur générique :
# une obligation qui ne rentre dans aucune de ces cases se saisit à la main, ce
# qui est honnête, alors qu'un moteur mal réglé produit des échéances fausses
# que personne ne vérifie.
RECURRENCES = [
    ("none", "One-time"),
    ("monthly", "Monthly"),
    ("quarterly", "Quarterly"),
    ("semiannual", "Semi-annual"),
    ("annual", "Annual"),
]

DELTAS = {
    "monthly": relativedelta(months=1),
    "quarterly": relativedelta(months=3),
    "semiannual": relativedelta(months=6),
    "annual": relativedelta(years=1),
}


class Obligation(models.Model):
    """Ce que la convention ou la loi impose à l'employeur, et quand.

    🔴 Une obligation dont personne n'est averti est une obligation manquée. Le
    modèle ne sert donc pas à consigner après coup : il pose une activité
    `mail.activity` un nombre de jours avant l'échéance, sur la personne
    responsable. Sans ce rappel, il ne serait qu'une liste qu'on relit le jour
    où le syndicat, ou l'inspection, la ressort.

    L'unité est facultative (voir `bf.labour.employer.scope`) : l'affichage des
    normes du travail ou la politique de harcèlement visent toute la société,
    syndiquée ou non.
    """

    _name = "bf.labour.obligation"
    _description = "Employer obligation"
    _inherit = ["bf.labour.employer.scope", "mail.thread", "mail.activity.mixin"]
    _order = "date_due, id"

    name = fields.Char(string="Obligation", required=True, tracking=True)
    unit_id = fields.Many2one(
        tracking=True,
        help="If left empty, the obligation applies to the whole company: "
             "posting of labour standards, harassment policy, pay equity.",
    )
    company_id = fields.Many2one(tracking=True)
    agreement_id = fields.Many2one(
        "bf.labour.agreement", string="Agreement",
        domain="[('unit_id', '=', unit_id)]", ondelete="set null",
    )
    article_id = fields.Many2one(
        "bf.labour.agreement.article", string="Article",
        domain="[('agreement_id', '=', agreement_id)]", ondelete="set null",
    )
    legal_basis = fields.Char(
        string="Legal basis",
        help="The act, regulation or policy that imposes it when it is "
             "not an agreement, for example “Act respecting labour "
             "standards, s. 81.19”.",
    )
    description = fields.Text(string="What must be done")
    responsible_id = fields.Many2one(
        "res.users", string="Responsible", tracking=True,
        default=lambda self: self.env.user,
        help="The person the reminder activity is assigned to.",
    )

    date_due = fields.Date(string="Deadline", required=True, tracking=True)
    recurrence = fields.Selection(
        RECURRENCES, string="Recurrence", default="none", required=True,
    )
    reminder_days = fields.Integer(
        string="Reminder (days before)", default=14,
        help="Zero means no reminder, not a reminder on the same day.",
    )
    state = fields.Selection(
        [
            ("pending", "To do"),
            ("done", "Done"),
            ("waived", "Not applicable"),
        ],
        string="Status", default="pending", required=True, tracking=True,
    )
    date_done = fields.Date(string="Done on", readonly=True, copy=False)
    note = fields.Text(string="Note")
    reminder_posted = fields.Boolean(
        string="Reminder posted", default=False, copy=False, readonly=True,
        help="Prevents the scheduled action from posting the same "
             "activity again on every run.",
    )

    # ⚠️ NON stockés : ils se jugent contre aujourd'hui.
    is_late = fields.Boolean(string="Overdue", compute="_compute_lateness")
    days_to_due = fields.Integer(
        string="Days to deadline", compute="_compute_lateness",
    )

    @api.depends("date_due", "state")
    def _compute_lateness(self):
        today = fields.Date.context_today(self)
        for obligation in self:
            if obligation.state != "pending" or not obligation.date_due:
                obligation.is_late = False
                obligation.days_to_due = 0
                continue
            delta = (obligation.date_due - today).days
            obligation.days_to_due = delta
            obligation.is_late = delta < 0

    @api.constrains("agreement_id", "unit_id")
    def _check_agreement_unit(self):
        # Sans unité, il n'y a pas de convention à citer : une convention
        # appartient toujours à une unité. Le domaine de la vue ne suffit pas,
        # retirer l'unité après coup laisserait la convention en place.
        for obligation in self:
            if obligation.agreement_id and obligation.agreement_id.unit_id != obligation.unit_id:
                raise ValidationError(_(
                    "The agreement cited is not the one of this "
                    "obligation's unit. Without a unit, cite the legal "
                    "basis instead (act, regulation, policy)."
                ))

    @api.onchange("unit_id")
    def _onchange_unit_id(self):
        if self.agreement_id and self.agreement_id.unit_id != self.unit_id:
            self.agreement_id = False
            self.article_id = False

    @api.constrains("reminder_days")
    def _check_reminder_days(self):
        for obligation in self:
            if obligation.reminder_days < 0:
                raise ValidationError(_(
                    "A reminder cannot be set after the deadline."
                ))

    def action_done(self):
        """Marquer faite, et reconduire si l'obligation revient.

        La reconduction crée le prochain enregistrement plutôt que de déplacer
        celui-ci : ce qui a été fait reste lisible avec sa date, sinon
        l'historique de conformité disparaît au premier passage.
        """
        followers = self.env["bf.labour.obligation"]
        for obligation in self:
            obligation.write({
                "state": "done",
                "date_done": fields.Date.context_today(obligation),
            })
            delta = DELTAS.get(obligation.recurrence)
            if delta:
                followers |= obligation.copy({
                    "date_due": obligation.date_due + delta,
                    "state": "pending",
                    "date_done": False,
                    "reminder_posted": False,
                })
        return followers

    def action_waive(self):
        self.write({"state": "waived"})
        return True

    @api.model
    def _cron_post_reminders(self):
        """Poser l'activité de rappel sur les obligations qui arrivent.

        ⚠️ Le filtre porte sur `reminder_posted`, pas sur l'existence d'une
        activité : une activité que quelqu'un a annulée à la main ne doit pas
        revenir à chaque passage du traitement.
        """
        today = fields.Date.context_today(self)
        candidates = self.search([
            ("state", "=", "pending"),
            ("reminder_posted", "=", False),
            ("reminder_days", ">", 0),
        ])
        posted = self.browse()
        for obligation in candidates:
            if not obligation.date_due:
                continue
            trigger = obligation.date_due - relativedelta(days=obligation.reminder_days)
            if trigger > today:
                continue
            obligation.activity_schedule(
                "mail.mail_activity_data_todo",
                date_deadline=obligation.date_due,
                summary=obligation.name,
                note=obligation.description or "",
                user_id=(obligation.responsible_id or self.env.user).id,
            )
            obligation.reminder_posted = True
            posted |= obligation
        return posted
