"""L'expéditeur apprend que l'entente a été signée.

Le constat : une entente de confidentialité a été signée et l'expéditeur du
transfert, qui suivait les deux enregistrements, n'a rien reçu. La demande de signature est créée par l'usager public (le
visiteur n'a pas de compte), donc `bf.sign.request` ne trouvait aucune personne
interne à aviser ; la note posée au fil du transfert, elle, est une note
interne, qui ne notifie aucun abonné.

Ce pont répond désormais à la question « qui attend cette entente ? ».
"""
import base64
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from .test_nda_gate import _pdf_bytes, _png_b64


@tagged("post_install", "-at_install")
class TestAvisInterneEntente(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        cls.brand.write({
            "allow_open_audience": True,
            "audience_max_default": 50,
            "audience_domains": False,
            "nda_required": False,
            "nda_document": base64.b64encode(_pdf_bytes()),
            "nda_filename": "entente.pdf",
        })
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_ip", "500")
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_sender", "500")
        icp.set_param("bf_securetransfer.require_recipient_otp", "0")
        interne = [(6, 0, [cls.env.ref("base.group_user").id])]
        cls.expediteur = cls.env["res.users"].create({
            "name": "Expéditeur essai", "login": "expediteur.essai@example.test",
            "email": "expediteur.essai@example.test", "groups_id": interne,
        })
        cls.autre = cls.env["res.users"].create({
            "name": "Autre interne essai", "login": "autre.essai@example.test",
            "email": "autre.essai@example.test", "groups_id": interne,
        })

    def _transfert(self, createur=None, sender_email="expediteur.essai@example.test"):
        Transfer = self.env["secure.transfer"]
        if createur is not None:
            Transfer = Transfer.with_user(createur).sudo()
        rec = Transfer.api_create(
            self.brand,
            {"sender_name": "Expéditeur", "sender_email": sender_email,
             "recipient_emails": "", "message": "Contenu confidentiel",
             "retention_days": 7},
            "203.0.113.10", "test/1.0", "fr_CA")
        rec = self.env["secure.transfer"].browse(rec.id)
        rec.write({"audience_mode": "open", "audience_max": 10, "nda_required": True})
        return rec

    def _visiteur_signe(self, transfer):
        """Le visiteur confirme son identité, puis signe l'entente."""
        member = transfer._audience_join("email", "visiteur@example.com")
        transfer._audience_confirm(member)
        request_rec = member._nda_ensure_request()
        avant = self.env["mail.mail"].sudo().search([]).ids
        with patch.object(
                type(self.env["ir.actions.report"]), "_render_qweb_pdf",
                return_value=(_pdf_bytes(), "pdf")):
            request_rec.register_signer_signature(
                request_rec.signer_ids[0], _png_b64(), False, True,
                ip="203.0.113.5", user_agent="qa")
        member._nda_ok()
        apres = self.env["mail.mail"].sudo().search([("id", "not in", avant)])
        return request_rec, apres

    def _avis(self, courriels, adresse):
        return courriels.filtered(lambda m: adresse in (m.email_to or ""))

    # ── le cas d'origine ─────────────────────────────────────────────────────
    def test_l_expediteur_interne_recoit_l_avis(self):
        transfer = self._transfert(createur=self.expediteur)
        request_rec, courriels = self._visiteur_signe(transfer)
        self.assertEqual(request_rec.state, "signed")
        self.assertFalse(
            request_rec._notice_user_reachable(request_rec.create_uid),
            "l'hypothèse du défaut : la demande n'a pas de créateur joignable, "
            "c'est le pont qui désigne qui aviser")
        avis = self._avis(courriels, self.expediteur.email)
        self.assertEqual(len(avis), 1, "un avis à l'expéditeur du transfert")
        self.assertEqual(avis.model, "bf.sign.request")
        self.assertIn(request_rec.name, avis.subject)
        self.assertIn("visiteur@example.com", avis.body_html or "")

    def _audience_avec_entente(self, transfer, adresse="lecteur@example.com"):
        """Une ligne d'audience confirmée et SA demande d'entente."""
        membre = transfer._audience_join("email", adresse)
        transfer._audience_confirm(membre)
        return membre, membre._nda_ensure_request()

    def test_l_avis_nomme_le_transfert_pas_le_visiteur(self):
        transfer = self._transfert(createur=self.expediteur)
        audience, demande = self._audience_avec_entente(transfer)
        self.assertEqual(audience._sign_notice_label(demande), transfer.display_name)
        self.assertNotIn("lecteur@example.com", transfer.display_name)
        # Même garde que `_sign_notice_users` : une demande étrangère ne nomme rien.
        etrangere = self.env["bf.sign.request"].create({
            "document_file": base64.b64encode(_pdf_bytes()),
            "document_filename": "autre.pdf"})
        self.assertEqual(audience._sign_notice_label(etrangere), "")

    def test_le_crochet_ne_repond_que_pour_l_entente_de_sa_ligne(self):
        """Fermé par construction : une demande étrangère ne nomme personne.

        `res_model`/`res_id` sont du texte libre écrit par RPC. Sans cette
        garde, le crochet serait une primitive pour diriger un avis, et ses
        pièces, vers l'expéditeur d'un transfert qu'on a choisi.
        """
        transfer = self._transfert(createur=self.expediteur)
        audience, demande = self._audience_avec_entente(transfer)
        self.assertEqual(audience._sign_notice_users(demande), self.expediteur)
        etrangere = self.env["bf.sign.request"].create({
            "document_file": base64.b64encode(_pdf_bytes()),
            "document_filename": "autre.pdf"})
        self.assertFalse(audience._sign_notice_users(etrangere))
        self.assertFalse(audience._sign_notice_users(self.env["bf.sign.request"]))

    def test_l_avis_porte_le_nom_du_transfert(self):
        transfer = self._transfert(createur=self.expediteur)
        _demande, courriels = self._visiteur_signe(transfer)
        avis = self._avis(courriels, self.expediteur.email)
        self.assertEqual(len(avis), 1)
        self.assertIn(transfer.name, avis.body_html or "")

    def test_sans_createur_joignable_l_adresse_d_expedition_tranche(self):
        """Un transfert créé par `__system__` n'a pas de créateur qui soit quelqu'un."""
        transfer = self._transfert()
        self.assertFalse(
            self.env["bf.sign.request"]._notice_user_reachable(transfer.create_uid),
            "l'hypothèse : le créateur n'est pas une personne joignable")
        audience, demande = self._audience_avec_entente(transfer)
        self.assertEqual(audience._sign_notice_users(demande), self.expediteur)

    def test_un_transfert_sans_expediteur_interne_n_avise_personne(self):
        transfer = self._transfert(sender_email="inconnu@example.com")
        audience, demande = self._audience_avec_entente(transfer)
        self.assertFalse(audience._sign_notice_users(demande))

    def test_l_expediteur_est_prefere_a_l_adresse_d_expedition(self):
        transfer = self._transfert(
            createur=self.expediteur, sender_email="autre.essai@example.test")
        audience, demande = self._audience_avec_entente(transfer)
        self.assertEqual(audience._sign_notice_users(demande), self.expediteur)

    def test_le_titre_de_l_entente_ne_porte_pas_de_tiret_cadratin(self):
        """Ce titre voyage jusqu'à l'objet d'un courriel : le tiret cadratin est
        banni partout (`fr_CA.po`, « NDA: %s »)."""
        transfer = self._transfert(createur=self.expediteur)
        membre = transfer._audience_join("email", "lecteur@example.com")
        transfer._audience_confirm(membre)
        demande = membre.with_context(lang="fr_CA")._nda_ensure_request()
        self.assertIn("Entente de confidentialité", demande.title)
        self.assertNotIn("—", demande.title)
        self.assertNotIn("–", demande.title)

    def test_une_audience_sans_transfert_n_avise_personne(self):
        audience = self.env["secure.transfer.audience"].new({})
        self.assertFalse(audience._sign_notice_users(self.env["bf.sign.request"]))
