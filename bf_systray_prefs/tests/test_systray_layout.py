"""Disposition de la barre système : ce que le serveur garde."""

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestSystrayLayout(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.usager = cls.env["res.users"].create({
            "name": "Usager barre", "login": "usager.barre.essai",
        })
        cls.autre = cls.env["res.users"].create({
            "name": "Autre barre", "login": "autre.barre.essai",
        })

    def _env(self, usager):
        return self.env["res.users"].with_user(usager)

    def test_a_new_user_gets_everything_in_the_bar_and_the_fit_on(self):
        self.assertEqual(self._env(self.usager).bf_get_systray_layout(), {
            "hidden": [], "more": [], "order": [], "auto": True,
        })

    def test_the_layout_round_trips_and_stays_with_its_owner(self):
        self._env(self.usager).bf_set_systray_layout({
            "hidden": ["BfNoteSystray"],
            "more": ["bf_metronome.Pomodoro"],
            "order": ["ClaudeChat", "mail.systray.MessagingMenu"],
            "auto": False,
        })
        self.assertEqual(self._env(self.usager).bf_get_systray_layout(), {
            "hidden": ["BfNoteSystray"],
            "more": ["bf_metronome.Pomodoro"],
            "order": ["ClaudeChat", "mail.systray.MessagingMenu"],
            "auto": False,
        })
        # Le voisin n'en reçoit rien.
        self.assertEqual(self._env(self.autre).bf_get_systray_layout()["more"], [])

    def test_the_hidden_list_stays_readable_by_the_1_1_methods(self):
        self._env(self.usager).bf_set_systray_layout({"hidden": ["ClaudeChat"]})
        self.assertEqual(self._env(self.usager).bf_get_systray_prefs(), ["ClaudeChat"])

    def test_a_malformed_or_oversized_layout_is_bounded(self):
        enorme = ["k" * 200] * 80
        self._env(self.usager).bf_set_systray_layout({
            "more": enorme, "order": "pas une liste", "auto": "oui",
        })
        layout = self._env(self.usager).bf_get_systray_layout()
        self.assertEqual(len(layout["more"]), 50)
        self.assertTrue(all(len(k) == 64 for k in layout["more"]))
        self.assertEqual(layout["order"], [])
        self.assertTrue(layout["auto"])
        self._env(self.usager).bf_set_systray_layout("n'importe quoi")
        self.assertEqual(self._env(self.usager).bf_get_systray_layout()["more"], [])

    def test_a_corrupted_stored_value_reads_as_empty(self):
        self.usager.sudo().bf_systray_layout = "{pas du json"
        self.assertEqual(self._env(self.usager).bf_get_systray_layout()["order"], [])
