"""Consigner un refus d'enregistrement donné de vive voix."""

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.privacy_consent import CHOICE_NO_REPORT


class BfRecordingVerbalRefusal(models.TransientModel):
    _name = "bf.recording.verbal.refusal"
    _description = "Record a verbal refusal of the recording"

    event_id = fields.Many2one(
        comodel_name="calendar.event", string="Meeting", required=True,
        readonly=True, ondelete="cascade",
    )
    guest_partner_ids = fields.Many2many(
        comodel_name="res.partner", compute="_compute_guest_partner_ids",
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner", string="Guest who refuses", required=True,
        domain="[('id', 'in', guest_partner_ids)]",
    )
    choice = fields.Selection(
        selection=lambda self: self.env["privacy.consent"]._fields[
            "bf_recording_refusal_choice"]._description_selection(self.env),
        string="Choice", required=True, default=CHOICE_NO_REPORT,
    )
    note = fields.Char(
        string="Note",
        help="What was said, in a few words. Kept with the proof of the refusal.",
    )

    @api.depends("event_id")
    def _compute_guest_partner_ids(self):
        for wizard in self:
            event = wizard.event_id
            # La liste des invités ne se montre qu'à qui était à la rencontre :
            # celle d'un collègue, privée ou non, ne se lit pas par ici.
            wizard.guest_partner_ids = (
                event._bf_recording_block_guests().partner_id
                if event and event._bf_recording_heard_by() else False)

    def action_confirm(self):
        """Consigner le refus au nom de l'invité, par l'usager qui l'a entendu.

        Les droits se vérifient AVANT tout `sudo()`, et ici, pas à l'écran :
        le mode « avis » doit être allumé pour la société de la rencontre, et
        l'usager doit en être l'organisateur ou un invité interne. L'invité
        doit être un invité externe de CETTE rencontre.

        La preuve du refus nomme qui l'a entendu, et une tâche demande à la
        personne responsable de la vie privée de le confirmer : un refus de
        vive voix retire un accord exprès sur la seule parole d'un collègue.
        """
        self.ensure_one()
        event = self.event_id
        event.check_access("write")
        event._bf_recording_check_verbal()
        if self.partner_id not in event._bf_recording_block_guests().partner_id:
            raise UserError(self.env._(
                "%(name)s is not an external guest of this meeting.",
                name=self.partner_id.display_name))
        consent = event._bf_recording_register_refusal(
            self.partner_id, self.choice, request_obj=None, note=self.note or None)
        event._bf_recording_verbal_review(consent, self.partner_id.sudo(), self.choice)
        return {"type": "ir.actions.act_window_close"}
