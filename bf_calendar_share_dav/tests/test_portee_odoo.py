# -*- coding: utf-8 -*-
"""Les agendas d'Odoo comme cases d'un lien de partage."""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_calendar_share_dav.hooks import post_init_hook


@tagged("post_install", "-at_install", "bf_calendar_share_dav")
class TestPorteeOdoo(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True,
                                       no_mail_to_attendees=True, skip_nc_sync=True))
        cls.proprio = new_test_user(cls.env, login="proprio_rassemble", groups="base.group_user")
        cls.collegue = new_test_user(cls.env, login="collegue_rassemble_dav", groups="base.group_user")
        Cal = cls.env["bf.dav.calendar"].with_user(cls.proprio)
        cls.travail = Cal.env["bf.dav.calendar"]._bf_dav_default_for(cls.proprio)
        cls.client_a = Cal.create({"name": "Client A", "slug": "client-a"})
        cls.anniv = Cal.create({"name": "Anniversaires", "slug": "anniv", "bf_share_default": False})
        demain = fields.Datetime.now() + timedelta(days=1)
        h = timedelta(hours=1)
        E = cls.env["calendar.event"].with_user(cls.proprio)
        cls.ev_travail = E.create({"name": "Revue interne", "start": demain, "stop": demain + h})
        cls.ev_a = E.create({"name": "Atelier client A", "start": demain + 2 * h, "stop": demain + 3 * h,
                             "bf_dav_calendar_id": cls.client_a.id})
        cls.ev_anniv = E.create({"name": "Fête de Léa", "allday": True,
                                 "start": demain, "stop": demain,
                                 "bf_dav_calendar_id": cls.anniv.id})
        cls.ev_sans = E.create({"name": "Sans agenda", "start": demain + 4 * h, "stop": demain + 5 * h,
                                "bf_dav_calendar_id": False})
        cls.ev_collegue = cls.env["calendar.event"].with_user(cls.collegue).create({
            "name": "Comité public", "privacy": "public", "start": demain + 6 * h,
            "stop": demain + 7 * h,
            "partner_ids": [(6, 0, (cls.collegue.partner_id | cls.proprio.partner_id).ids)]})
        cls.Link = cls.env["bf.calendar.share.link"].with_user(cls.proprio)

    def _lien(self, **vals):
        return self.Link.create(dict({"name": "Cabinet", "level": "titles"}, **vals))

    def test_defaut_tous_sauf_les_anniversaires(self):
        lien = self._lien()
        self.assertTrue(lien.bf_scope_restricted)
        self.assertEqual(lien.dav_calendar_ids, self.travail | self.client_a)
        corps = lien._bf_ics()
        for nom in ("Revue interne", "Atelier client A", "Comité public"):
            self.assertIn(nom, corps)
        self.assertNotIn("Fête de Léa", corps)

    def test_decocher_apres_le_partage(self):
        lien = self._lien()
        adresse = lien.url_ics
        lien.dav_calendar_ids = [(3, self.client_a.id)]
        self.assertEqual(lien.url_ics, adresse)
        corps = lien._bf_ics()
        self.assertNotIn("Atelier client A", corps)
        self.assertIn("Revue interne", corps)
        # La rencontre d'un collègue suit sa confidentialité, pas le choix.
        self.assertIn("Comité public", corps)

    def test_sans_agenda_suit_l_agenda_par_defaut(self):
        self.assertIn("Sans agenda", self._lien()._bf_ics())
        corps = self._lien(dav_calendar_ids=[(6, 0, self.client_a.ids)])._bf_ics()
        self.assertNotIn("Sans agenda", corps)
        self.assertNotIn("Revue interne", corps)
        self.assertIn("Atelier client A", corps)

    def test_choix_eteint_montre_tout(self):
        corps = self._lien(bf_scope_restricted=False, dav_calendar_ids=[(5, 0, 0)])._bf_ics()
        self.assertIn("Fête de Léa", corps)
        self.assertIn("Atelier client A", corps)

    def test_agenda_neuf_entre_dans_les_liens_qui_choisissent(self):
        choisit = self._lien()
        tout = self._lien(bf_scope_restricted=False, dav_calendar_ids=[(5, 0, 0)])
        neuf = self.env["bf.dav.calendar"].with_user(self.proprio).create(
            {"name": "Client B", "slug": "client-b"})
        discret = self.env["bf.dav.calendar"].with_user(self.proprio).create(
            {"name": "Perso", "slug": "perso", "bf_share_default": False})
        self.assertIn(neuf, choisit.dav_calendar_ids)
        self.assertNotIn(discret, choisit.dav_calendar_ids)
        self.assertNotIn(neuf, tout.dav_calendar_ids)
        # Celui d'un collègue n'entre pas dans les liens du propriétaire.
        sien = self.env["bf.dav.calendar"].with_user(self.collegue).create(
            {"name": "Client B", "slug": "client-b-c"})
        self.assertNotIn(sien, choisit.dav_calendar_ids)

    def test_agenda_d_autrui_refuse(self):
        sien = self.env["bf.dav.calendar"]._bf_dav_default_for(self.collegue)
        with self.assertRaises(ValidationError):
            self._lien(dav_calendar_ids=[(6, 0, sien.ids)])

    def test_disponibilites_fusionnent_les_agendas(self):
        corps = self._lien(level="freebusy")._bf_ics()
        self.assertNotIn("Atelier", corps)
        self.assertNotIn("Revue", corps)

    def test_crochet_d_installation(self):
        archive = self.env["bf.dav.calendar"].with_user(self.proprio).create(
            {"name": "Vieux client", "slug": "vieux"})
        archive.active = False
        hors = self._lien(include_unfiled=True)
        sans_hors = self._lien(include_unfiled=False)
        eteint = self._lien(bf_scope_restricted=False)
        self.anniv.sudo().bf_share_default = False
        for lien in (hors, sans_hors, eteint):
            lien.sudo().dav_calendar_ids = [(5, 0, 0)]
        post_init_hook(self.env)
        # Tous ses agendas, archivés compris, s'il montrait les rencontres hors agenda.
        self.assertEqual(hors.with_context(active_test=False).dav_calendar_ids,
                         self.travail | self.client_a | self.anniv | archive)
        # Aucun sinon, et surtout pas les défauts (un repli élargissait le lien).
        self.assertFalse(sans_hors.with_context(active_test=False).dav_calendar_ids)
        # Choix éteint : les agendas montrés par défaut, prêts si l'usager l'allume.
        # Lu archivés compris : un agenda archivé n'est pas un défaut.
        self.assertEqual(eteint.with_context(active_test=False).dav_calendar_ids, self.travail | self.client_a)

    def test_config_archivee_ne_juge_plus(self):
        # « Revue interne » est rangé dans une config Nextcloud NON cochée sur le
        # lien, mais dans l'agenda Odoo « travail », coché. Tant que la config est
        # active, elle juge et cache ; archivée, c'est l'agenda Odoo qui décide.
        lien = self._lien(dav_calendar_ids=[(6, 0, self.travail.ids)])
        if "nc_config_ids" not in lien._fields:
            self.skipTest("pont Nextcloud absent")
        config = self.env["nextcloud.calendar.sync.config"].create({
            "backend_type": "nextcloud", "nextcloud_base_url": "https://nc.example.test",
            "nextcloud_user": "o", "nextcloud_app_password": "x", "sync_direction": "both",
            "name": "Archivée", "caldav_path": "/remote.php/dav/calendars/o/x/"})
        lien.sudo().nc_config_ids = [(5, 0, 0)]
        self.ev_travail.sudo().x_nc_calendar_id = config
        self.assertNotIn("Revue interne", lien._bf_ics())
        config.active = False
        self.assertIn("Revue interne", lien._bf_ics())

    def test_organisateur_devenu_proprietaire(self):
        # Créé par le collègue dans SON agenda, puis réassigné au propriétaire : bf_dav_server
        # ne le déplace pas ; le lien le range dans l'agenda par défaut du propriétaire.
        demain = fields.Datetime.now() + timedelta(days=2)
        ev = self.env["calendar.event"].with_user(self.collegue).create({
            "name": "Repris par le propriétaire", "privacy": "private",
            "start": demain, "stop": demain + timedelta(hours=1)})
        ev.sudo().user_id = self.proprio
        self.assertNotEqual(ev.bf_dav_calendar_id.owner_id, self.proprio)
        sans_defaut = self._lien(dav_calendar_ids=[(6, 0, self.client_a.ids)])
        self.assertNotIn(ev, sans_defaut._bf_evenements())
        self.assertIn(ev, self._lien()._bf_evenements())
        # Même dans l'agenda ARCHIVÉ d'un collègue parti.
        ev.bf_dav_calendar_id.sudo().active = False
        self.assertIn(ev, self._lien()._bf_evenements())

    def test_nextcloud_actif_juge_avant_odoo(self):
        lien = self._lien(dav_calendar_ids=[(6, 0, self.travail.ids)])
        if "nc_config_ids" not in lien._fields:
            self.skipTest("pont Nextcloud absent")
        Config = self.env["nextcloud.calendar.sync.config"]
        config = Config.create({"backend_type": "nextcloud", "nextcloud_base_url": "https://nc.example.test",
                                "nextcloud_user": "o", "nextcloud_app_password": "x",
                                "sync_direction": "both", "name": "NC vivant",
                                "caldav_path": "/remote.php/dav/calendars/o/v/"})
        # Rangé dans « Client A » côté Odoo, mais dans un Nextcloud vivant coché.
        self.ev_a.sudo().x_nc_calendar_id = config
        lien.sudo().nc_config_ids = [(6, 0, config.ids)]
        self.assertIn("Atelier client A", lien._bf_ics())
        lien.sudo().nc_config_ids = [(5, 0, 0)]
        self.assertNotIn("Atelier client A", lien._bf_ics())
