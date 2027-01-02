"""Un avis peut viser un particulier, et la désignation de l'adresse se pratique.

Avant : le responsable d'un avis devait être une organisation, et la fiche d'un particulier ne
montrait aucun endroit où désigner l'adresse de réception. Un client hébergé en son propre nom
ne pouvait donc recevoir aucun avis.

Ce qui ne change pas, et que ces essais tiennent : l'adresse n'est JAMAIS devinée. Sans
désignation, rien ne part, ni au courriel général de la fiche, ni ailleurs.

Les essais créent leurs propres fiches (préfixe `zz-`, adresses en `@example.invalid`).
"""
from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .common import BreachNoticeCase


@tagged("post_install", "-at_install", "registre_incidents")
class TestAvisParticulier(BreachNoticeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Rien supposé de la base : langue activée, catalogue rechargé, langue des comptes posée.
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(["privacy_breach_notice"], ["fr_CA"], overwrite=True)
        (cls.manager | cls.reader).write({"lang": "fr_CA"})
        cls.Notice = cls.Notice.with_context(lang="fr_CA")
        Partner = cls.env["res.partner"]
        cls.personne = Partner.create({"name": "zz-particulier essai", "is_company": False,
                                       "email": "zz-general@example.invalid"})
        cls.sans_designation = Partner.create({"name": "zz-organisation sans désignation", "is_company": True,
                                               "email": "zz-info@example.invalid"})

    def _compteurs_d_envoi(self):
        """Ce qui partirait : courriels, notifications ET envois différés (mail_post_defer)."""
        return tuple(self.env[m].sudo().with_context(active_test=False).search_count([])
                     for m in ("mail.mail", "mail.notification", "mail.message.schedule"))

    # --- le particulier ------------------------------------------------
    def test_un_particulier_est_son_propre_destinataire(self):
        notice = self._breach(responsible_id=self.personne.id)
        self.assertEqual(notice.officer_partner_id, self.personne,
                         "un particulier client en son propre nom reçoit lui-même ses avis")
        self.assertFalse(notice.officer_email, "être son propre destinataire ne donne aucune adresse")

    def test_un_particulier_sans_adresse_designee_ne_recoit_rien_de_devine(self):
        notice = self._breach(responsible_id=self.personne.id)
        self.env.flush_all()
        avant = self._compteurs_d_envoi()
        message = str(self.assertUserErrorNotAccess(notice.action_send).args[0])
        self.assertIn("adresse de réception", message)
        self.assertNotIn("zz-general@example.invalid", message)
        self.env.flush_all()
        self.assertEqual(self._compteurs_d_envoi(), avant, "rien ne part, nulle part")
        self.assertEqual(notice.state, "draft")
        self.assertFalse(notice.sudo().mail_id)
        self.assertFalse(notice.sudo().sent_to)

    def test_un_particulier_avec_adresse_designee_recoit_son_avis(self):
        # La garde du rôle qui désigne vit dans le socle (privacy_consent) : hors de cet essai.
        self.personne.write({"privacy_officer_email": "zz-designee@example.invalid"})
        notice = self._breach(responsible_id=self.personne.id)
        self.assertEqual(notice.officer_email, "zz-designee@example.invalid")
        notice.action_send()
        self.assertEqual(notice.state, "sent")
        self.assertEqual(notice.sent_to, "zz-designee@example.invalid")
        mail = notice.sudo().mail_id
        self.assertEqual(mail.email_to, "zz-designee@example.invalid")
        self.assertFalse(mail.recipient_ids, "jamais au courriel général de la fiche")
        self.assertNotIn("zz-general@example.invalid", (mail.email_to or "") + (mail.email_cc or ""))

    def test_un_contact_rattache_n_est_jamais_le_responsable(self):
        """La fiche d'un contact rattaché à un client ne reçoit rien, désignation ou pas."""
        sans_rien = self._breach(responsible_id=self.rprp.id)
        self.assertFalse(sans_rien.officer_partner_id, "un contact rattaché n'est le destinataire de rien")
        self.rprp.sudo().write({"privacy_officer_email": "zz-contact@example.invalid"})
        notice = self._breach(responsible_id=self.rprp.id)
        message = str(self.assertUserErrorNotAccess(notice.action_send).args[0])
        self.assertIn("organisation ou particulier", message)
        self.assertIn(self.org.name, message, "le refus nomme la fiche à laquelle le contact est rattaché")
        self.assertFalse(notice.sudo().mail_id)
        self.assertEqual(notice.state, "draft")

    def test_le_choix_du_responsable_offre_le_particulier_pas_le_contact(self):
        domaine = safe_eval(self.env["privacy.breach.notice"]._fields["responsible_id"].domain)
        offerts = self.env["res.partner"].search(
            domaine + [("id", "in", (self.org | self.personne | self.rprp).ids)])
        self.assertEqual(offerts, self.org | self.personne)

    # --- la désignation se pratique ------------------------------------
    def test_le_refus_dit_ou_saisir_l_adresse(self):
        notice = self._breach(responsible_id=self.sans_designation.id)
        message = str(self.assertUserErrorNotAccess(notice.action_send).args[0])
        for attendu in ("adresse de réception", "zz-organisation sans désignation",
                        "Vie privée (Loi 25)", "Adresse de réception désignée", "jamais"):
            self.assertIn(attendu, message)
        self.assertNotIn("zz-info@example.invalid", message)
        self.assertFalse(notice.sudo().mail_id)

    def test_le_refus_garde_la_liste_de_tout_ce_qui_manque(self):
        notice = self._breach(responsible_id=self.sans_designation.id, circumstances=False)
        message = str(self.assertUserErrorNotAccess(notice.action_send).args[0])
        self.assertIn("adresse de réception", message)
        self.assertIn("circonstances", message)

    def test_le_brouillon_suit_la_designation_de_la_fiche(self):
        brouillon = self._breach(responsible_id=self.sans_designation.id)
        envoye = self._breach()
        envoye.action_send()
        self.assertFalse(brouillon.officer_email)
        self.env.flush_all()
        avant = self._compteurs_d_envoi()
        self.sans_designation.write({"privacy_officer_email": "zz-nouvelle@example.invalid"})
        self.assertEqual(brouillon.officer_email, "zz-nouvelle@example.invalid",
                         "la personne qui vient de désigner l'adresse la voit au brouillon")
        # Un avis envoyé garde ce qu'il portait à l'envoi.
        try:
            self.org.write({"privacy_officer_email": "zz-autre@example.invalid"})
        except UserError:
            self.fail("changer la désignation a voulu réécrire un avis déjà envoyé")
        self.assertEqual(envoye.officer_email, "rprp@client-essai.invalid")
        self.assertEqual(envoye.sent_to, "rprp@client-essai.invalid")
        self.env.flush_all()
        self.assertEqual(self._compteurs_d_envoi(), avant, "changer une désignation n'envoie rien")

    def test_le_brouillon_suit_la_nature_de_la_fiche(self):
        """`is_company` et `parent_id` changent la désignation lue.

        Un particulier client en son propre nom est son propre destinataire. Dès que sa fiche
        devient une organisation, ou se rattache à une autre fiche, il ne l'est plus : le
        brouillon ne doit pas continuer de le nommer.
        """
        devenue_organisation = self.env["res.partner"].create(
            {"name": "zz-particulier devenu organisation", "is_company": False})
        rattachee = self.env["res.partner"].create({"name": "zz-particulier rattaché", "is_company": False})
        brouillon_a = self._breach(responsible_id=devenue_organisation.id)
        brouillon_b = self._breach(responsible_id=rattachee.id)
        self.assertEqual(brouillon_a.officer_partner_id, devenue_organisation)
        self.assertEqual(brouillon_b.officer_partner_id, rattachee)
        self.env.flush_all()
        avant = self._compteurs_d_envoi()
        devenue_organisation.write({"is_company": True})
        self.assertFalse(brouillon_a.officer_partner_id,
                         "une organisation qui n'a désigné personne n'a pas de destinataire")
        rattachee.write({"parent_id": self.sans_designation.id})
        self.assertFalse(brouillon_b.officer_partner_id,
                         "un contact rattaché à une organisation n'est plus son propre destinataire")
        self.env.flush_all()
        self.assertEqual(self._compteurs_d_envoi(), avant, "rien ne part")
        # Témoin : une écriture qui ne touche pas la désignation ne réécrit pas le brouillon.
        temoin = self._breach(responsible_id=self.personne.id)
        temoin.write({"officer_partner_id": False})
        self.personne.write({"comment": "zz-note sans rapport"})
        self.assertFalse(temoin.officer_partner_id, "le brouillon n'est relu que si la désignation change")

    def test_le_brouillon_offre_la_fiche_du_client(self):
        notice = self._breach(responsible_id=self.sans_designation.id)
        action = notice.action_open_responsible_record()
        self.assertEqual((action["res_model"], action["res_id"]), ("res.partner", self.sans_designation.id))
        arch = etree.fromstring(self.env["privacy.breach.notice"].with_user(self.manager).get_view(
            self.env.ref("privacy_breach_notice.view_breach_notice_form").id, "form")["arch"])
        bouton = arch.xpath("//button[@name='action_open_responsible_record']")
        self.assertTrue(bouton, "le bouton vers la fiche du client est dans le brouillon")
        alerte = bouton[0].getparent()
        self.assertEqual(alerte.get("invisible"), "state != 'draft' or not responsible_id or officer_email")

    def test_la_fiche_d_un_particulier_montre_ou_designer_l_adresse(self):
        arch = etree.fromstring(self.env["res.partner"].with_user(self.manager).get_view(
            self.env.ref("base.view_partner_form").id, "form")["arch"])
        groupe = arch.xpath("//group[@name='privacy_officer']")
        self.assertTrue(groupe, "le groupe de la désignation a disparu : l'essai ne mesure rien")
        self.assertEqual(groupe[0].get("invisible"), "not is_company and parent_id",
                         "visible sur une organisation et sur un particulier sans fiche mère")
        adresse = groupe[0].xpath(".//field[@name='privacy_officer_email']")
        self.assertTrue(adresse)
        self.assertFalse(adresse[0].get("invisible"), "l'adresse désignée se saisit dans les deux cas")
