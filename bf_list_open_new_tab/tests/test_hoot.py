"""Les essais du module se jouent dans le navigateur (hoot).

⚠️ Un filtre qui ne trouve aucun essai rend une suite « réussie » : on exige
donc aussi, dans le journal, le nombre d'essais de ce module.
"""

from odoo.tests import HttpCase, tagged

NOMBRE_D_ESSAIS = 23


@tagged("post_install", "-at_install")
class TestListeNouvelOnglet(HttpCase):

    def test_liste_nouvel_onglet_hoot(self):
        # La console du navigateur va dans le journal « browser » de l'essai, pas
        # dans odoo.tests.common (odoo/tests/common.py, _handle_console).
        with self.assertLogs(self._logger.getChild("browser"), level="INFO") as journal:
            self.browser_js(
                "/web/tests?headless&loglevel=2&preset=desktop&timeout=15000"
                # Entre guillemets : exact (sans eux, hoot fait une recherche floue).
                "&filter=%22%40bf_list_open_new_tab%2F%22",
                "", "", login="admin", timeout=600,
                success_signal="[HOOT] Test suite succeeded",
                error_checker=lambda message: "[HOOT]" not in message,
            )
        texte = "\n".join(journal.output)
        n = NOMBRE_D_ESSAIS
        self.assertRegex(
            texte,
            rf"\b[Pp]assed {n} tests?\b|\b{n} tests? (passed|completed)\b"
            rf"|\bpassed: {n}\b",
            "les essais du module n'ont pas tous tourné :\n" + texte[-2000:],
        )
