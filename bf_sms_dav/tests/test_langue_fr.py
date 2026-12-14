"""Catalogue ``i18n/fr.po`` du pont (18.0.1.0.1).

Le pont n'avait que ``fr_CA.po`` : un usager en fr_FR (ou fr_BE, fr_CH), qui
lit ``fr.po`` et non ``fr_CA.po``, voyait ses messages en anglais. ``fr.po``
porte les mêmes chaînes et le même français que ``fr_CA.po``.

Les langues sont activées dans l'essai : selon la base, en_US est seule
ou absente. Données fictives (555-09xx).
"""

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tools.translate import code_translations

from .test_ajout_au_carnet import COURT
from .test_suivi_carnets import CarnetsCase

GROUPES = "base.group_user,bf_sms_archive.group_sms_user"


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestCatalogueFr(CarnetsCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ("fr_FR", "fr_BE", "fr_CA", "en_CA"):
            cls.env["res.lang"]._activate_lang(code)

    def test_fr_rend_le_meme_francais_que_fr_ca(self):
        """Chaque chaîne Python et JavaScript du pont : fr_FR et fr_BE lisent
        exactement ce que lit fr_CA, et c'est du français (pas la source)."""
        for lecture in (code_translations.get_python_translations,
                        code_translations.get_web_translations):
            ca = lecture("bf_sms_dav", "fr_CA")
            self.assertTrue(ca, "fr_CA.po doit porter des traductions")
            for code in ("fr_FR", "fr_BE"):
                self.assertEqual(lecture("bf_sms_dav", code), ca, f"{lecture.__name__} {code}")
        self.assertTrue(code_translations.get_python_translations("bf_sms_dav", "fr_FR")[COURT]
                        .startswith("Ce numéro compte moins de 10 chiffres"))

    def test_un_usager_fr_fr_lit_le_refus_en_francais(self):
        """Le geste « Ajouter à un carnet » refusé sur un code court : le
        message suit la langue de l'usager (fr_FR, fr_CA en français ; en_CA
        dans la source). Témoin : aucune carte créée dans les trois cas."""
        Carte = self.env["bf.dav.card"].sudo()
        avant = Carte.search_count([])
        for code, debut in (("fr_FR", "Ce numéro compte moins de 10 chiffres"),
                            ("fr_CA", "Ce numéro compte moins de 10 chiffres"),
                            ("en_CA", "This number has fewer than 10 digits")):
            usager = new_test_user(self.env, login=f"essai_fr_{code.lower()}", groups=GROUPES, lang=code)
            carnet = self.env["bf.dav.addressbook"].sudo().create(
                {"name": "Carnet " + code, "owner_id": usager.id})
            fil = self._fil("5550931", usager)
            with self.assertRaises(UserError) as refus:
                self.Thread.with_user(usager).with_context(lang=code).messenger_add_to_book(
                    fil.id, carnet.id, "Code Court")
            self.assertTrue(str(refus.exception.args[0]).startswith(debut),
                            f"{code} : {refus.exception.args[0]}")
        self.assertEqual(Carte.search_count([]), avant, "aucune carte créée")
