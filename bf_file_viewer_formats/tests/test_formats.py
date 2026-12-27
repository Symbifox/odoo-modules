"""Les essais du visionneur se jouent dans le navigateur (hoot).

⚠️ Un filtre qui ne trouve aucun essai rend une suite « réussie » : on exige
donc aussi, dans le journal, le nombre d'essais de ce module.
"""

from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestFormats(HttpCase):

    def test_visionneur_hoot(self):
        with self.assertLogs("odoo.tests.common", level="INFO") as journal:
            self.browser_js(
                "/web/tests?headless&loglevel=2&preset=desktop&timeout=15000"
                "&filter=bf_file_viewer_formats",
                "", "", login="admin", timeout=600,
                success_signal="[HOOT] Test suite succeeded",
                error_checker=lambda message: "[HOOT]" not in message,
            )
        texte = "\n".join(journal.output)
        # Ancré : « 13 tests passed » ou « passed: 30 » ne valent pas nos 3 essais.
        # Le journal de hoot dit « [HOOT] Passed 3 tests (52 assertions, ...) ».
        self.assertRegex(texte, r"\b[Pp]assed 3 tests?\b|\b3 tests? (passed|completed)\b"
                                r"|\bpassed: 3\b",
                         "aucun essai du module n'a tourné :\n" + texte[-2000:])
