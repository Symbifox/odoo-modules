from odoo import fields, models


class PrivacyIncidentMeasure(models.Model):
    """Une mesure prise à la suite d'un incident de confidentialité.

    Le registre exige une description des mesures prises pour diminuer les
    risques de préjudice. Un champ texte suffirait à la lettre du règlement,
    mais une ligne par mesure rend le suivi opérationnel : chaque mesure porte
    son responsable, sa date et son état, et l'ensemble se résume tout seul au
    moment de produire le registre.
    """

    _name = "privacy.incident.measure"
    _description = "Measure taken following an incident"
    _order = "incident_id, sequence, id"

    incident_id = fields.Many2one(
        comodel_name="privacy.incident",
        string="Incident",
        required=True,
        ondelete="cascade",
        index=True,
    )
    sequence = fields.Integer(default=10)
    name = fields.Char(
        string="Measure",
        required=True,
        help="What was done, in one line.",
    )
    description = fields.Text(string="Details")
    measure_type = fields.Selection(
        selection=[
            ("containment", "Containment — stop the ongoing incident"),
            ("mitigation", "Mitigation — reduce the risk of injury"),
            ("prevention", "Prevention — avoid recurrence"),
        ],
        string="Nature",
        required=True,
        default="mitigation",
        help="Containment stops the incident, mitigation protects the "
             "persons concerned, prevention targets future incidents.",
    )
    responsible_id = fields.Many2one(
        comodel_name="res.users",
        string="Responsible",
        default=lambda self: self.env.user,
    )
    date_planned = fields.Date(string="Deadline")
    date_done = fields.Date(string="Done on")
    state = fields.Selection(
        selection=[
            ("planned", "Planned"),
            ("in_progress", "In progress"),
            ("done", "Done"),
        ],
        string="Status",
        required=True,
        default="planned",
    )
    company_id = fields.Many2one(
        related="incident_id.company_id",
        store=True,
        index=True,
    )
