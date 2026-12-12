from collections import defaultdict

import pytz

from odoo import _, api, models


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    def _bf_day_for_user(self, user):
        """Jour où l'événement commence, dans le fuseau de ``user``.

        Sans fuseau sur la fiche de ``user``, ou pour une journée entière, on
        garde la règle d'Odoo : le fuseau du contexte, sinon UTC.
        """
        self.ensure_one()
        if not self.start:
            return False
        if self.allday or not user.tz:
            return self._get_activity_deadline_from_start(self.start, self.allday)
        start = pytz.utc.localize(self.start)
        return start.astimezone(pytz.timezone(user.tz)).date()

    def _bf_derived_activities(self):
        """Activités dont l'échéance vaut le jour de l'événement chez leur
        assigné : celles qui suivent l'événement, par opposition à une
        échéance posée exprès. Le jour de la personne qui écrit n'entre pas
        en compte : c'est celui de qui écrit MAINTENANT, et il désignerait à
        tort une date posée à la main par quelqu'un d'un autre fuseau."""
        derived = self.env["mail.activity"]
        for event in self.sudo():
            if not event.start or event.allday:
                continue
            for activity in event.activity_ids:
                if activity.user_id.tz and activity.date_deadline == (
                    event._bf_day_for_user(activity.user_id)
                ):
                    derived |= activity
        return derived.sudo(False)

    def _bf_align_activity_deadlines(self, activities=None):
        """Échéance des activités liées = jour de l'événement chez leur assigné.

        Odoo date ces activités dans le fuseau de la personne qui ÉCRIT
        (``_get_activity_deadline_from_start`` lit ``context['tz']``) : par
        l'API, celui du compte qui appelle, ce qui peut donner la veille à
        une personne assignée dont le fuseau est déjà au lendemain.

        ``activities`` : ne recaler que celles-là (par défaut, toutes celles
        des événements). Lecture et écriture se font en ``sudo`` : Odoo vient
        de contrôler l'accès sur ces mêmes activités en y écrivant
        ``date_deadline`` ou ``user_id``, et la personne assignée qui change
        entre-temps ne doit pas faire tomber l'enregistrement de l'événement
        sur une AccessError.
        """
        by_day = defaultdict(lambda: self.env["mail.activity"].sudo())
        for event in self.sudo():
            if not event.start or event.allday:
                continue
            for activity in event.activity_ids:
                if activities is not None and activity not in activities:
                    continue
                if not activity.user_id.tz:
                    continue
                day = event._bf_day_for_user(activity.user_id)
                if activity.date_deadline != day:
                    by_day[day] |= activity
        for day, todo in by_day.items():
            todo.write({"date_deadline": day})

    @api.model_create_multi
    def create(self, vals_list):
        events = super().create(vals_list)
        # Une échéance posée exprès dans un (0, 0, vals) n'est pas retouchée :
        # seules celles qu'Odoo vient de calculer chez l'écrivain le sont.
        writer = self.env["mail.activity"]
        for event in events.sudo().filtered(lambda e: e.start and not e.allday):
            day = self._get_activity_deadline_from_start(event.start, event.allday)
            writer |= event.activity_ids.filtered(lambda a, d=day: a.date_deadline == d)
        writer = writer.sudo(False)
        events._bf_align_activity_deadlines(writer)
        return events

    def write(self, vals):
        # Changer d'organisateur sans déplacer l'événement : Odoo réassigne les
        # activités sans toucher à l'échéance. On ne recale que celles qui
        # suivaient l'événement AVANT l'écriture, pour qu'une échéance posée à
        # la main (« préparer l'OdJ » le 5 pour une rencontre du 8) reste.
        follow = self.env["mail.activity"]
        if "start" not in vals and "user_id" in vals:
            follow = self._bf_derived_activities()
        result = super().write(vals)
        if follow:
            self._bf_align_activity_deadlines(follow.exists())
        return result

    def _sync_activities(self, fields):
        super()._sync_activities(fields)
        if "start" in fields:
            # Odoo vient de réécrire toutes les échéances chez l'écrivain.
            self._bf_align_activity_deadlines()

    def action_create_linked_activity(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Schedule an activity"),
            "res_model": "mail.activity",
            "views": [[False, "form"]],
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_calendar_event_id": self.id,
                "default_summary": self.name,
                "default_date_deadline": str(self._bf_day_for_user(self.env.user))
                if self.start
                else False,
            },
        }
