# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Time off on the booking pages, and the types open during it."""

from datetime import date, datetime

import pytz

from odoo import Command
from odoo.tests import TransactionCase, new_test_user, tagged

UTC = pytz.utc


def _aware(*args):
    return UTC.localize(datetime(*args))


# Monday 2026-10-26: working hours 8-17 UTC.
MONDAY = (2026, 10, 26)


@tagged("post_install", "-at_install")
class TestReservation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, tz="UTC",
                                       no_mail_to_attendees=True, skip_nc_sync=True))
        cls.lundis = cls.env["resource.calendar"].create({
            "name": "CG Lundis 8-17", "tz": "UTC",
            "attendance_ids": [Command.create({"name": "Lundi", "dayofweek": "0", "hour_from": 8,
                                               "hour_to": 17, "day_period": "morning"})]})
        cls.hote = new_test_user(cls.env, login="cg_hote", groups="base.group_user", tz="UTC")
        cls.ressource = cls.env["resource.resource"].create({
            "name": "Hôte", "resource_type": "user", "user_id": cls.hote.id,
            "calendar_id": cls.lundis.id, "tz": "UTC"})
        cls.combinaison = cls.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set(cls.ressource.ids)]})

        def type_rdv(name, **vals):
            return cls.env["resource.booking.type"].create(dict({
                "name": name, "resource_calendar_id": cls.lundis.id,
                "combination_rel_ids": [Command.create({"sequence": 1, "combination_id": cls.combinaison.id})],
            }, **vals))

        cls.ordinaire = type_rdv("CG ordinary")
        cls.vip = type_rdv("CG VIP", bf_open_during_leave=True)
        cls.plage = cls.env.ref("bf_calendar_block.block_meeting")
        cls.conge = cls.env.ref("bf_calendar_leave.event_type_leave")

    def ouverts(self, type_rdv):
        reservation = self.env["resource.booking"].new({"type_id": type_rdv.id})
        return [(d, f) for d, f, _r in reservation._get_intervals(
            _aware(*MONDAY, 0, 0), _aware(2026, 10, 27, 0, 0))]

    def evenement(self, **vals):
        vals = dict({"name": "x", "user_id": self.hote.id,
                     "partner_ids": [(6, 0, self.hote.partner_id.ids)]}, **vals)
        return self.env["calendar.event"].with_user(self.hote).create(vals)

    def poser_conge(self):
        return self.evenement(name="Congé", allday=True, start_date=date(*MONDAY), stop_date=date(*MONDAY),
                              categ_ids=[(6, 0, self.conge.ids)])

    def poser_plage(self):
        return self.evenement(start=datetime(*MONDAY, 14), stop=datetime(*MONDAY, 16),
                              bf_block_type_id=self.plage.id)

    def test_sans_conge_les_heures_sont_ouvertes(self):
        self.assertEqual(self.ouverts(self.vip), [(_aware(*MONDAY, 8), _aware(*MONDAY, 17))])

    def test_un_conge_ferme_tout_pour_un_type_ordinaire(self):
        self.poser_conge()
        self.poser_plage()
        self.assertEqual(self.ouverts(self.ordinaire), [])

    def test_un_type_vip_garde_les_plages_seulement(self):
        self.poser_conge()
        self.poser_plage()
        self.assertEqual(self.ouverts(self.vip), [(_aware(*MONDAY, 14), _aware(*MONDAY, 16))])

    def test_un_type_vip_sans_plage_reste_ferme(self):
        self.poser_conge()
        self.assertEqual(self.ouverts(self.vip), [])

    def test_une_rencontre_dans_la_plage_la_referme_encore(self):
        self.poser_conge()
        self.poser_plage()
        self.evenement(start=datetime(*MONDAY, 15), stop=datetime(*MONDAY, 15, 30), show_as="busy")
        self.assertEqual(self.ouverts(self.vip), [(_aware(*MONDAY, 14), _aware(*MONDAY, 15)),
                                                  (_aware(*MONDAY, 15, 30), _aware(*MONDAY, 16))])

    def test_un_jour_ferie_n_arrete_pas_une_plage_vip(self):
        self.env["resource.calendar.leaves"].create({
            "name": "CG férié", "calendar_id": False, "resource_id": False,
            "date_from": datetime(*MONDAY, 0), "date_to": datetime(*MONDAY, 23, 59)})
        self.poser_plage()
        self.assertEqual(self.ouverts(self.vip), [(_aware(*MONDAY, 14), _aware(*MONDAY, 16))])

    def test_jours_de_conge_montres_seulement_si_le_type_le_veut(self):
        self.evenement(name="Congé", allday=True, start_date=date(2027, 3, 8), stop_date=date(2027, 3, 10),
                       categ_ids=[(6, 0, self.conge.ids)])
        reservation = self.env["resource.booking"].new({"type_id": self.ordinaire.id})
        valeurs = {"start": _aware(2027, 3, 1, 0, 0), "now": _aware(2027, 2, 15, 0, 0)}
        self.assertEqual(reservation._bf_leave_days_shown(valeurs), [])
        self.ordinaire.bf_show_leave = True
        self.assertEqual(reservation._bf_leave_days_shown(valeurs),
                         [date(2027, 3, 8), date(2027, 3, 9), date(2027, 3, 10)])
        # From today on: the days already gone are not listed.
        valeurs["now"] = _aware(2027, 3, 9, 12, 0)
        self.assertEqual(reservation._bf_leave_days_shown(valeurs), [date(2027, 3, 9), date(2027, 3, 10)])

    def test_une_salle_n_est_jamais_en_conge(self):
        salle = self.env["resource.resource"].create({
            "name": "CG salle", "resource_type": "material", "calendar_id": self.lundis.id, "tz": "UTC"})
        autre = self.env["resource.booking.combination"].create({"resource_ids": [Command.set(salle.ids)]})
        self.ordinaire.write({"bf_show_leave": True, "combination_rel_ids": [
            Command.create({"sequence": 2, "combination_id": autre.id})]})
        self.evenement(name="Congé", allday=True, start_date=date(2027, 3, 8), stop_date=date(2027, 3, 8),
                       categ_ids=[(6, 0, self.conge.ids)])
        reservation = self.env["resource.booking"].new({"type_id": self.ordinaire.id})
        self.assertEqual(reservation._bf_leave_days_shown(
            {"start": _aware(2027, 3, 1, 0, 0), "now": _aware(2027, 2, 15, 0, 0)}), [])

    def test_un_seul_absent_sur_deux_n_est_pas_un_jour_de_conge(self):
        collegue = new_test_user(self.env, login="cg_collegue", groups="base.group_user", tz="UTC")
        ressource = self.env["resource.resource"].create({
            "name": "Collègue", "resource_type": "user", "user_id": collegue.id,
            "calendar_id": self.lundis.id, "tz": "UTC"})
        autre = self.env["resource.booking.combination"].create({"resource_ids": [Command.set(ressource.ids)]})
        self.ordinaire.write({"bf_show_leave": True, "combination_rel_ids": [
            Command.create({"sequence": 2, "combination_id": autre.id})]})
        self.evenement(name="Congé", allday=True, start_date=date(2027, 3, 8), stop_date=date(2027, 3, 8),
                       categ_ids=[(6, 0, self.conge.ids)])
        reservation = self.env["resource.booking"].new({"type_id": self.ordinaire.id})
        valeurs = {"start": _aware(2027, 3, 1, 0, 0), "now": _aware(2027, 2, 15, 0, 0)}
        self.assertEqual(reservation._bf_leave_days_shown(valeurs), [],
                         "the colleague can take the appointment that day")
        self.env["calendar.event"].with_user(collegue).create({
            "name": "Congé", "allday": True, "start_date": date(2027, 3, 8), "stop_date": date(2027, 3, 8),
            "user_id": collegue.id, "partner_ids": [(6, 0, collegue.partner_id.ids)],
            "categ_ids": [(6, 0, self.conge.ids)]})
        self.assertEqual(reservation._bf_leave_days_shown(valeurs), [date(2027, 3, 8)])

    # ---------------------------------------------------------------- edge cases

    def _a_deux(self):
        collegue = new_test_user(self.env, login="cg_collegue2", groups="base.group_user", tz="UTC")
        ressource = self.env["resource.resource"].create({
            "name": "Collègue", "resource_type": "user", "user_id": collegue.id,
            "calendar_id": self.lundis.id, "tz": "UTC"})
        duo = self.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set((self.ressource | ressource).ids)]})
        vip = self.env["resource.booking.type"].create({
            "name": "CG VIP duo", "resource_calendar_id": self.lundis.id, "bf_open_during_leave": True,
            "combination_rel_ids": [Command.create({"sequence": 1, "combination_id": duo.id})]})
        return collegue, vip

    def test_le_conge_d_un_autre_membre_ferme_la_plage_vip(self):
        """Only the owner of the meeting slot is let off; the others stay away."""
        collegue, vip = self._a_deux()
        self.poser_conge()
        self.poser_plage()
        self.assertEqual(self.ouverts(vip), [(_aware(*MONDAY, 14), _aware(*MONDAY, 16))])
        self.env["calendar.event"].with_user(collegue).create({
            "name": "Congé", "allday": True, "start_date": date(*MONDAY), "stop_date": date(*MONDAY),
            "user_id": collegue.id, "partner_ids": [(6, 0, collegue.partner_id.ids)],
            "categ_ids": [(6, 0, self.conge.ids)]})
        self.assertEqual(self.ouverts(vip), [])

    def test_un_ferie_ferme_encore_l_autre_membre(self):
        _collegue, vip = self._a_deux()
        self.env["resource.calendar.leaves"].create({
            "name": "CG férié", "calendar_id": False, "resource_id": False,
            "date_from": datetime(*MONDAY, 0), "date_to": datetime(*MONDAY, 23, 59)})
        self.poser_plage()
        self.assertEqual(self.ouverts(self.vip), [(_aware(*MONDAY, 14), _aware(*MONDAY, 16))])
        self.assertEqual(self.ouverts(vip), [])

    def test_le_rendez_vous_vip_pris_pendant_le_conge_est_accepte(self):
        """The declining of invitations never declines the slot the person opened."""
        lundi = (2027, 3, 8)
        self.evenement(name="Congé", allday=True, start_date=date(*lundi), stop_date=date(*lundi),
                       categ_ids=[(6, 0, self.conge.ids)])
        self.evenement(start=datetime(*lundi, 14), stop=datetime(*lundi, 16), bf_block_type_id=self.plage.id)
        client = self.env["res.partner"].create({"name": "CG client", "email": "cg.client@example.com"})
        Booking = self.env["resource.booking"]
        vip = Booking.create({"type_id": self.vip.id, "partner_ids": [Command.set(client.ids)],
                              "combination_auto_assign": True,
                              "start": datetime(*lundi, 14)})
        ordinaire = Booking.create({"type_id": self.ordinaire.id, "partner_ids": [Command.set(client.ids)],
                                    "combination_auto_assign": True,
                                    "start": datetime(2027, 3, 15, 14)})

        def etat(booking):
            return booking.meeting_id.attendee_ids.filtered(
                lambda a: a.partner_id == self.hote.partner_id).state

        self.assertEqual(etat(vip), "accepted")
        self.assertEqual(etat(ordinaire), "needsAction", "outside time off, nothing is answered for them")
