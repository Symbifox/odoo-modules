# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""La migration 18.0.4.7.0 : remplacer le français livré, jamais une retouche.

Cet essai la garde.
"""

import importlib.util

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged


def _migration():
    path = get_module_path("bf_hosting_patch") + "/migrations/18.0.4.7.0/end-migrate.py"
    spec = importlib.util.spec_from_file_location("bf_hosting_patch_mig_traductions", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged("post_install", "-at_install")
class TestMigrationTraductions(TransactionCase):

    def setUp(self):
        super().setUp()
        self.mig = _migration()
        if "fr_CA" not in {c for c, _n in self.env["res.lang"].get_installed()}:
            self.env["res.lang"]._activate_lang("fr_CA")

    def _aide(self, model, field):
        return self.env["ir.model.fields"]._get(model, field)

    def test_le_francais_livre_est_remplace(self):
        rec = self._aide("bf.patch.system", "apply_allowed")
        livre = self.mig.AIDES[("bf.patch.system", "apply_allowed")]
        rec.update_field_translations("help", {"fr_CA": livre})
        self.mig.migrate(self.env.cr, "18.0.4.6.0")
        rec.invalidate_recordset()
        aide = rec.with_context(lang="fr_CA").help
        self.assertIn("ProgramData", aide)
        self.assertTrue(aide.startswith("Le fichier de consentement"))

    def test_une_retouche_de_l_organisation_est_laissee(self):
        rec = self._aide("bf.patch.job", "package_names")
        rec.update_field_translations("help", {"fr_CA": "Notre propre aide."})
        self.mig.migrate(self.env.cr, "18.0.4.6.0")
        rec.invalidate_recordset()
        self.assertEqual(rec.with_context(lang="fr_CA").help, "Notre propre aide.")

    def test_le_libelle_de_selection_suit(self):
        sel = self.env["ir.model.fields.selection"].search([
            ("field_id.model", "=", "bf.patch.system"),
            ("field_id.name", "=", "package_manager"), ("value", "=", "winget"),
        ])
        sel.update_field_translations("name", {"fr_CA": "winget"})
        self.mig.migrate(self.env.cr, "18.0.4.6.0")
        sel.invalidate_recordset()
        self.assertEqual(sel.with_context(lang="fr_CA").name,
                         "winget + Windows Update")

    def test_une_installation_neuve_ne_fait_rien(self):
        rec = self._aide("bf.patch.system", "apply_allowed")
        rec.update_field_translations(
            "help", {"fr_CA": self.mig.AIDES[("bf.patch.system", "apply_allowed")]})
        self.mig.migrate(self.env.cr, None)
        rec.invalidate_recordset()
        self.assertNotIn("ProgramData", rec.with_context(lang="fr_CA").help)
