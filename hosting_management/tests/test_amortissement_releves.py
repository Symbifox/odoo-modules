# -*- coding: utf-8 -*-
"""Amortissement des battements : une sonde par dépôt compte des RELEVÉS.

L'agent des conteneurs dépose un relevé toutes les cinq minutes, le cron de
santé juge à la minute. Un seul relevé « unhealthy », suivi d'un relevé sain,
pouvait donc être relu par trois contrôles, et la règle « deux contrôles non
verts de suite » faisait partir une alerte « hors ligne » pour un service qui
tournait.

Ce que ces essais tiennent en place :

* 🔴 Un relevé relu par plusieurs contrôles ne confirme rien : aucune alerte ;
* un deuxième relevé distinct, non vert lui aussi, confirme : l'alerte part ;
* un contrôle vert entre deux relevés malades coupe la série ;
* les sondes qui mesurent vraiment (HTTP) gardent l'ancienne règle ;
* le titre d'une alerte faite de services seulement dégradés ne dit plus
  « hors ligne », et un seul vrai hors ligne dans la liste garde le titre fort.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests.common import TransactionCase, tagged

# Adresse d'essai bâtie en deux morceaux : une adresse écrite d'un bloc ne
# change rien au comportement, et celle-ci ne doit ressembler à aucune vraie.
ADRESSE_ESSAI = "alertes-essai" + "@" + "example.org"


@tagged("post_install", "-at_install")
class TestAmortissementReleves(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.client = cls.env["res.partner"].create({"name": "Locataire essai"})
        cls.logiciel = cls.env["hosting.software"].create({
            "name": "Logiciel essai amortissement",
            "code": "T-AMORT",
            "software_type": "self_hosted",
        })
        cls.Service = cls.env["hosting.service"]

    def _service(self, nom, **extra):
        vals = {
            "name": nom,
            "partner_id": self.client.id,
            "software_id": self.logiciel.id,
            "state": "active",
        }
        vals.update(extra)
        return self.Service.create(vals)

    def _dock(self, nom):
        return self._service(nom, health_kind="docker",
                             docker_container="essai-amort-temoin")

    def _deposer(self, service, minutes_avant):
        """Un relevé de l'agent, daté : c'est ce qu'écrit la route de dépôt."""
        service.write({
            "agent_report_at": fields.Datetime.now() - timedelta(minutes=minutes_avant),
            "agent_container_running": True,
            "agent_container_health": "unhealthy",
        })

    def _juger(self, service, statut="degraded"):
        return self.Service._sante_enregistrer(
            service, (statut, None, None, "etat=running"), 2)

    # ── Un relevé relu plusieurs fois ────────────────────────────────────
    def test_un_releve_relu_trois_fois_n_alerte_pas(self):
        dock = self._dock("Conteneur relu trois fois")
        self._deposer(dock, minutes_avant=1)
        for _ in range(3):
            self.assertIsNone(self._juger(dock))
        self.assertFalse(dock.health_alert_active)

    def test_deux_releves_distincts_alertent(self):
        dock = self._dock("Conteneur vraiment malade")
        self._deposer(dock, minutes_avant=6)
        self.assertIsNone(self._juger(dock))
        self.assertIsNone(self._juger(dock))
        self._deposer(dock, minutes_avant=1)
        self.assertEqual(self._juger(dock), "down")
        self.assertTrue(dock.health_alert_active)

    def test_un_vert_entre_deux_releves_coupe_la_serie(self):
        dock = self._dock("Conteneur qui bat")
        self._deposer(dock, minutes_avant=11)
        self._juger(dock)
        self._deposer(dock, minutes_avant=6)
        self._juger(dock, "up")
        self._deposer(dock, minutes_avant=1)
        self.assertIsNone(self._juger(dock))
        self.assertFalse(dock.health_alert_active)

    def test_le_controle_dit_de_quel_releve_il_vient(self):
        dock = self._dock("Conteneur relu")
        self._deposer(dock, minutes_avant=2)
        self._juger(dock)
        controle = self.env["hosting.health.check"].search(
            [("service_id", "=", dock.id)], limit=1)
        self.assertEqual(controle.agent_report_at, dock.agent_report_at)

    # ── Les sondes qui mesurent gardent leur règle ───────────────────────
    def test_une_sonde_http_compte_toujours_des_controles(self):
        web = self._service("Site essai", server_url="https://essai-amort.invalid")
        self.assertIsNone(self._juger(web, "down"))
        self.assertEqual(self._juger(web, "down"), "down")
        controle = self.env["hosting.health.check"].search(
            [("service_id", "=", web.id)], limit=1)
        self.assertFalse(controle.agent_report_at)

    # ── Le titre ne dit plus « hors ligne » pour un service qui tourne ───
    def _sujet(self, items):
        self.env["ir.config_parameter"].sudo().set_param(
            "hosting.health_alert_email", ADRESSE_ESSAI)
        dernier = self.env["mail.mail"].search([], order="id desc", limit=1).id or 0
        with patch.object(type(self.env["mail.mail"]), "send",
                          lambda self_, *a, **k: None):
            self.Service._send_health_alert_email(items, "down")
        return self.env["mail.mail"].search([("id", ">", dernier)], limit=1).subject

    def test_titre_degrade_quand_rien_n_est_hors_ligne(self):
        a = self._service("Service A")
        b = self._service("Service B")
        hors_ligne = self._sujet([{"service": a, "status": "down", "error": "x"}])
        degrade = self._sujet([{"service": a, "status": "degraded", "error": "x"}])
        mixte = self._sujet([{"service": a, "status": "degraded", "error": "x"},
                             {"service": b, "status": "down", "error": "x"}])
        self.assertNotEqual(degrade, hors_ligne)
        self.assertRegex(degrade.lower(), r"degraded|dégradé")
        self.assertEqual(mixte.replace("2", "1"), hors_ligne,
                         "un vrai hors ligne dans la liste garde le titre fort")
