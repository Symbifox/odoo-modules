# -*- coding: utf-8 -*-
"""Une réponse : un participant, un créneau, trois valeurs possibles."""

from odoo import api, fields, models


class AppointmentPollVote(models.Model):
    _name = "appointment.poll.vote"
    _description = "Slot answer"
    _order = "slot_id, participant_id"

    participant_id = fields.Many2one(
        "appointment.poll.participant",
        string="Participant",
        required=True,
        ondelete="cascade",
        index=True,
    )
    slot_id = fields.Many2one(
        "appointment.poll.slot",
        string="Slot",
        required=True,
        ondelete="cascade",
        index=True,
    )
    poll_id = fields.Many2one(
        related="participant_id.poll_id", store=True, index=True
    )
    answer = fields.Selection(
        [
            ("yes", "Yes"),
            ("ifneedbe", "If need be"),
            ("no", "No"),
        ],
        string="Answer",
        required=True,
        default="yes",
    )

    _sql_constraints = [
        (
            "one_vote_per_slot",
            "UNIQUE(participant_id, slot_id)",
            "A participant answers only once per slot.",
        ),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        votes = super().create(vals_list)
        votes._release_refused_holds()
        votes._sync_poll_calendar_holds()
        return votes

    def write(self, vals):
        result = super().write(vals)
        self._release_refused_holds()
        if "answer" in vals or "slot_id" in vals or "participant_id" in vals:
            self._sync_poll_calendar_holds()
        return result

    def unlink(self):
        participants = self.mapped("participant_id.poll_id.participant_ids")
        result = super().unlink()
        participants.exists()._sync_calendar_holds()
        return result

    def _sync_poll_calendar_holds(self):
        """La réponse d'un participant OBLIGATOIRE change ce que les
        autres peuvent retenir (`is_viable`) ; on aligne donc tout le sondage.
        Seuls ceux qui ont cliqué sont concernés, et seul l'écart part."""
        participants = self.mapped("participant_id")
        requis = self.filtered(lambda v: v.participant_id.required)
        if requis:
            participants |= requis.mapped("poll_id.participant_ids")
        participants._sync_calendar_holds()

    def _release_refused_holds(self):
        """Un « Non » d'un participant obligatoire libère la plage tout de suite.

        C'est le comportement demandé : inutile de garder une retenue dans
        l'agenda de l'organisateur pour un créneau qui ne peut plus servir.
        """
        refused = self.filtered(
            lambda v: v.answer == "no" and v.participant_id.required
        )
        if refused:
            refused.mapped("slot_id")._release_hold()
        return True
