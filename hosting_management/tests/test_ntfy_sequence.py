"""Un avis par état au téléphone : alerte et rétabli sous une même séquence.

ntfy remplace un avis par le suivant de même `X-Sequence-ID`. Le dernier avis
affiché doit donc dire TOUT l'état courant : un rétabli partiel, ou une seconde
panne, ne doit pas effacer une panne qui dure.
"""
import re
from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.hosting_management.models.hosting_service import NTFY_SEQUENCE_SANTE


@tagged("post_install", "-at_install")
class TestNtfySequenceSante(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Une réplique porte ses propres pannes en cours : l'essai part d'aucune.
        cls.env["hosting.service"].sudo().search(
            [("health_alert_active", "=", True)]).write({"health_alert_active": False})
        cls.partenaire = cls.env["res.partner"].create({"name": "Client séquence"})
        cls.logiciel = cls.env["hosting.software"].create(
            {"name": "Logiciel séquence", "code": "SEQessai"})

    def _service(self, nom, alerte=False, **vals):
        return self.env["hosting.service"].create(dict({
            "name": nom, "partner_id": self.partenaire.id,
            "software_id": self.logiciel.id,
            "server_url": "https://%s.banc.invalid" % nom,
            "health_alert_active": alerte, "state": "active",
        }, **vals))

    def _pousser(self, services, alert_type="down"):
        items = [{"service": s, "status": "down", "error": "x",
                  "response_time_ms": 10} for s in services]
        with patch.object(type(self.env["hosting.ntfy"]), "send") as envoi:
            self.env["hosting.service"]._send_ntfy_alert(items, alert_type=alert_type)
        return envoi.call_args.kwargs

    def test_alerte_et_retabli_portent_la_meme_sequence(self):
        a = self._service("seq-a", alerte=True)
        attendue = re.sub(r"[^-_A-Za-z0-9]", "-", "%s-%s" % (
            NTFY_SEQUENCE_SANTE, self.env.cr.dbname))[:64]
        self.assertEqual(self._pousser(a)["sequence"], attendue)
        a.health_alert_active = False
        self.assertEqual(self._pousser(a, "recovered")["sequence"], attendue)

    def test_un_retabli_partiel_garde_la_panne_en_cours(self):
        self._service("seq-toujours-en-panne", alerte=True)
        revenu = self._service("seq-revenu")
        corps = self._pousser(revenu, "recovered")["body"]
        self.assertIn("seq-revenu", corps)
        self.assertIn("seq-toujours-en-panne", corps.split("seq-revenu", 1)[1])

    def test_une_seconde_panne_garde_la_premiere(self):
        self._service("seq-premiere", alerte=True)
        seconde = self._service("seq-seconde", alerte=True)
        corps = self._pousser(seconde)["body"]
        self.assertIn("seq-premiere", corps)
        self.assertEqual(corps.count("seq-seconde"), 1, "le lot n'est pas répété")

    def test_tout_est_retabli_aucune_ligne_de_plus(self):
        revenu = self._service("seq-seul")
        corps = self._pousser(revenu, "recovered")["body"]
        self.assertEqual(corps.strip().splitlines(), [corps.strip().splitlines()[0]])

    def test_un_service_muet_n_est_pas_liste(self):
        self._service("seq-muet", alerte=True, health_ntfy_priority="none")
        revenu = self._service("seq-revenu-2")
        self.assertNotIn("seq-muet", self._pousser(revenu, "recovered")["body"])

    def test_la_liste_est_bornee(self):
        for i in range(20):
            self._service("seq-borne-%02d" % i, alerte=True)
        revenu = self._service("seq-revenu-3")
        corps = self._pousser(revenu, "recovered")["body"]
        self.assertEqual(sum(1 for l in corps.splitlines() if "seq-borne-" in l), 15)
        self.assertIn("+ 5", corps)

    def test_un_retour_partiel_ne_fait_pas_taire_une_panne_urgente(self):
        self._service("seq-prod-en-panne", alerte=True)  # production : urgente
        banc = self._service("seq-banc-revenu", environment="staging")
        envoi = self._pousser(banc, "recovered")
        self.assertEqual(envoi["priority"], "urgent")
        self.assertRegex(envoi["title"], r", 1 (still offline|toujours hors ligne)$")

    def test_une_panne_mineure_ne_fait_pas_taire_une_panne_urgente(self):
        self._service("seq-prod-en-panne-2", alerte=True)
        banc = self._service("seq-banc-tombe", alerte=True, environment="staging")
        envoi = self._pousser(banc)
        self.assertEqual(envoi["priority"], "urgent")
        self.assertRegex(envoi["title"], r", 1 (still offline|toujours hors ligne)$")

    def test_un_retour_complet_reste_discret(self):
        banc = self._service("seq-banc-seul", environment="staging")
        self.assertEqual(self._pousser(banc, "recovered")["priority"], "low")

    def test_un_service_sorti_de_la_sonde_n_est_pas_liste(self):
        self._service("seq-deconnecte", alerte=True, state="cancelled")
        self._service("seq-exempte", alerte=True, health_exempt=True)
        corps = self._pousser(self._service("seq-revenu-4"), "recovered")["body"]
        self.assertNotIn("seq-deconnecte", corps)
        self.assertNotIn("seq-exempte", corps)

    def test_dans_une_meme_passe_la_panne_part_en_dernier(self):
        Service = type(self.env["hosting.service"])
        ordre = []
        with patch.object(Service, "_send_ntfy_alert",
                          side_effect=lambda lot, alert_type="down": ordre.append(alert_type)), \
             patch.object(Service, "_send_health_alert_email"), \
             patch.object(Service, "_is_in_maintenance_window", return_value=False):
            self.env["hosting.service"]._sante_envoyer_alertes(
                [{"service": self._service("p")}], [{"service": self._service("r")}], [])
        self.assertEqual(ordre, ["recovered", "down"])

    def test_l_en_tete_de_sequence_part_avec_la_publication(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("hosting.ntfy_url", "https://ntfy.banc.invalid")
        icp.set_param("hosting.ntfy_token", "jeton")
        icp.set_param("hosting.ntfy_topic", "hosting-alerts")
        with patch("requests.post", return_value=SimpleNamespace(ok=True)) as post:
            self.env["hosting.ntfy"].send("T", "B", sequence="s-1")
            self.env["hosting.ntfy"].send("T", "B")
        self.assertEqual(post.call_args_list[0].kwargs["headers"]["X-Sequence-ID"], "s-1")
        self.assertNotIn("X-Sequence-ID", post.call_args_list[1].kwargs["headers"])
