"""Le destinataire choisi du code, quand la page nomme un BÉNÉFICIAIRE.

Ce qui compte : la partie nommée est le bénéficiaire, donc le destinataire se
choisit parmi SES contacts, jamais parmi ceux du payeur ; le contact choisi
passe devant le repli du pont (le contact bénéficiaire d'une société sans
adresse) ; changer de bénéficiaire refuse un choix devenu étranger, mais un
choix périmé resté chez le bénéficiaire ne bloque pas le passage à un autre de
ses contacts ; tant que le destinataire choisi vaut, changer le contact
bénéficiaire sous lui ne déconnecte personne ; et archiver la fiche du contact
choisi oublie les codes et les appareils, la partie nommée étant le bénéficiaire.
"""
from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import Form, HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.bf_stepbystep_beneficiary.controllers.portal import (
    ProgressionPortailBeneficiaire,
)
from odoo.addons.bf_stepbystep_clients.tests.test_portail import _Mandat

CODE = "123456"


class _MandatPayeParUnTiers(_Mandat):

    def _monter(self):
        self.projet, _colonnes = self._mandat(self.env)
        Partenaire = self.env["res.partner"]
        self.payeur = Partenaire.create({
            "name": "Association qui paie", "is_company": True,
            "email": "payeur@essai.invalid"})
        self.contact_du_payeur = Partenaire.create({
            "name": "Paul du Payeur", "parent_id": self.payeur.id,
            "email": "paul@payeur.invalid"})
        self.beneficiaire = Partenaire.create({
            "name": "Bêta inc.", "is_company": True, "email": "info@beta.invalid"})
        self.alice = Partenaire.create({
            "name": "Alice Fictive", "parent_id": self.beneficiaire.id,
            "email": "alice@beta.invalid"})
        self.jean = Partenaire.create({
            "name": "Jean Fictif", "parent_id": self.beneficiaire.id,
            "email": "jean@beta.invalid"})
        self.projet.partner_id = self.payeur
        self.projet.bf_beneficiary_id = self.beneficiaire
        self.projet.action_progression_portal_publish()
        self.projet.progression_otp_required = True

    def _semer(self):
        self.env["bf.progression.device"].sudo()._retenir(
            self.projet, email="info@beta.invalid", ip="203.0.113.7")
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True
        self.env["bf.progression.otp"].sudo()._envoyer(
            self.projet, destinataire="info@beta.invalid")

    def _traces(self):
        domaine = [("project_id", "=", self.projet.id)]
        return (self.env["bf.progression.device"].sudo().search_count(domaine),
                self.env["bf.progression.otp"].sudo().search_count(domaine))


