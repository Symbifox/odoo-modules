# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Une licence à renouvellement automatique sort du digest des expirations.

Le digest signalait une licence à quelques jours de son échéance alors que le
fournisseur annonçait son renouvellement automatique. Une licence cochée « Renouvellement automatique » n'y paraît plus tant que sa date
n'est pas dépassée de plus de 14 jours. Passé ce délai, elle revient, nommée
« Renewal not recorded » : le renouvellement n'a pas été consigné, ou il n'a pas
eu lieu.

⚠️ La base d'essai peut porter de vraies données : le digest y voit aussi
d'autres licences. Chaque cas a donc son propriétaire, et les avis se
reconnaissent au nom de ce propriétaire, porté par le sujet.
"""

from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged

from ..models.hosting_lang import user_env


@tagged("post_install", "-at_install")
class TestLicenceRenouvellementAuto(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.serveur = cls.env["hosting.server"].create({
            "name": "Serveur essai", "code": "SRV-ESSAI",
            "hostname": "srv.essai.example", "server_type": "production",
            "state": "active"})
        cls.logiciel = cls.env["hosting.software"].create({
            "name": "Logiciel essai", "code": "logiciel-essai",
            "software_type": "self_hosted"})
        cls.responsable = cls.env["res.users"].create({
            "name": "Responsable essai",
            "login": "responsable.renouvellement@essai.invalid",
            "email": "responsable.renouvellement@essai.invalid"})
        cls.today = fields.Date.today()
        cls.grace = cls.env["hosting.license"].AUTO_RENEW_GRACE_DAYS

    def _licence(self, etiquette, ecart_jours, auto_renew):
        """Une licence dont l'échéance est à `ecart_jours` d'aujourd'hui, seule chez son propriétaire."""
        proprio = self.env["res.partner"].create({
            "name": f"Proprio essai {etiquette}", "is_company": True})
        self.env["hosting.service"].create({
            "name": f"Service essai {etiquette}",
            "software_id": self.logiciel.id,
            "server_id": self.serveur.id,
            "partner_id": proprio.id,
            "state": "active",
            "user_id": self.responsable.id,
        })
        self.env["hosting.license"].create({
            "name": f"Licence essai {etiquette}",
            "owner_partner_id": proprio.id,
            "expiry_date": self.today + timedelta(days=ecart_jours),
            "auto_renew": auto_renew,
            "seats_total": 3,
        })
        return proprio

    def _avis(self, proprio):
        """Les avis de la passe qui visent ce propriétaire."""
        depuis = self.env["mail.mail"].search([], order="id desc", limit=1).id or 0
        self.env["hosting.license"]._cron_expiry_alerts()
        return self.env["mail.mail"].search([("id", ">", depuis)]).filtered(
            lambda mail: proprio.name in (mail.subject or ""))

    def _statut(self, msgid):
        return user_env(self.env, self.responsable)._(msgid)

    def test_renouvellement_auto_avant_l_echeance_ne_crie_pas(self):
        proprio = self._licence("avant", 13, True)
        self.assertFalse(
            self._avis(proprio),
            "une licence à renouvellement automatique, à 13 jours, est au digest")

    def test_renouvellement_auto_le_jour_de_l_echeance_ne_crie_pas(self):
        proprio = self._licence("jour", 0, True)
        self.assertFalse(self._avis(proprio), "le jour de l'échéance, le digest crie")

    def test_renouvellement_auto_dans_le_delai_de_grace_ne_crie_pas(self):
        # Dernier jour du délai : la date est passée de `grace` jours exactement.
        proprio = self._licence("grace", -self.grace, True)
        self.assertFalse(
            self._avis(proprio),
            "dans le délai de grâce, le digest crie avant le relevé du fournisseur")

    def test_renouvellement_auto_non_consigne_revient_nomme(self):
        # Premier jour hors délai.
        proprio = self._licence("hors-delai", -(self.grace + 1), True)
        avis = self._avis(proprio)
        self.assertEqual(len(avis), 1, "la date passée sans bouger ne revient pas au digest")
        corps = str(avis.body_html)
        self.assertIn(self._statut("Renewal not recorded"), corps)
        self.assertNotIn(
            ">%s<" % self._statut("Expired"), corps,
            "la licence renouvelée seule est dite « expirée »")

    def test_sans_renouvellement_auto_le_digest_crie_toujours(self):
        proprio = self._licence("manuel", 13, False)
        avis = self._avis(proprio)
        self.assertEqual(len(avis), 1, "une licence ordinaire à 13 jours n'est plus au digest")
        self.assertIn(self._statut("%s d") % 13, str(avis.body_html))

    def test_sans_renouvellement_auto_expiree_reste_expiree(self):
        proprio = self._licence("manuel-expiree", -3, False)
        avis = self._avis(proprio)
        self.assertEqual(len(avis), 1)
        corps = str(avis.body_html)
        self.assertIn(">%s<" % self._statut("Expired"), corps)
        self.assertNotIn(self._statut("Renewal not recorded"), corps)
