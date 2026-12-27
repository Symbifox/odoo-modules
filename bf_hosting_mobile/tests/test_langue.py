# -*- coding: utf-8 -*-
"""L'état d'un service à terre, sur la bannière mobile, suit la langue de qui lit.

hosting_management écrit maintenant ses libellés de sélection en anglais (source),
le français vivant dans son `i18n/fr_CA.po`. `_mobile_alerts_down` lisait l'état
du dernier relevé par `_fields[...].selection`, c'est-à-dire la SOURCE : un
usager fr_CA lisait « Timed out » sur son téléphone. Il le lit désormais par
`_description_selection(self.env)`.

Le même service se lit en fr_CA (libellé français) puis en en_CA (source
anglaise). Les essais activent fr_CA et en_CA : selon la base, en_US est
absente ou seule.
"""
from datetime import timedelta

from odoo import fields
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestLangueLot9(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ("fr_CA", "en_CA"):
            cls.env["res.lang"]._activate_lang(code)
        cls.env["ir.module.module"]._load_module_terms(
            ["hosting_management"], ["fr_CA"], overwrite=True)
        cls.Service = cls.env["hosting.service"]
        # La fenêtre de maintenance tait les pannes depuis 18.0.1.3.0 : éteinte ici,
        # sinon l'essai échoue la nuit pour cette seule raison.
        cls.env["ir.config_parameter"].sudo().set_param(
            "hosting.maintenance_window_enabled", "False")
        partner = cls.env["res.partner"].create({"name": "Client langue"})
        software = cls.env["hosting.software"].create(
            {"name": "Logiciel langue", "code": "langue-essai"})
        cls.service = cls.Service.create({
            "name": "service-langue", "partner_id": partner.id,
            "software_id": software.id, "state": "active",
        })

    def _details(self, statut):
        """Deux relevés à une minute d'écart (de la même seconde, ils seraient départagés
        au hasard), lus dans chaque langue. Deux : depuis 18.0.1.3.0, une panne
        ne monte qu'après ``hosting.health_alert_min_consecutive`` relevés de suite."""
        now = fields.Datetime.now()
        for minutes in (1, 0):
            self.env["hosting.health.check"].create({
                "service_id": self.service.id,
                "check_date": now - timedelta(minutes=minutes),
                "status": statut,
            })
        self.service.invalidate_recordset()
        lus = {}
        for lang in ("fr_CA", "en_CA"):
            alertes = self.Service.with_context(lang=lang)._mobile_alerts_down()
            mienne = [a for a in alertes if a["id"] == self.service.id]
            self.assertEqual(len(mienne), 1, alertes)
            lus[lang] = mienne[0]["detail"]
        return lus

    def test_delai_depasse_dans_la_langue_du_lecteur(self):
        """hosting_service.py:39 : « timeout » se lit traduit, pas en source."""
        self.assertEqual(self._details("timeout"), {"fr_CA": "Délai dépassé", "en_CA": "Timed out"})

    def test_hors_ligne_dans_la_langue_du_lecteur(self):
        """hosting_service.py:39 : « down » se lit traduit (le repli français ne masque rien :
        il ne joue que pour un état inconnu)."""
        self.assertEqual(self._details("down"), {"fr_CA": "Hors ligne", "en_CA": "Offline"})
