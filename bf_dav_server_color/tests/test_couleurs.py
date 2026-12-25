# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
from datetime import datetime

from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_dav_server_color.hooks import post_init_hook


@tagged("post_install", "-at_install")
class TestCouleurs(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, "dc_alice", groups="base.group_user")
        cls.Cal = cls.env["bf.dav.calendar"].with_user(cls.alice)

    def calendar(self, **vals):
        vals.setdefault("name", "DC calendar")
        return self.Cal.create(vals)

    def event(self, cal, **vals):
        vals.setdefault("name", "DC event")
        return self.env["calendar.event"].with_user(self.alice).create(dict(
            vals, start=datetime(2026, 12, 28, 15), stop=datetime(2026, 12, 28, 16),
            bf_dav_calendar_id=cal.id))

    def test_le_hex_donne_l_index(self):
        cal = self.calendar(color="#2E7D32")  # green
        self.assertEqual(cal.odoo_color, 10)
        cal.color = "#AD1457"  # deep pink, nearest: red
        self.assertEqual(cal.odoo_color, 1)

    def test_le_hex_par_defaut_donne_un_index(self):
        cal = self.calendar()
        self.assertEqual(cal.color, "#29ABE2")
        self.assertTrue(cal.odoo_color, "the default hex left the index at 0: no color in Odoo")

    def test_un_index_seul_deplace_le_hex(self):
        cal = self.calendar(color="#2E7D32")
        cal.odoo_color = 1
        self.assertEqual(cal.color, "#EE2D2D")

    def test_hex_rgba_des_applications(self):
        cal = self.calendar(color="#2E7D32FF")
        self.assertEqual(cal.odoo_color, 10)
        self.assertEqual(cal.color, "#2E7D32FF", "the value the app sent is kept")

    def test_l_evenement_prend_le_hex_de_son_calendrier(self):
        vert = self.calendar(color="#2E7D32", name="DC green")
        rose = self.calendar(color="#AD1457", name="DC pink")
        event = self.event(vert)
        self.assertEqual(event.with_user(self.alice).color_resolved, "#2E7D32")
        self.assertEqual(event.color, 10)
        event.with_user(self.alice).bf_dav_calendar_id = rose
        event.invalidate_recordset()
        self.assertEqual(event.with_user(self.alice).color_resolved, "#AD1457")
        self.assertEqual(event.color, 1)

    def test_changer_la_couleur_repeint_les_evenements(self):
        cal = self.calendar(color="#2E7D32")
        event = self.event(cal)
        cal.color = "#AD1457"
        event.invalidate_recordset()
        self.assertEqual(event.color, 1)
        self.assertEqual(event.with_user(self.alice).color_resolved, "#AD1457")

    def test_la_regle_passe_avant_celle_du_calendrier_quitte(self):
        """A rule placed after (100) on another criterion does not win any more."""
        Rule = self.env["bf.color.rule"].sudo()
        vieille = Rule.create({
            "name": "DC old calendar", "sequence": 100,
            "model_id": self.env.ref("calendar.model_calendar_event").id,
            "field_id": self.env.ref("calendar.field_calendar_event__privacy").id,
            "only_listed": True,
            "line_ids": [(0, 0, {"value_char": "public", "color_hex": "#B68BA4"})],
        })
        self.assertTrue(vieille)
        cal = self.calendar(color="#2E7D32")
        event = self.event(cal, privacy="public")
        self.assertEqual(event.with_user(self.alice).color_resolved, "#2E7D32")

    def test_le_crochet_aligne_l_index_sans_toucher_au_hex(self):
        cal = self.calendar(color="#2E7D32")
        event = self.event(cal)
        # As left by bf_dav_server alone: a hex chosen, the index at 0.
        self.env.cr.execute("UPDATE bf_dav_calendar SET odoo_color = 0 WHERE id = %s", [cal.id])
        self.env.cr.execute("UPDATE calendar_event SET color = 4 WHERE id = %s", [event.id])
        self.env.invalidate_all()
        post_init_hook(self.env)
        self.env.invalidate_all()
        self.assertEqual((cal.color, cal.odoo_color), ("#2E7D32", 10))
        self.assertEqual(event.color, 10)

    def test_le_panneau_recoit_le_hex(self):
        cal = self.calendar(color="#2E7D32FF")
        panel = self.env["bf.dav.calendar"].with_user(self.alice).bf_panel_calendars([])
        entry = next(e for e in panel["mine"] if e["id"] == cal.id)
        self.assertEqual((entry["color_hex"], entry["odoo_color"]), ("#2E7D32", 10))
