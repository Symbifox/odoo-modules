"""L'OdJ et le compte rendu suivent la rencontre quand sa série change.

« Modifier tous les événements » et « cet événement et les suivants » : le cœur
archive les occurrences de la série et en crée de nouvelles (un nouveau jour
de semaine rebâtit même la série sur un nouvel événement de base, et supprime
l'ancienne récurrence). L'OdJ et le compte rendu restaient attachés à
l'occurrence archivée : le tableau ne les voyait plus, la nouvelle occurrence
réclamait un OdJ qui existait déjà. (Le drapeau « série masquée » du tableau,
lui, survit : `copy=True`, le cœur le recopie en recréant la série ; l'essai
`test_un_autre_jour_de_semaine` le garde.)

Appariement : le même que celui de la page de rencontre (bf_meeting_landing,
`_bf_landing_carry_tokens`), pour que l'OdJ et le lien de la page aboutissent
à la même occurrence. Départ le plus proche, dans la moitié du plus petit
écart entre deux nouvelles occurrences (3,5 jours au plus), chacune servie
une fois. Une occurrence que la modification retire ne trouve personne : son
OdJ et son compte rendu restent où ils sont.

Une occurrence qui a déjà son propre OdJ (ou compte rendu) n'en reçoit pas un
second.
"""

import logging
from datetime import timedelta
from itertools import pairwise

import pytz
from markupsafe import Markup, escape

from odoo import models

_logger = logging.getLogger(__name__)

FENETRE_MAX = timedelta(days=3, hours=12)


def apparier(anciennes, nouvelles):
    """[(ancienne, nouvelle)] par départ le plus proche, chaque nouvelle une fois."""
    if not anciennes or not nouvelles:
        return []
    departs = nouvelles.mapped("start")
    ecarts = [b - a for a, b in pairwise(departs) if b > a]
    fenetre = min([e / 2 for e in ecarts] + [FENETRE_MAX])
    libres = list(nouvelles)
    paires = []
    for ancienne in anciennes.sorted("start"):
        meilleure = min(libres, key=lambda e: abs(e.start - ancienne.start), default=None)
        if meilleure is None or abs(meilleure.start - ancienne.start) > fenetre:
            continue
        libres.remove(meilleure)
        paires.append((ancienne, meilleure))
    return paires


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    def _rewrite_recurrence(self, values, time_values, recurrence_values):
        etat = self._bf_series_before_edit()
        result = super()._rewrite_recurrence(values, time_values, recurrence_values)
        self._bf_series_after_edit(etat)
        return result

    def _update_future_events(self, values, time_values, recurrence_values):
        etat = self._bf_series_before_edit()
        result = super()._update_future_events(values, time_values, recurrence_values)
        self._bf_series_after_edit(etat)
        return result

    def _bf_series_before_edit(self):
        """La série telle qu'elle est, et le plus haut id d'événement."""
        self.env.cr.execute("SELECT max(id) FROM calendar_event")
        dernier = self.env.cr.fetchone()[0] or 0
        serie = (self.recurrence_id.calendar_event_ids | self).sudo()
        return serie, dernier

    def _bf_series_after_edit(self, etat):
        serie, dernier = etat
        try:
            with self.env.cr.savepoint():
                self._bf_series_follow(serie, dernier)
        except Exception:  # noqa: BLE001 - la modification de la série passe d'abord
            _logger.exception(
                "Rencontres : OdJ et CR non déplacés après la modification de la "
                "série %s", serie.ids)

    def _bf_series_follow(self, serie, dernier):
        Event = self.env["calendar.event"].sudo().with_context(active_test=False)
        nouvelles = Event.search([
            ("id", ">", dernier),
            ("active", "=", True),
            ("recurrence_id", "!=", False),
        ], order="start")
        if not nouvelles:
            return
        avant = serie.with_context(active_test=False).exists()
        avant.invalidate_recordset(["active"])
        archivees = avant.filtered(lambda e: not e.active)
        if not archivees:
            return
        Agenda = self.env["meeting.agenda"].sudo().with_context(active_test=False)
        Record = self.env["meeting.record"].sudo().with_context(active_test=False)
        odj = Agenda.search([("calendar_event_id", "in", archivees.ids)])
        crs = Record.search([("calendar_event_id", "in", archivees.ids)])
        if not odj and not crs:
            return
        for ancienne, nouvelle in apparier(archivees, nouvelles):
            a_deplacer_odj = odj.filtered(lambda a, e=ancienne: a.calendar_event_id == e)
            a_deplacer_cr = crs.filtered(lambda r, e=ancienne: r.calendar_event_id == e)
            if a_deplacer_odj and not Agenda.search_count(
                    [("calendar_event_id", "=", nouvelle.id)]):
                a_deplacer_odj.write({"calendar_event_id": nouvelle.id})
                for agenda in a_deplacer_odj:
                    _note_deplacement(agenda, ancienne, nouvelle)
            if a_deplacer_cr and not Record.search_count(
                    [("calendar_event_id", "=", nouvelle.id)]):
                a_deplacer_cr.write({"calendar_event_id": nouvelle.id})
                for record in a_deplacer_cr:
                    _note_deplacement(record, ancienne, nouvelle)


def _note_deplacement(rec, ancienne, nouvelle):
    """Note interne au fil de l'OdJ ou du compte rendu, à l'heure de la société."""
    societe = rec.company_id or rec.env.company
    tz_name = societe.partner_id.tz or rec.env.user.tz or "UTC"
    try:
        tz = pytz.timezone(tz_name)
    except pytz.UnknownTimeZoneError:
        tz = pytz.UTC

    def stamp(value):
        return pytz.UTC.localize(value).astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")

    rec.message_post(
        body=Markup("<p>%s</p>") % escape(
            "La série de la rencontre a été modifiée : rattaché à l'occurrence "
            "du %s (auparavant celle du %s)." % (
                stamp(nouvelle.start), stamp(ancienne.start))),
        message_type="comment",
        subtype_xmlid="mail.mt_note",
    )
