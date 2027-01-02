# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Les filigranes des synchros ne vident plus le cache de tous les workers.

``set_param`` appelle ``registry.clear_cache()`` : la synchro VOIP.ms (aux 6 h),
son alerte de solde et la synchro Cloudflare refroidissaient tous les
workers, dont la page suivante coûtait une à deux secondes de plus. Les filigranes
passent en SQL (models/filigrane.py) ; la page Paramètres les lit en SQL et ne
les réécrit plus à l'enregistrement.
"""
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from ..models.filigrane import SETTINGS_WATERMARKS, read_watermarks, write_watermarks


@tagged("post_install", "-at_install")
class TestFiligranesSansSignal(TransactionCase):

    def setUp(self):
        super().setUp()
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("hosting.voipms_enabled", "1")
        ICP.set_param("hosting.voipms_api_username", "essai@essai.invalid")
        ICP.set_param("hosting.voipms_api_password", "essai")
        ICP.set_param("hosting.voipms_low_balance_threshold", "0")
        self.Did = self.env["hosting.voip.did"]
        self.env.registry.cache_invalidated.clear()

    def _signaux(self):
        return set(self.env.registry.cache_invalidated)

    def test_ecriture_sans_signal_et_relue(self):
        write_watermarks(self.env, {"hosting.voipms_last_balance": "12.34"})
        self.assertFalse(self._signaux())
        self.assertEqual(
            read_watermarks(self.env, ["hosting.voipms_last_balance"]),
            {"hosting.voipms_last_balance": "12.34"})
        self.assertEqual(
            read_watermarks(self.env, ["hosting.cle_absente_essai"]),
            {"hosting.cle_absente_essai": False})

    def test_valeur_inchangee_non_reecrite(self):
        write_watermarks(self.env, {"hosting.voipms_last_sync": "2026-12-19 20:10:03"})
        self.env.cr.execute(
            "UPDATE ir_config_parameter SET write_date = '2000-01-01'"
            " WHERE key = 'hosting.voipms_last_sync'")
        write_watermarks(self.env, {"hosting.voipms_last_sync": "2026-12-19 20:10:03"})
        self.env.cr.execute(
            "SELECT write_date FROM ir_config_parameter WHERE key = 'hosting.voipms_last_sync'")
        self.assertEqual(str(self.env.cr.fetchone()[0])[:10], "2000-01-01")

    def test_alerte_de_solde_sans_signal(self):
        with patch.object(type(self.Did), "_voipms_fetch_balance", return_value=20.1):
            self.Did._cron_voipms_balance_alert()
        self.assertFalse(self._signaux(), "l'alerte de solde ne doit vider aucun cache")
        valeurs = read_watermarks(
            self.env, ["hosting.voipms_last_balance", "hosting.voipms_last_balance_date"])
        self.assertEqual(valeurs["hosting.voipms_last_balance"], "20.10")
        self.assertTrue(valeurs["hosting.voipms_last_balance_date"])

    def test_synchro_sans_signal(self):
        Did, Cdr, Tr = type(self.Did), type(self.env["hosting.voip.cdr"]), \
            type(self.env["hosting.voip.transaction"])
        with patch.object(Did, "_sync_dids", return_value=0), \
                patch.object(Did, "_voipms_fetch_balance", return_value=7.5), \
                patch.object(Cdr, "_sync_from_voipms", return_value=0), \
                patch.object(Tr, "_sync_from_voipms", return_value=0):
            stats = self.Did._voipms_sync(manual=False)
        self.assertEqual(stats["errors"], 0)
        self.assertFalse(self._signaux(), "la synchro ne doit vider aucun cache")
        valeurs = read_watermarks(
            self.env, ["hosting.voipms_last_balance", "hosting.voipms_last_sync"])
        self.assertEqual(valeurs["hosting.voipms_last_balance"], "7.50")
        self.assertTrue(valeurs["hosting.voipms_last_sync"])

    def test_parametres_lisent_la_base_pas_le_cache(self):
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("hosting.voipms_last_balance", "1.00")
        # Le cache de get_param porte maintenant 1.00 : c'est l'état d'un worker
        # qui n'a pas vu passer la synchro.
        self.assertEqual(ICP.get_param("hosting.voipms_last_balance"), "1.00")
        write_watermarks(self.env, {"hosting.voipms_last_balance": "99.00"})
        valeurs = self.env["res.config.settings"].get_values()
        self.assertEqual(valeurs["hosting_voipms_last_balance"], "99.00")

    def test_enregistrer_les_parametres_ne_reecrit_pas_le_filigrane(self):
        # Le set_values de base réécrit chaque champ « config » de la page avec
        # la valeur qu'elle affiche : un filigrane resté là reviendrait périmé.
        Reglages = self.env["res.config.settings"]
        config = dict(Reglages._get_classified_fields()["config"])
        for champ in SETTINGS_WATERMARKS:
            self.assertNotIn(champ, config, f"{champ} ne doit plus être un config_parameter")
        self.assertFalse(
            set(SETTINGS_WATERMARKS.values()) & {str(v) for v in config.values()})
