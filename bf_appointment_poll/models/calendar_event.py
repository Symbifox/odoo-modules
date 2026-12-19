# -*- coding: utf-8 -*-
"""Écarter les retenues du sondage quand on lui demande ce qui reste libre."""

from odoo import api, models
from odoo.osv import expression


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None):
        """`bf_poll_ignore_event_ids` dans le contexte retire ces
        événements de toute recherche.

        Posé SEULEMENT par `appointment.poll._unbookable_slots` et
        `appointment.poll._slot_pool`, le temps de lire la grille de
        disponibilité : en mode « bloquante », chaque plage porte un événement
        occupé de l'organisateur, et la grille déclarait alors chaque plage
        fermée par sa propre retenue (et, dans le bassin, se décalait sur la
        fin de chaque retenue). La même grille sert ensuite à la fixation, qui
        libère d'abord toutes les retenues du sondage.
        """
        ignorer = self.env.context.get("bf_poll_ignore_event_ids")
        if ignorer:
            domain = expression.AND(
                [list(domain or []), [("id", "not in", list(ignorer))]])
        return super()._search(
            domain, offset=offset, limit=limit, order=order)
