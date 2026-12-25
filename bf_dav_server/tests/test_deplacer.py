# Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
"""Deplacer un evenement d'agenda depuis la bulle de l'app Agenda.

Une serie est UNE ressource dans les apps d'agenda : deplacer la seule
occurrence cliquee listait la meme ressource dans deux collections. Memes
regles qu'un MOVE CalDAV : l'organisateur seul, vers un agenda vivant a lui.
"""
import datetime

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestMoveFromPopover(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True,
                                       no_mail_to_attendees=True, skip_nc_sync=True))
        groupe = [(6, 0, [cls.env.ref("base.group_user").id])]
        Users = cls.env["res.users"]
        cls.moi = Users.create({"name": "Deplacer Moi", "login": "deplacer.moi@example.com",
                                "email": "deplacer.moi@example.com", "groups_id": groupe})
        cls.autrui = Users.create({"name": "Deplacer Autrui", "login": "deplacer.autrui@example.com",
                                   "email": "deplacer.autrui@example.com", "groups_id": groupe})
        Cal = cls.env["bf.dav.calendar"]
        cls.a = Cal.create({"name": "Travail", "owner_id": cls.moi.id})
        cls.b = Cal.create({"name": "Perso", "owner_id": cls.moi.id})
        cls.c = Cal.create({"name": "Chez autrui", "owner_id": cls.autrui.id})

    def evenement(self, **vals):
        return self.env["calendar.event"].with_user(self.moi).create(dict({
            "name": "Deplacer", "start": datetime.datetime(2027, 3, 1, 14),
            "stop": datetime.datetime(2027, 3, 1, 15), "user_id": self.moi.id,
            "partner_ids": [(6, 0, self.moi.partner_id.ids)], "bf_dav_calendar_id": self.a.id,
        }, **vals))

    def test_une_occurrence_deplace_toute_la_serie(self):
        premier = self.evenement(recurrency=True, rrule_type="weekly", interval=1, count=4, mon=True)
        serie = premier.recurrence_id.calendar_event_ids
        self.assertEqual(len(serie), 4)
        serie[2].with_user(self.moi).bf_dav_move_to(self.b.id)
        self.assertEqual(set(serie.mapped("bf_dav_calendar_id").ids), {self.b.id})

    def test_un_evenement_seul(self):
        ev = self.evenement()
        ev.with_user(self.moi).bf_dav_move_to(self.b.id)
        self.assertEqual(ev.bf_dav_calendar_id, self.b)

    def test_jamais_vers_l_agenda_d_un_autre(self):
        ev = self.evenement()
        with self.assertRaises(UserError):
            ev.with_user(self.moi).bf_dav_move_to(self.c.id)
        self.assertEqual(ev.bf_dav_calendar_id, self.a)

    def test_jamais_vers_un_agenda_archive(self):
        ev = self.evenement()
        self.b.active = False
        with self.assertRaises(UserError):
            ev.with_user(self.moi).bf_dav_move_to(self.b.id)

    def test_l_organisateur_seul(self):
        ev = self.evenement(user_id=self.autrui.id,
                            partner_ids=[(6, 0, (self.moi.partner_id | self.autrui.partner_id).ids)])
        with self.assertRaises(UserError):
            ev.with_user(self.moi).bf_dav_move_to(self.b.id)
