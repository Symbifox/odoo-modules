from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Les états où le dossier vit encore, donc où un délai peut être manqué.
OPEN_STATES = ("draft", "filed", "in_progress", "arbitration")


class Grievance(models.Model):
    """Le grief, au socle, et son vocabulaire reste neutre.

    Plaignant et intimé, jamais employé contre employeur : un grief patronal
    existe, et un grief syndical est déposé par l'association et non par une
    personne. Les deux greffons, employeur et syndical, ajoutent des champs et
    des vues à CET enregistrement. Il n'y a jamais deux modèles de grief, sinon
    les deux côtés cessent de parler du même dossier.

    🔴 Le coeur du modèle n'est pas le fond, c'est le calendrier. Un grief se
    perd sur un délai manqué, pas sur son mérite. Les étapes portent leur délai
    conventionnel et leur échéance calculée, et c'est ce que le module surveille.
    """

    _name = "bf.labour.grievance"
    _description = "Grievance"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_filed desc, id desc"

    name = fields.Char(
        string="Number", required=True, copy=False, readonly=True,
        default=lambda self: _("New"), index=True,
    )
    unit_id = fields.Many2one(
        "bf.labour.unit", string="Bargaining unit", required=True,
        ondelete="restrict", index=True, tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="unit_id.company_id",
        store=True, readonly=True, index=True,
    )
    union_id = fields.Many2one(
        "bf.labour.union", string="Union", related="unit_id.union_id",
        store=True, readonly=True,
    )
    agreement_id = fields.Many2one(
        "bf.labour.agreement", string="Agreement invoked",
        ondelete="restrict", tracking=True,
        help="The one in force on the date of the events, not today's.",
    )
    article_id = fields.Many2one(
        "bf.labour.agreement.article", string="Article invoked",
        ondelete="restrict", domain="[('agreement_id', '=', agreement_id)]",
    )

    kind = fields.Selection(
        [
            ("individual", "Individual"),
            ("group", "Group"),
            ("union", "Union grievance"),
            ("employer", "Employer grievance"),
        ],
        string="Type", required=True, default="individual", tracking=True,
        help="An employer grievance is filed by the employer against the "
             "union. The model provides for it because it exists.",
    )
    claimant_side = fields.Selection(
        [("union", "Union side"), ("employer", "Employer side")],
        string="Grieving party", compute="_compute_claimant_side", store=True,
    )
    employee_ids = fields.Many2many(
        "hr.employee", "bf_labour_grievance_employee_rel", "grievance_id", "employee_id",
        string="People concerned",
        help="Empty for a union or employer grievance, which concerns no "
             "one in particular.",
    )
    subject = fields.Char(string="Subject", required=True, tracking=True)
    description = fields.Html(string="Statement", sanitize=True)
    remedy_sought = fields.Text(string="Remedy sought")

    date_event = fields.Date(
        string="Date of the events", tracking=True,
        help="The date from which the filing time limit runs.",
    )
    date_filed = fields.Date(
        string="Filing date", default=fields.Date.context_today, tracking=True,
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("filed", "Filed"),
            ("in_progress", "In progress"),
            ("arbitration", "In arbitration"),
            ("settled", "Settled"),
            ("withdrawn", "Withdrawn"),
            ("rejected", "Rejected"),
        ],
        string="Status", default="draft", required=True, tracking=True,
    )
    outcome = fields.Text(string="Outcome")
    date_closed = fields.Date(string="Closing date", readonly=True, copy=False)

    step_ids = fields.One2many(
        "bf.labour.grievance.step", "grievance_id", string="Steps",
    )

    next_deadline = fields.Date(
        string="Next deadline", compute="_compute_next_deadline", store=True,
        help="The earliest deadline still open among the steps.",
    )
    # ⚠️ NON stocké : « en retard » se juge contre aujourd'hui.
    is_late = fields.Boolean(string="Overdue", compute="_compute_is_late")
    days_to_deadline = fields.Integer(
        string="Days to deadline", compute="_compute_is_late",
    )

    @api.model
    def _open_states(self):
        return OPEN_STATES

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", _("New")) == _("New"):
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "bf.labour.grievance"
                ) or _("New")
        return super().create(vals_list)

    @api.depends("kind")
    def _compute_claimant_side(self):
        for grievance in self:
            grievance.claimant_side = (
                "employer" if grievance.kind == "employer" else "union"
            )

    @api.depends("step_ids.deadline", "step_ids.date_done", "step_ids.state")
    def _compute_next_deadline(self):
        for grievance in self:
            pending = grievance.step_ids.filtered(
                lambda s: s.state == "pending" and s.deadline
            ).sorted("deadline")
            grievance.next_deadline = pending[:1].deadline or False

    @api.depends("next_deadline", "state")
    def _compute_is_late(self):
        today = fields.Date.context_today(self)
        for grievance in self:
            if not grievance.next_deadline or grievance.state not in OPEN_STATES:
                grievance.is_late = False
                grievance.days_to_deadline = 0
                continue
            delta = (grievance.next_deadline - today).days
            grievance.days_to_deadline = delta
            grievance.is_late = delta < 0

    @api.constrains("date_event", "date_filed")
    def _check_dates(self):
        for grievance in self:
            if grievance.date_event and grievance.date_filed:
                if grievance.date_filed < grievance.date_event:
                    raise ValidationError(_(
                        "A grievance cannot be filed before the events it "
                        "contests."
                    ))

    @api.constrains("agreement_id", "unit_id")
    def _check_agreement_unit(self):
        for grievance in self:
            if grievance.agreement_id and grievance.agreement_id.unit_id != grievance.unit_id:
                raise ValidationError(_(
                    "The agreement invoked belongs to another unit."
                ))

    @api.onchange("unit_id")
    def _onchange_unit_id(self):
        # La convention proposée est celle qui couvre la date des faits, pas la
        # dernière signée : un grief de l'an dernier s'apprécie contre le texte
        # de l'an dernier.
        if not self.unit_id:
            return
        reference = self.date_event or fields.Date.context_today(self)
        covering = self.unit_id.agreement_ids.filtered(
            lambda a: a.date_start and a.date_start <= reference
        ).sorted("date_start", reverse=True)
        self.agreement_id = covering[:1]

    def action_file(self):
        """Déposer le grief et ouvrir la première étape."""
        for grievance in self:
            if grievance.state != "draft":
                continue
            grievance.state = "filed"
            if not grievance.date_filed:
                grievance.date_filed = fields.Date.context_today(grievance)
        return True

    def action_close(self, state="settled"):
        for grievance in self:
            grievance.write({
                "state": state,
                "date_closed": fields.Date.context_today(grievance),
            })
            grievance.step_ids.filtered(lambda s: s.state == "pending").write({
                "state": "cancelled",
            })
        return True

    def action_settle(self):
        return self.action_close("settled")

    def action_withdraw(self):
        return self.action_close("withdrawn")

    def action_send_to_arbitration(self):
        self.write({"state": "arbitration"})
        return True


