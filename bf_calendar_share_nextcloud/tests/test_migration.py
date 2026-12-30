# -*- coding: utf-8 -*-
"""Migration 18.0.1.1.0 du pont Nextcloud : chaque lien garde ce qu'il montrait."""

import importlib.util
import pathlib

from odoo.tests import TransactionCase, new_test_user, tagged

CHEMIN = pathlib.Path(__file__).parent.parent / "migrations" / "18.0.1.1.0" / "post-migrate.py"


def _migration():
    spec = importlib.util.spec_from_file_location("bf_migration_nc_essai", CHEMIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.migrate


@tagged("post_install", "-at_install", "bf_calendar_share_nextcloud")
class TestMigration(TransactionCase):

    def test_chaque_cas(self):
        self.env = self.env(context=dict(self.env.context, tracking_disable=True,
                                         no_mail_to_attendees=True, skip_nc_sync=True))
        cr = self.env.cr
        cr.execute("ALTER TABLE bf_calendar_share_link ADD COLUMN IF NOT EXISTS include_odoo_only boolean")
        proprio = new_test_user(self.env, login="proprio_migration", groups="base.group_user")
        Config = self.env["nextcloud.calendar.sync.config"]
        base = {"backend_type": "nextcloud", "nextcloud_base_url": "https://nc.example.test",
                "nextcloud_user": "o", "nextcloud_app_password": "x", "sync_direction": "both"}
        active = Config.create(dict(base, name="Active t", caldav_path="/remote.php/dav/calendars/o/a/"))
        archivee = Config.create(dict(base, name="Archivée t", caldav_path="/remote.php/dav/calendars/o/b/"))
        archivee.active = False
        Link = self.env["bf.calendar.share.link"].with_user(proprio)
        cas = {}
        for nom, configs, odoo_seul in (
                ("active_et_odoo", active, True),
                # Odoo 18 ne lit pas une config archivée dans un Many2many : l'ancien
                # pont voyait une liste VIDE, donc « tous ».
                ("archivee_seule_et_odoo", archivee, True),
                ("vide_sans_odoo", Config, False),
                ("archivee_et_null", archivee, None)):
            lien = Link.create({"name": nom, "level": "freebusy"})
            lien.flush_recordset()
            cr.execute("DELETE FROM bf_calendar_share_link_nextcloud_calendar_sync_config_rel "
                       "WHERE bf_calendar_share_link_id = %s", [lien.id])
            for c in configs:
                cr.execute("INSERT INTO bf_calendar_share_link_nextcloud_calendar_sync_config_rel "
                           "(bf_calendar_share_link_id, nextcloud_calendar_sync_config_id) VALUES (%s, %s)", [lien.id, c.id])
            # L'état laissé par la migration 1.3.0 de bf_calendar_share : choix éteint.
            cr.execute("UPDATE bf_calendar_share_link SET include_odoo_only = %s, "
                       "bf_scope_restricted = FALSE, include_unfiled = TRUE WHERE id = %s", [odoo_seul, lien.id])
            cas[nom] = lien
        # Un événement du propriétaire dans la config archivée : les liens qui
        # choisissent sont nommés au journal.
        self.env["calendar.event"].with_user(proprio).create({
            "name": "Sur config archivée", "start": "2027-01-04 14:00:00", "stop": "2027-01-04 15:00:00",
            "x_nc_calendar_id": archivee.id})
        self.env.flush_all()
        self.env.invalidate_all()
        with self.assertLogs("bf_migration_nc_essai", level="WARNING") as journal:
            _migration()(cr, "18.0.1.0.0")
        nommes = " ".join(journal.output)
        self.assertIn("Lien de partage %s " % cas["active_et_odoo"].id, nommes)
        self.assertNotIn("Lien de partage %s " % cas["archivee_seule_et_odoo"].id, nommes)
        self.env.invalidate_all()

        def etat(nom):
            l = cas[nom].sudo().with_context(active_test=False)
            return l.bf_scope_restricted, l.include_unfiled, l.nc_config_ids & (active | archivee)

        self.assertEqual(etat("active_et_odoo"), (True, True, active))
        self.assertEqual(etat("archivee_seule_et_odoo")[:2], (False, True))
        self.assertEqual(etat("vide_sans_odoo"), (True, False, active))
        # NULL se lit faux, comme l'ORM le lisait : la liste ne gardait que
        # l'archivée, donc vide, donc « toutes ses configs Nextcloud » actives.
        self.assertEqual(etat("archivee_et_null")[0:2], (True, False))
        self.assertIn(active, etat("archivee_et_null")[2])
