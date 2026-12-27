"""Les essais du lecteur se jouent dans le navigateur (hoot).

⚠️ Un filtre qui ne trouve aucun essai rend une suite « réussie » : on exige
donc aussi, dans le journal, le nombre d'essais de ce module.
"""

from odoo.tests import HttpCase, tagged

NOMBRE_D_ESSAIS = 3


@tagged("post_install", "-at_install")
class TestMediathequeHoot(HttpCase):

    def test_mediatheque_hoot(self):
        with self.assertLogs("odoo.tests.common", level="INFO") as journal:
            self.browser_js(
                "/web/tests?headless&loglevel=2&preset=desktop&timeout=15000"
                "&filter=%22%40bf_media_player_jellyfin%2F%22",  # entre guillemets : exact (sinon hoot ramasse aussi les ponts)
                "", "", login="admin", timeout=600,
                success_signal="[HOOT] Test suite succeeded",
                error_checker=lambda message: "[HOOT]" not in message,
            )
        texte = "\n".join(journal.output)
        n = NOMBRE_D_ESSAIS
        # Ancré : « 12 tests passed » ne vaut pas nos 2 essais.
        self.assertRegex(
            texte,
            rf"\b[Pp]assed {n} tests?\b|\b{n} tests? (passed|completed)\b|\bpassed: {n}\b",
            "les essais du module n'ont pas tous tourné :\n" + texte[-2000:],
        )
