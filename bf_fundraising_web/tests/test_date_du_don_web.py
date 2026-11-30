# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""Un don fait sur le site à 23 h 30, heure de Montréal, porte la date du
jour à Montréal, et l'équipe le valide le soir même.

Avant le correctif, le don était daté en UTC (l'usager public n'a pas de
fuseau) : le lendemain, et la validation le refusait comme « dans le futur »."""

from datetime import date

from freezegun import freeze_time

from odoo.tests import TransactionCase, tagged

# 2026-11-28 04 h 30 UTC = 2026-11-27 23 h 30 à Montréal (heure normale, UTC-5).
SOIR_A_MONTREAL = "2026-11-28 04:30:00"


@tagged("post_install", "-at_install")
class TestDateDuDonWeb(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Don en nature : la validation ne passe par aucune écriture comptable,
        # l'essai ne dépend donc pas d'un plan comptable.
        cls.produit = cls.env["product.product"].create(
            {
                "name": "Don en nature (essai de date)",
                "type": "service",
                "donation_type": "donation_in_kind",
                "tax_receipt_ok": False,
                "taxes_id": [(5,)],
                "supplier_taxes_id": [(5,)],
            }
        )
        cls.env.company.donation_credit_transfer_product_id = cls.produit
        cls.donateur = cls.env["res.partner"].create(
            {"name": "Donatrice du soir", "email": "soir@exemple.test"}
        )
        cls.public = cls.env.ref("base.public_user")
        cls.param = cls.env["ir.config_parameter"].sudo()

    def _don_du_site(self):
        # Comme le contrôleur /don/submit : usager public, en sudo.
        dons = self.env["donation.donation"].with_user(self.public).sudo()
        return dons.create_web_donation(self.donateur.id, 25.0)

    def _valider_par_l_equipe(self, don):
        # L'équipe travaille à Montréal : c'est son fuseau que compare la
        # validation du module OCA donation.
        don.with_context(tz="America/Montreal").validate()

    @freeze_time(SOIR_A_MONTREAL)
    def test_fuseau_de_la_societe(self):
        self.env.company.partner_id.tz = "America/Montreal"
        self.param.set_param("bf_timezone.default_tz", "Pacific/Auckland")
        don = self._don_du_site()
        self.assertEqual(don.donation_date, date(2026, 11, 27))
        self._valider_par_l_equipe(don)
        self.assertEqual(don.state, "done")

    @freeze_time(SOIR_A_MONTREAL)
    def test_societe_sans_fuseau_prend_celui_de_bf_timezone(self):
        self.env.company.partner_id.tz = False
        self.param.set_param("bf_timezone.default_tz", "America/Toronto")
        don = self._don_du_site()
        self.assertEqual(don.donation_date, date(2026, 11, 27))
        self._valider_par_l_equipe(don)
        self.assertEqual(don.state, "done")

    @freeze_time(SOIR_A_MONTREAL)
    def test_fuseau_illisible_passe_au_suivant(self):
        self.env.company.partner_id.tz = False
        self.param.set_param("bf_timezone.default_tz", "Pas/Un_Fuseau")
        self.env.ref("base.user_admin").tz = "America/Montreal"
        don = self._don_du_site()
        self.assertEqual(don.donation_date, date(2026, 11, 27))