@tagged("post_install", "-at_install")
class TestDestinataireChezLeBeneficiaire(TransactionCase, _MandatPayeParUnTiers):

    def setUp(self):
        super().setUp()
        self._monter()

    def _adresse(self):
        return ProgressionPortailBeneficiaire._progression_destinataire_du_code(
            self.projet, nomme=self.projet._progression_partie_nommee())

    def test_la_partie_nommee_est_le_beneficiaire(self):
        self.assertEqual(self.projet._progression_partie_nommee(), self.beneficiaire)
        self.assertEqual(self.projet.progression_named_party_id, self.beneficiaire)
        self.projet.bf_beneficiary_id = self.jean
        self.assertEqual(self.projet.progression_named_party_id, self.beneficiaire)
        self.projet.bf_beneficiary_id = False
        self.assertEqual(self.projet.progression_named_party_id, self.payeur)

    def test_le_contact_du_beneficiaire_recoit_le_code(self):
        self.assertEqual(self._adresse(), "info@beta.invalid")
        self.projet.progression_otp_recipient_id = self.alice
        self.assertEqual(self._adresse(), "alice@beta.invalid")

    def test_jamais_un_contact_du_payeur(self):
        """🔴 Le payeur ouvrirait la page d'un dossier qui n'est pas le sien."""
        for contact in (self.contact_du_payeur, self.payeur):
            with self.subTest(contact.name), self.assertRaises(ValidationError):
                self.projet.progression_otp_recipient_id = contact
        self.assertFalse(self.projet.progression_otp_recipient_id)

    def test_le_choix_passe_devant_le_repli_du_pont(self):
        """Société bénéficiaire SANS adresse, bénéficiaire saisi comme contact :
        le pont envoyait le code à ce contact. Le destinataire choisi l'emporte."""
        self.beneficiaire.email = False
        self.projet.bf_beneficiary_id = self.jean
        self.assertEqual(self._adresse(), "jean@beta.invalid")
        self.projet.progression_otp_recipient_id = self.alice
        self.assertEqual(self._adresse(), "alice@beta.invalid")
        # Le choix cesse de valoir : le repli du pont reprend, pas le payeur.
        self.alice.active = False
        self.assertEqual(self._adresse(), "jean@beta.invalid")

    def test_changer_de_beneficiaire_refuse_un_choix_devenu_etranger(self):
        self.projet.progression_otp_recipient_id = self.alice
        autre = self.env["res.partner"].create({
            "name": "Gamma ltée", "is_company": True, "email": "info@gamma.invalid"})
        with self.assertRaises(ValidationError):
            self.projet.bf_beneficiary_id = autre
        # Retirer le bénéficiaire fait nommer le payeur : même refus.
        with self.assertRaises(ValidationError):
            self.projet.bf_beneficiary_id = False
        self.projet.write({"bf_beneficiary_id": autre.id,
                           "progression_otp_recipient_id": False})
        self.assertEqual(self.projet.progression_named_party_id, autre)

    def test_un_choix_perime_ne_bloque_pas_un_changement_de_contact_beneficiaire(self):
        """Le contact choisi a été archivé sur SA fiche : passer le bénéficiaire
        à un autre contact de la MÊME société ne se refuse pas pour autant."""
        self.projet.progression_otp_recipient_id = self.alice
        self.alice.active = False
        self.assertFalse(self.projet._progression_otp_destinataire_choisi(),
                         "prémisse : le choix ne vaut plus")
        self.projet.write({"bf_beneficiary_id": self.jean.id})
        self.assertEqual(self.projet.bf_beneficiary_id, self.jean)
        chef = new_test_user(self.env, login="chef_dest_pont_perime",
                             groups="project.group_project_manager")
        with Form(self.projet.with_user(chef)) as fiche:
            fiche.bf_beneficiary_id = self.beneficiaire
            self.assertEqual(fiche.progression_otp_recipient_id, self.alice)
        self.assertEqual(self.projet.bf_beneficiary_id, self.beneficiaire)
        self.assertEqual(self.projet.progression_otp_recipient_id, self.alice)
        self.assertEqual(self._adresse(), "info@beta.invalid")
        # Périmé ET étranger : retirer le bénéficiaire fait nommer le payeur.
        with self.assertRaises(ValidationError):
            self.projet.bf_beneficiary_id = False

    def test_la_fiche_vide_le_choix_quand_le_beneficiaire_change(self):
        self.projet.progression_otp_recipient_id = self.alice
        autre = self.env["res.partner"].create({
            "name": "Gamma ltée", "is_company": True, "email": "info@gamma.invalid"})
        chef = new_test_user(self.env, login="chef_dest_pont",
                             groups="project.group_project_manager")
        with Form(self.projet.with_user(chef)) as fiche:
            fiche.bf_beneficiary_id = autre
            self.assertFalse(fiche.progression_otp_recipient_id)
        self.assertFalse(self.projet.progression_otp_recipient_id)
        self.assertEqual(self.projet.bf_beneficiary_id, autre)

    def test_sous_un_destinataire_choisi_changer_de_contact_ne_deconnecte_pas(self):
        """Société sans adresse : sans choix, changer le contact bénéficiaire
        change de lecteur et purge. Avec un destinataire choisi, le lecteur
        reste le même."""
        self.beneficiaire.email = False
        self.projet.bf_beneficiary_id = self.jean
        self.projet.progression_otp_recipient_id = self.alice
        self._semer()
        self.assertEqual(self._traces(), (1, 1))
        autre_contact = self.env["res.partner"].create({
            "name": "Luc Fictif", "parent_id": self.beneficiaire.id,
            "email": "luc@beta.invalid"})
        self.projet.bf_beneficiary_id = autre_contact
        self.assertEqual(self._traces(), (1, 1))
        # Témoin : sans le choix, le même changement purge.
        self.projet.progression_otp_recipient_id = False
        self._semer()
        self.assertEqual(self._traces(), (1, 1))
        self.projet.bf_beneficiary_id = self.jean
        self.assertEqual(self._traces(), (0, 0))

    def test_choisir_un_destinataire_oublie_codes_et_appareils(self):
        self._semer()
        self.assertEqual(self._traces(), (1, 1))
        self.projet.progression_otp_recipient_id = self.alice
        self.assertEqual(self._traces(), (0, 0))

    def test_archiver_le_contact_choisi_du_beneficiaire_oublie(self):
        """La fiche du contact se compare à la partie que la page NOMME : ici le
        bénéficiaire. Lue chez le payeur, elle ne vaudrait ni avant ni après,
        et rien ne serait oublié."""
        self.projet.progression_otp_recipient_id = self.alice
        self._semer()
        self.assertEqual(self._traces(), (1, 1))
        self.alice.active = False
        self.assertEqual(self._traces(), (0, 0))
        self.assertEqual(self.projet.progression_otp_recipient_id, self.alice)


@tagged("post_install", "-at_install")
class TestDestinataireChezLeBeneficiaireALaPage(HttpCase, _MandatPayeParUnTiers):

    def setUp(self):
        super().setUp()
        self._monter()
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True

    def test_la_page_envoie_le_code_au_contact_choisi_du_beneficiaire(self):
        self.projet.progression_otp_recipient_id = self.alice
        with patch("odoo.addons.bf_stepbystep_clients.models.progression_otp"
                   ".secrets.randbelow", return_value=int(CODE)):
            page = self.url_open(
                "/progression/%s/%s" % (self.projet.id, self.projet.progression_portal_token),
                allow_redirects=False).text
        self.assertIn("a***@beta.invalid", page)
        self.assertNotIn("p***@", page)
        code = self.env["bf.progression.otp"].sudo().search(
            [("project_id", "=", self.projet.id)])
        self.assertEqual(code.email, "alice@beta.invalid")
        self.assertEqual(code.mail_id.email_to, "alice@beta.invalid")