class GrievanceStep(models.Model):
    """Une étape de la procédure, et son délai.

    L'échéance est calculée et STOCKÉE : elle ne dépend que de la date de
    départ et du délai conventionnel, jamais d'aujourd'hui. C'est ce qui la
    rend cherchable, donc surveillable par un traitement planifié.
    """

    _name = "bf.labour.grievance.step"
    _description = "Grievance step"
    _order = "grievance_id, sequence, id"

    sequence = fields.Integer(string="Sequence", default=10)
    grievance_id = fields.Many2one(
        "bf.labour.grievance", string="Grievance", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", related="grievance_id.company_id",
        store=True, readonly=True, index=True,
    )
    name = fields.Char(
        string="Step", required=True,
        help="As the agreement names it, for example “First step, "
             "immediate supervisor”.",
    )
    responsible_id = fields.Many2one("res.users", string="Responsible")
    date_start = fields.Date(
        string="Start", required=True, default=fields.Date.context_today,
    )
    delay_days = fields.Integer(
        string="Time limit (days)", default=0,
        help="The time limit the agreement grants for this step. Zero "
             "means it imposes none, not that the deadline is today.",
    )
    deadline = fields.Date(
        string="Deadline", compute="_compute_deadline", store=True, readonly=False,
        help="Computed from the start date and the time limit; can be "
             "changed if the other party has granted an extension.",
    )
    date_done = fields.Date(string="Done on")
    state = fields.Selection(
        [
            ("pending", "Ongoing"),
            ("done", "Done"),
            ("cancelled", "Not applicable"),
        ],
        string="Status", default="pending", required=True,
    )
    answer = fields.Text(string="Answer received")

    # ⚠️ NON stocké : contre aujourd'hui.
    is_late = fields.Boolean(string="Overdue", compute="_compute_is_late")

    @api.depends("date_start", "delay_days")
    def _compute_deadline(self):
        for step in self:
            if step.date_start and step.delay_days:
                step.deadline = step.date_start + timedelta(days=step.delay_days)
            elif not step.deadline:
                step.deadline = False

    @api.depends("deadline", "state")
    def _compute_is_late(self):
        today = fields.Date.context_today(self)
        for step in self:
            step.is_late = bool(
                step.state == "pending" and step.deadline and step.deadline < today
            )

    def action_done(self):
        for step in self:
            step.write({
                "state": "done",
                "date_done": step.date_done or fields.Date.context_today(step),
            })
        return True
