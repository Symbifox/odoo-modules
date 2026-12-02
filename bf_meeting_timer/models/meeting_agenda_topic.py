# -*- coding: utf-8 -*-
"""Le segment vit sur le sujet, et c'est une SOMME d'intervalles.

Un sujet quitté puis repris plus tard cumule ses passages : `timer_seconds` est
un total, `timer_visits` compte les fois où on y est revenu. C'est ce qui
sépare une rencontre d'une course, où un segment est un intervalle unique.
"""

from odoo import api, fields, models


class MeetingAgendaTopic(models.Model):
    _inherit = 'meeting.agenda.topic'

    timer_seconds = fields.Integer(
        string="Actual time (seconds)",
        default=0,
        copy=False,
        help="Sum of the visits to this topic, excluding pauses.",
    )
    timer_visits = fields.Integer(
        string="Visits",
        default=0,
        copy=False,
    )
    timer_state = fields.Selection(
        [
            ('pending', "Upcoming"),
            ('current', "In progress"),
            ('done', "Done"),
            ('skipped', "Skipped"),
        ],
        string="Timer status",
        default='pending',
        required=True,
        copy=False,
    )
    timer_first_at = fields.Datetime(
        string="First visit",
        copy=False,
    )
    timer_minutes = fields.Float(
        string="Actual time (min)",
        compute='_compute_timer_minutes',
        help="Time already recorded. The open topic also carries the "
             "running slice, which only the panel shows live.",
    )
    timer_delta_minutes = fields.Float(
        string="Gap (min)",
        compute='_compute_timer_minutes',
        help="Actual time minus allotted time. Positive: the topic ran over.",
    )

    @api.depends('timer_seconds', 'duration_planned')
    def _compute_timer_minutes(self):
        for topic in self:
            topic.timer_minutes = round(topic.timer_seconds / 60.0, 2)
            topic.timer_delta_minutes = round(
                (topic.timer_seconds - (topic.duration_planned or 0) * 60) / 60.0, 2)
