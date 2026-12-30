# -*- coding: utf-8 -*-
"""Les agendas abonnés comme cases d'un lien de partage.

Le cas type : un consultant actif chez plusieurs organisations, il s'abonne à
l'agenda de chacune et envoie UN lien de disponibilités qui les rassemble.
"""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_calendar_share_subscribe.hooks import post_init_hook


@tagged("post_install", "-at_install", "bf_calendar_share_subscribe")
class TestPorteeAbonnements(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True,
                                       no_mail_to_attendees=True, skip_nc_sync=True,
                                       bf_subscription_sync=True))
        cls.consultant = new_test_user(cls.env, login="consultant_rassemble", groups="base.group_user")
        cls.collegue = new_test_user(cls.env, login="collegue_rassemble_abo", groups="base.group_user")
        Sub = cls.env["bf.calendar.subscription"].with_user(cls.consultant)
        cls.org_a = Sub.create({"name": "Org A (Google)", "url": "https://calendar.example.com/a.ics"})
        cls.org_b = Sub.create({"name": "Org B (Outlook)", "url": "https://outlook.example.com/b.ics"})
        cls.t0 = (fields.Datetime.now() + timedelta(days=1)).replace(hour=14, minute=0, second=0,
                                                                     microsecond=0)
        h = timedelta(hours=1)
        E = cls.env["calendar.event"].sudo()
        cls.ev_a = E.create({"name": "Réunion Org A", "user_id": cls.consultant.id, "privacy": "private",
                             "start": cls.t0, "stop": cls.t0 + h, "bf_subscription_id": cls.org_a.id,
                             "bf_subscription_key": "a1"})
        cls.ev_b = E.create({"name": "Réunion Org B", "user_id": cls.consultant.id, "privacy": "private",
                             "start": cls.t0 + h / 2, "stop": cls.t0 + 2 * h,
                             "bf_subscription_id": cls.org_b.id, "bf_subscription_key": "b1"})
        cls.ev_propre = cls.env["calendar.event"].with_user(cls.consultant).create({
            "name": "Travail maison", "start": cls.t0, "stop": cls.t0 + h})
        cls.Link = cls.env["bf.calendar.share.link"].with_user(cls.consultant)

    def _lien(self, **vals):
        return self.Link.create(dict({"name": "Prospect", "level": "freebusy"}, **vals))

    def test_defaut_toutes_les_organisations(self):
        lien = self._lien()
        self.assertEqual(lien.subscription_ids, self.org_a | self.org_b)
        corps = lien._bf_ics()
        # Ses heures (14 h à 15 h), puis la part des deux organisations qui ne les
        # recouvre pas (15 h à 16 h), marquée importée (anti-boucle entre Symbifox).
        # Les deux blocs ne se recouvrent pas : on n'y lit aucun chevauchement.
        self.assertEqual(corps.count("BEGIN:VEVENT"), 2)
        self.assertEqual(corps.count("X-SYMBIFOX-IMPORTED:1"), 1)
        jour = self.t0.strftime("%Y%m%d")
        blocs = [b for b in corps.split("BEGIN:VEVENT")[1:]]
        importe = next(b for b in blocs if "X-SYMBIFOX-IMPORTED" in b)
        propre = next(b for b in blocs if "X-SYMBIFOX-IMPORTED" not in b)
        self.assertIn("DTSTART:%sT150000Z" % jour, importe)
        self.assertIn("DTEND:%sT160000Z" % jour, importe)
        self.assertIn("DTSTART:%sT140000Z" % jour, propre)
        self.assertIn("DTEND:%sT150000Z" % jour, propre)
        for nom in ("Org A", "Org B", "Réunion", "Travail"):
            self.assertNotIn(nom, corps)

    def test_decocher_une_organisation(self):
        lien = self._lien(level="titles")
        lien.subscription_ids = [(3, self.org_b.id)]
        corps = lien._bf_ics()
        self.assertIn("BEGIN:VEVENT", corps)
        # Org A paraît (Occupé : ses créneaux sont privés) ; Org B non.
        self.assertEqual(corps.count("X-SYMBIFOX-IMPORTED:1"), 1)
        fb = lien._bf_freebusy()
        jour = self.t0.strftime("%Y%m%d")
        self.assertIn("%sT140000Z/%sT150000Z" % (jour, jour), fb)
        lien.subscription_ids = [(5, 0, 0)]
        self.assertNotIn("X-SYMBIFOX-IMPORTED", lien._bf_ics())

    def test_abonnement_juge_avant_l_agenda_par_defaut(self):
        # Un créneau importé porte aussi l'agenda Odoo par défaut (si bf_dav_server
        # est là) : c'est l'abonnement qui décide.
        lien = self._lien(subscription_ids=[(5, 0, 0)])
        if "bf_dav_calendar_id" in self.ev_a._fields:
            self.assertTrue(self.ev_a.bf_dav_calendar_id)
        self.assertNotIn("X-SYMBIFOX-IMPORTED", lien._bf_ics())

    def test_abonnement_neuf_entre_dans_les_liens(self):
        choisit = self._lien()
        neuf = self.env["bf.calendar.subscription"].with_user(self.consultant).create(
            {"name": "Org C", "url": "https://calendar.example.com/c.ics"})
        discret = self.env["bf.calendar.subscription"].with_user(self.consultant).create(
            {"name": "Org D", "url": "https://calendar.example.com/d.ics", "bf_share_default": False})
        self.assertIn(neuf, choisit.subscription_ids)
        self.assertNotIn(discret, choisit.subscription_ids)

    def test_abonnement_d_autrui_refuse(self):
        sien = self.env["bf.calendar.subscription"].with_user(self.collegue).create(
            {"name": "Sien", "url": "https://calendar.example.com/s.ics"})
        with self.assertRaises(ValidationError):
            self._lien(subscription_ids=[(6, 0, sien.ids)])

    def test_importes_couverts_par_ses_heures_disparaissent(self):
        self.ev_propre.write({"stop": self.t0 + timedelta(hours=3)})
        corps = self._lien()._bf_ics()
        self.assertEqual(corps.count("BEGIN:VEVENT"), 1)
        self.assertNotIn("X-SYMBIFOX-IMPORTED", corps)

    def test_crochet_d_installation(self):
        self.org_b.sudo().active = False
        hors = self._lien(include_unfiled=True)
        sans_hors = self._lien(include_unfiled=False)
        eteint = self._lien(bf_scope_restricted=False)
        for lien in (hors, sans_hors, eteint):
            lien.sudo().subscription_ids = [(5, 0, 0)]
        post_init_hook(self.env)
        self.assertEqual(hors.with_context(active_test=False).subscription_ids, self.org_a | self.org_b)
        self.assertFalse(sans_hors.with_context(active_test=False).subscription_ids)
        # Choix éteint : les abonnements actifs montrés par défaut (Org B est archivé).
        self.assertEqual(eteint.with_context(active_test=False).subscription_ids, self.org_a)
