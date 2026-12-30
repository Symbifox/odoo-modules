# -*- coding: utf-8 -*-
"""Portée d'un lien de partage par agenda Nextcloud."""

from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install", "bf_calendar_share_nextcloud")
class TestPortee(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True,
                                       no_mail_to_attendees=True, skip_nc_sync=True))
        cls.proprio = new_test_user(cls.env, login="proprio_portee", groups="base.group_user")
        Config = cls.env["nextcloud.calendar.sync.config"]
        base = {"backend_type": "nextcloud", "nextcloud_base_url": "https://nc.example.test",
                "nextcloud_user": "o", "nextcloud_app_password": "x", "sync_direction": "both"}
        cls.travail = Config.create(dict(base, name="Travail t", caldav_path="/remote.php/dav/calendars/o/travail/",
                                    bf_share_default=True))
        cls.perso = Config.create(dict(base, name="Perso t", caldav_path="/remote.php/dav/calendars/o/perso/"))
        demain = fields.Datetime.now() + timedelta(days=1)
        E = cls.env["calendar.event"].with_user(cls.proprio)
        cls.ev_travail = E.create({"name": "Rencontre travail", "start": demain, "stop": demain + timedelta(hours=1),
                              "x_nc_calendar_id": cls.travail.id})
        cls.ev_perso = E.create({"name": "Dentiste", "start": demain, "stop": demain + timedelta(hours=1),
                                 "x_nc_calendar_id": cls.perso.id})
        cls.ev_odoo = E.create({"name": "Née dans Odoo", "start": demain, "stop": demain + timedelta(hours=1)})

    def _lien(self, **vals):
        return self.env["bf.calendar.share.link"].with_user(self.proprio).create(
            dict({"name": "Test", "level": "titles"}, **vals))

    def test_defaut_blue_fox_et_odoo(self):
        lien = self._lien()
        self.assertEqual(lien.nc_config_ids, self.travail)
        corps = lien._bf_ics()
        self.assertIn("Rencontre travail", corps)
        self.assertIn("Née dans Odoo", corps)
        self.assertNotIn("Dentiste", corps)

    def _sans_agendas_odoo(self):
        # Avec bf_calendar_share_dav, chaque rencontre a aussi un agenda Odoo, qui
        # jugerait « Née dans Odoo » : on n'en coche aucun.
        return {"dav_calendar_ids": [(5, 0, 0)]} \
            if "dav_calendar_ids" in self.env["bf.calendar.share.link"]._fields else {}

    def test_sans_hors_agenda(self):
        corps = self._lien(include_unfiled=False, **self._sans_agendas_odoo())._bf_ics()
        self.assertIn("Rencontre travail", corps)
        self.assertNotIn("Née dans Odoo", corps)
        self.assertNotIn("Dentiste", corps)

    def test_aucun_agenda_coche_rien_des_siens(self):
        # Avant la 18.0.1.1.0, une liste vide voulait dire « tous » : décocher le dernier
        # agenda montrait tout. C'est la case « seulement les agendas cochés » qui le dit.
        corps = self._lien(nc_config_ids=[(5, 0, 0)], include_unfiled=False,
                           **self._sans_agendas_odoo())._bf_ics()
        for nom in ("Rencontre travail", "Dentiste", "Née dans Odoo"):
            self.assertNotIn(nom, corps)

    def test_choix_eteint_tout(self):
        corps = self._lien(nc_config_ids=[(5, 0, 0)], bf_scope_restricted=False)._bf_ics()
        for nom in ("Rencontre travail", "Dentiste", "Née dans Odoo"):
            self.assertIn(nom, corps)

    def test_config_neuve_par_defaut_entre_dans_les_liens(self):
        lien = self._lien()
        Config = self.env["nextcloud.calendar.sync.config"]
        neuve = Config.create({
            "backend_type": "nextcloud", "nextcloud_base_url": "https://nc.example.test",
            "nextcloud_user": "o", "nextcloud_app_password": "x", "sync_direction": "both",
            "name": "Client t", "caldav_path": "/remote.php/dav/calendars/o/client/",
            "bf_share_default": True, "calendar_owner_id": self.proprio.id})
        self.assertIn(neuve, lien.nc_config_ids)

    def test_config_archivee_ne_juge_plus(self):
        lien = self._lien(include_unfiled=True)
        self.perso.active = False
        # « Dentiste » n'est plus rangé par Nextcloud : il tombe dans la famille
        # suivante (son agenda Odoo par défaut, ou « hors de tout agenda »).
        self.assertIn("Dentiste", lien._bf_ics())
