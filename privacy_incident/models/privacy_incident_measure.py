from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from .privacy_incident import FROZEN_STATES, OFFICER_GROUP


class PrivacyIncidentMeasure(models.Model):
    """Une mesure prise à la suite d'un incident de confidentialité.

    Le registre exige une description des mesures prises pour diminuer les
    risques de préjudice. Un champ texte suffirait à la lettre du règlement,
    mais une ligne par mesure rend le suivi opérationnel : chaque mesure porte
    son responsable, sa date et son état, et l'ensemble se résume tout seul au
    moment de produire le registre.

    Les mesures sont l'élément 8° de l'entrée du registre (règlement, art. 7). Celles d'une
    entrée close, ou inscrite par erreur, ne se réécrivent ni ne se suppriment plus, sauf
    par la personne responsable de la protection des renseignements personnels, et le fil
    de l'entrée garde alors l'ancien contenu. Toute suppression et toute réécriture de mesure
    laisse sa trace au fil, quel que soit l'état de l'entrée : une entrée rouverte se réécrit.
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

    # ------------------------------------------------------------------
    # Les mesures d'une entrée close ou inscrite par erreur
    # Jugé sur le COMPTE qui agit (`env.user`), jamais sur le mode `sudo` ni sur une clé de
    # contexte. Les gardes sont ici, à l'ORM : les commandes imbriquées dans l'écriture de
    # l'entrée (`measure_ids`) passent par ces trois méthodes.
    # ------------------------------------------------------------------
    def _measure_summary(self):
        """Le contenu d'une mesure, en une ligne, pour la note que le fil en garde."""
        self.ensure_one()

        def label(field_name):
            return dict(self._fields[field_name]._description_selection(self.env)).get(self[field_name])

        parts = [self.name, label("measure_type"), label("state")]
        if self.responsible_id:
            parts.append(self.env._("responsible: %s", self.responsible_id.sudo().name))
        if self.date_done:
            parts.append(self.env._("done on %s", format_date(self.env, self.date_done)))
        if self.date_planned:
            parts.append(self.env._("deadline %s", format_date(self.env, self.date_planned)))
        if (self.description or "").strip():
            parts.append(self.description.strip())
        return " · ".join(part for part in parts if part)

    def _frozen_entry_refusal(self, incident):
        return UserError(self.env._(
            "%(entry)s is closed, or marked as recorded by mistake: its "
            "measures are no longer changed or deleted, except by the person "
            "in charge of the protection of personal information. Reopen the "
            "entry to work on it.", entry=incident.display_name))

    def _house(self):
        """Ce recordset dans la langue de la maison, celle des notes écrites au fil."""
        return self.with_context(
            lang=self.env["privacy.destruction.register"].sudo()._langue_du_registre())

    @api.model_create_multi
    def create(self, vals_list):
        measures = super().create(vals_list)
        # Jugé sur le résultat : l'entrée peut venir d'un défaut du contexte.
        frozen = measures.incident_id.filtered(lambda i: i.state in FROZEN_STATES)
        if frozen:
            mistaken = frozen.filtered(lambda i: i.state == "mistake")
            if mistaken and not self.env.user.has_group(OFFICER_GROUP):
                raise self._frozen_entry_refusal(mistaken[0])
            # Ajouter une mesure à une entrée close ne lui retire rien : permis, et consigné.
            house = measures._house()
            for measure in house.filtered(lambda m: m.incident_id in frozen):
                measure.incident_id._message_log(body=Markup("<p>%s</p><p>%s</p>") % (
                    house.env._("Measure added to an entry that is closed or recorded by mistake:"),
                    measure._measure_summary()))
        return measures

    def write(self, vals):
        Incident = self.env["privacy.incident"]
        target = Incident.browse(vals["incident_id"]) if vals.get("incident_id") else Incident
        frozen = (self.incident_id | target).filtered(lambda i: i.state in FROZEN_STATES)
        if frozen and not self.env.user.has_group(OFFICER_GROUP):
            raise self._frozen_entry_refusal(frozen[0])
        closed = frozen.filtered(lambda i: i.state == "closed")
        gaps_before = {incident.id: incident._register_gap_keys() for incident in closed}
        house = self._house()
        before = {measure.id: (measure.incident_id, measure._measure_summary()) for measure in house}
        res = super().write(vals)
        # Toute réécriture laisse l'ancien contenu au fil, quel que soit l'état de l'entrée :
        # une entrée rouverte se réécrit, et sa mesure ne garde rien de ce qu'elle disait.
        for measure in house:
            was_in, was = before[measure.id]
            now = measure._measure_summary()
            if was == now and was_in == measure.incident_id:
                continue  # rien de ce que le registre montre n'a changé (l'ordre des lignes)
            for incident in was_in | measure.incident_id:
                if incident in frozen:
                    heading = house.env._("Measure changed on an entry that is closed or recorded by mistake.")
                else:
                    heading = house.env._("Measure changed.")
                incident._message_log(body=Markup("<p>%s</p><p>%s %s</p><p>%s %s</p>") % (
                    heading, house.env._("Before:"), was, house.env._("After:"), now))
        closed._check_closed_entry_not_emptied(gaps_before)
        return res

    def unlink(self):
        frozen = self.incident_id.filtered(lambda i: i.state in FROZEN_STATES)
        if frozen and not self.env.user.has_group(OFFICER_GROUP):
            raise self._frozen_entry_refusal(frozen[0])
        closed = frozen.filtered(lambda i: i.state == "closed")
        gaps_before = {incident.id: incident._register_gap_keys() for incident in closed}
        # Toute suppression laisse sa trace, entrée close ou non : la mesure est un élément
        # du registre, et sa ligne ne garde rien d'elle une fois partie.
        house = self._house()
        deleted = [(measure.incident_id, measure._measure_summary()) for measure in house]
        res = super().unlink()
        for incident, summary in deleted:
            if incident.exists():
                incident._message_log(body=Markup("<p>%s</p><p>%s</p>") % (
                    house.env._("Measure deleted from the entry:"), summary))
        closed.exists()._check_closed_entry_not_emptied(gaps_before)
        return res
