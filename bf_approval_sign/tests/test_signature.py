"""L'invité externe répond en signant le document (bf_sign)."""
import base64
import io
from contextlib import contextmanager
from unittest.mock import patch

from odoo import SUPERUSER_ID
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.bf_approval.tests.test_lien import _Commun


def _pdf():
    from reportlab.pdfgen import canvas
    tampon = io.BytesIO()
    toile = canvas.Canvas(tampon)
    toile.drawString(72, 720, "Proces-verbal de decembre")
    toile.showPage()
    toile.save()
    return base64.b64encode(tampon.getvalue())


def _png():
    from PIL import Image, ImageDraw
    tampon = io.BytesIO()
    image = Image.new("RGBA", (200, 80), (255, 255, 255, 0))
    ImageDraw.Draw(image).line((10, 60, 190, 20), fill=(0, 0, 0, 255),
                               width=3)
    image.save(tampon, format="PNG")
    return base64.b64encode(tampon.getvalue()).decode()


class _CommunSignature(_Commun):
    @classmethod
    def _preparer_signature(cls):
        cls._preparer()
        cls.pdf = _pdf()
        cls.gestionnaire = new_test_user(
            cls.env, "sig_gestionnaire", name="Gerard Gestionnaire",
            groups="base.group_user,base.group_partner_manager,"
                   "bf_sign.group_sign_manager")
        # Le certificat se rend par wkhtmltopdf : on le remplace par le PDF.
        Rapport = type(cls.env["ir.actions.report"])
        cls.startClassPatcher(patch.object(
            Rapport, "_render_qweb_pdf",
            return_value=(base64.b64decode(cls.pdf), "pdf")))

    def _demande_signee(self, lignes=None, **vals):
        return self._demande(lignes=lignes, method="sign",
                             document_file=self.pdf,
                             document_filename="pv.pdf", **vals)

    @staticmethod
    def _signature(ligne):
        return ligne.sudo().sign_request_id

    def _signer(self, ligne):
        signature = self._signature(ligne)
        signature.register_signer_signature(
            signature.signer_ids, _png(), None, True, ip="1.2.3.4",
            user_agent="essai")
        return signature

    def _refuser(self, ligne, motif=None):
        signature = self._signature(ligne)
        signature.register_signer_refusal(signature.signer_ids, motif,
                                          ip="1.2.3.4")
        return signature


@tagged("post_install", "-at_install")
class TestSignature(_CommunSignature, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._preparer_signature()

    def setUp(self):
        super().setUp()
        self._retenir_les_envois()
        # La base d'essai a déjà des courriels : on ne lit que les nôtres.
        self.premier_courriel = self.env["mail.mail"].sudo().search(
            [], order="id desc", limit=1).id

    def _liens_d_approbation(self):
        return self.env["mail.mail"].sudo().search([
            ("id", ">", self.premier_courriel),
            ("body_html", "ilike", "/approbation/")])

    @contextmanager
    def refuse(self, classe, motif=None):
        with self.assertRaises(classe) as ctx:
            yield ctx
        if motif:
            self.assertIn(motif, str(ctx.exception))

    # ------------------------------------------------------------ l'envoi
    def test_une_signature_par_externe_creee_par_le_systeme(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_sign.append_certificate", "False")
        demande = self._demande_signee(lignes=[
            (self.invitee, True), (self.autre, True),
            (self.anne.partner_id, True)], require_code=True)
        ines = self._ligne_de(demande, self.invitee)
        omar = self._ligne_de(demande, self.autre)
        anne = self._ligne_de(demande, self.anne.partner_id)
        for ligne in (ines, omar):
            signature = self._signature(ligne)
            self.assertEqual(signature.state, "sent")
            self.assertEqual(signature.create_uid.id, SUPERUSER_ID)
            self.assertEqual(signature.signer_ids.partner_id, ligne.partner_id)
            self.assertEqual(signature.signer_ids.email, ligne.invited_email)
            self.assertEqual(signature.res_model, "bf.approval.request")
            self.assertEqual(signature.res_id, demande.id)
            self.assertTrue(signature.require_signer_otp)
            self.assertTrue(signature.append_certificate)
            self.assertEqual(signature.hash_original, demande.document_sha256)
            self.assertEqual(ligne.sign_state, "sent")
        self.assertNotEqual(self._signature(ines), self._signature(omar))
        # La collègue a son activité, pas de signature; aucun lien de la page
        # d'approbation ne part.
        self.assertFalse(self._signature(anne))
        self.assertTrue(anne.activity_id)
        self.assertFalse(self._liens_d_approbation())
        # Le demandeur, simple employé, ne lit pas la demande de signature.
        with self.refuse(AccessError):
            self._signature(ines).with_user(self.demandeur).check_access("read")

    def test_sans_pdf_refuse(self):
        with self.refuse(UserError, "attach the PDF"):
            self._demande(method="sign")
        with self.refuse(UserError):
            self._demande(method="sign",
                          document_file=base64.b64encode(b"pas un pdf"),
                          document_filename="x.pdf")

    def test_le_geste_se_fige_a_l_envoi(self):
        demande = self._demande_signee()
        with self.refuse(UserError):
            demande.with_user(self.demandeur).method = "click"

    def test_la_signature_ne_s_ecrit_pas_a_la_main(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        autre = self.env["bf.sign.request"].sudo().create({
            "document_file": self.pdf, "document_filename": "x.pdf"})
        # Même un demandeur gestionnaire de Sign (le champ lui est lisible).
        self.demandeur.groups_id += self.env.ref(
            "bf_sign.group_sign_manager")
        with self.refuse(AccessError, "set by the request itself"):
            ligne.with_user(self.demandeur).write(
                {"sign_request_id": autre.id})

    # --------------------------------------------------------- la réponse
    def test_signer_approuve_la_ligne(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        signature = self._signer(ligne)
        self.assertEqual(signature.state, "signed")
        self.assertEqual(ligne.decision, "approved")
        self.assertEqual(ligne.answered_through, "signature")
        self.assertEqual(demande.state, "approved")
        corps = "".join(demande.message_ids.mapped("body"))
        self.assertIn("approved by signing %s" % signature.name, corps)
        self.assertIn(signature.hash_signed, corps)
        # Ni PDF signé ni certificat (adresse et IP de l'invitée) au fil de la
        # demande d'approbation : ils restent dans Sign.
        self.assertFalse(demande.message_ids.attachment_ids)
        self.assertFalse(self.env["ir.attachment"].sudo().search([
            ("res_model", "=", "bf.approval.request"),
            ("res_id", "=", demande.id), ("mimetype", "=", "application/pdf"),
            ("id", "!=", demande.sudo().document_file_attachment_id.id
             if "document_file_attachment_id" in demande._fields else 0),
            ("name", "ilike", "SIGN-")]))

    def test_refuser_de_signer_isole_a_la_ligne(self):
        demande = self._demande_signee(lignes=[(self.invitee, True),
                                               (self.autre, True)])
        ines = self._ligne_de(demande, self.invitee)
        omar = self._ligne_de(demande, self.autre)
        self._refuser(ines, "La date est fausse")
        self.assertEqual(ines.decision, "changes")
        self.assertEqual(ines.comment, "La date est fausse")
        # Le tour continue : Omar peut toujours signer.
        self.assertEqual(demande.state, "in_progress")
        self.assertEqual(self._signature(omar).state, "sent")
        self._signer(omar)
        self.assertEqual(omar.decision, "approved")
        self.assertEqual(demande.state, "changes_requested")

    def test_refus_sans_motif_garde_une_raison(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        self._refuser(ligne)
        self.assertEqual(ligne.decision, "changes")
        self.assertIn("without giving a reason", ligne.comment)

    # ----------------------------------------------------------- les gardes
    def test_signature_trafiquee_ne_compte_pas(self):
        """Un gestionnaire de Sign change l'adresse du signataire : la
        signature n'est pas la réponse de l'invitée."""
        demande = self._demande_signee()
        ligne = demande.line_ids
        signature = self._signature(ligne)
        signature.with_user(self.gestionnaire).action_reset_to_draft()
        signature.signer_ids.with_user(self.gestionnaire).email = \
            "gerard@example.com"
        signature.with_user(self.gestionnaire).action_send()
        self._signer(ligne)
        self.assertEqual(signature.state, "signed")
        self.assertEqual(ligne.decision, "pending")
        self.assertIn("is not counted as an answer",
                      "".join(demande.message_ids.mapped("body")))

    def test_signataire_ajoute_ne_compte_pas(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        signature = self._signature(ligne)
        signature.with_user(self.gestionnaire).action_reset_to_draft()
        signature.with_user(self.gestionnaire).write({"signer_ids": [(0, 0, {
            "name": "Gerard", "email": "gerard@example.com"})]})
        signature.with_user(self.gestionnaire).action_send()
        for signataire in signature.signer_ids:
            signature.register_signer_signature(signataire, _png(), None,
                                                True)
        self.assertEqual(ligne.decision, "pending")
        self.assertIn("the signers are no longer the approver alone",
                      "".join(demande.message_ids.mapped("body")))

    def test_document_remplace_ne_compte_pas(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        signature = self._signature(ligne)
        # Le fichier et son empreinte remplacés ensemble : Sign n'y voit
        # rien, la demande d'approbation si.
        autre = base64.b64encode(base64.b64decode(_pdf()) + b"\n%autre")
        signature.sudo().write({"document_file": autre})
        signature.sudo().hash_original = signature._sha256_hex(
            base64.b64decode(autre))
        self._signer(ligne)
        self.assertEqual(ligne.decision, "pending")

    def test_demande_forgee_ne_compte_pas(self):
        """Le demandeur (usager de Sign, il peut écrire la demande
        d'approbation : Sign appelle donc le crochet) crée à la main une
        demande de signature vers elle, au nom de l'invitée, sur le même
        document. Elle n'est pas celle de la ligne : elle ne compte pas."""
        demande = self._demande_signee()
        ligne = demande.line_ids
        self.demandeur.groups_id += self.env.ref("bf_sign.group_sign_user")
        avant = len(demande.message_ids)
        forgee = self.env["bf.sign.request"].with_user(
            self.demandeur).create_from_record(
            demande, document_file=self.pdf, document_filename="pv.pdf",
            signers=[{"name": "Ines", "email": "ines@example.org",
                      "partner_id": self.invitee.id}], send=True)
        # Le parcours public signe en sudo.
        forgee = forgee.sudo()
        forgee.register_signer_signature(forgee.signer_ids, _png(), None,
                                         True)
        self.assertEqual(ligne.decision, "pending")
        # Dit au fil, et sans y déposer son PDF « signé ».
        self.assertIn("is not the signature request sent to one of the "
                      "approvers", "".join(demande.message_ids.mapped("body")))
        self.assertGreater(len(demande.message_ids), avant)
        self.assertFalse(demande.message_ids.attachment_ids)

    def test_lien_revele_ne_compte_pas(self):
        """Un gestionnaire de Sign qui révèle le lien et signe : la piste le
        dit, la signature ne compte pas."""
        demande = self._demande_signee()
        ligne = demande.line_ids
        signature = self._signature(ligne)
        self.env["bf.sign.log"].sudo()._append(
            signature, "link_revealed", actor="Gerard Gestionnaire")
        self._signer(ligne)
        self.assertEqual(ligne.decision, "pending")
        self.assertIn("its link revealed",
                      "".join(demande.message_ids.mapped("body")))

    def test_code_exige_doit_avoir_servi(self):
        demande = self._demande_signee(require_code=True)
        ligne = demande.line_ids
        self._signer(ligne)
        self.assertEqual(ligne.decision, "pending")
        self.assertIn("the code emailed to the approver was not used",
                      "".join(demande.message_ids.mapped("body")))
        # Avec le code vérifié, la signature compte.
        demande2 = self._demande_signee(lignes=[(self.autre, True)],
                                        require_code=True)
        ligne2 = demande2.line_ids
        self._signature(ligne2).signer_ids.sudo().otp_verified = True
        self._signer(ligne2)
        self.assertEqual(ligne2.decision, "approved")

    def test_code_retire_dans_sign_ne_compte_pas(self):
        demande = self._demande_signee(require_code=True)
        ligne = demande.line_ids
        signature = self._signature(ligne)
        signature.sudo().require_signer_otp = False
        self._signer(ligne)
        self.assertEqual(ligne.decision, "pending")

    def test_signature_sur_une_demande_close_ne_compte_pas(self):
        """Une signature qui arrive quand la demande n'attend plus rien (son
        annulation n'a pas pu tomber) : consignée, pas comptée."""
        demande = self._demande_signee()
        ligne = demande.line_ids
        signature = self._signature(ligne)
        demande.sudo().state = "cancelled"
        demande.sudo()._sign_on_signed(signature)
        self.assertEqual(ligne.decision, "pending")
        self.assertIn("no longer waits for this answer",
                      "".join(demande.message_ids.mapped("body")))

    def test_sans_pdf_meme_sans_externe(self):
        with self.refuse(UserError, "attach the PDF"):
            self._demande(lignes=[(self.anne.partner_id, True)], method="sign")

    # ---------------------------------------------- rattrapage et suivi
    def test_crochet_manque_rattrape_par_le_cron(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        Demande = type(self.env["bf.approval.request"])
        with patch.object(Demande, "_sign_on_signed",
                          side_effect=Exception("could not serialize")):
            signature = self._signer(ligne)
        self.assertEqual(signature.state, "signed")
        self.assertEqual(ligne.decision, "pending")
        self.env["bf.approval.line"]._cron_suivre_signatures()
        self.assertEqual(ligne.decision, "approved")
        self.assertEqual(demande.state, "approved")

    def test_refus_manque_rattrape_avec_son_motif(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        Demande = type(self.env["bf.approval.request"])
        with patch.object(Demande, "_sign_on_refused",
                          side_effect=Exception("could not serialize")):
            self._refuser(ligne, "La page 2 manque")
        self.assertEqual(ligne.decision, "pending")
        ligne.with_user(self.demandeur).action_resend_link()
        self.assertEqual(ligne.decision, "changes")
        self.assertIn("La page 2 manque", ligne.comment)

    def test_signature_expiree_avise_le_demandeur_une_fois(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        signature = self._signature(ligne)
        signature.sudo().state = "expired"
        Ligne = self.env["bf.approval.line"]
        Ligne._cron_suivre_signatures()
        corps = "".join(demande.message_ids.mapped("body"))
        self.assertIn("without an answer", corps)
        activite = demande.activity_ids.filtered(
            lambda a: a.user_id == self.demandeur)
        self.assertEqual(len(activite), 1)
        Ligne._cron_suivre_signatures()
        self.assertEqual(len(demande.activity_ids.filtered(
            lambda a: a.user_id == self.demandeur)), 1)
        self.assertEqual(
            "".join(demande.message_ids.mapped("body")).count(
                "without an answer"), 1)
        # Renvoyer refait une demande de signature.
        ligne.with_user(self.demandeur).action_resend_link()
        self.assertNotEqual(self._signature(ligne), signature)
        self.assertEqual(self._signature(ligne).state, "sent")
        self.assertFalse(ligne.sudo().sign_stalled_on)

    def test_reecrire_la_meme_personne_n_annule_rien(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        signature = self._signature(ligne)
        ligne.with_user(self.demandeur).write(
            {"partner_id": self.invitee.id})
        self.assertEqual(signature.state, "sent")
        self.assertEqual(self._signature(ligne), signature)

    def test_renvoi_groupe_refuse_avant_tout_envoi(self):
        demande = self._demande_signee(lignes=[(self.invitee, True),
                                               (self.autre, True)])
        ines = self._ligne_de(demande, self.invitee)
        omar = self._ligne_de(demande, self.autre)
        omar.with_user(self.demandeur).action_resend_link()
        # Les courriels qui partent vraiment : le rollback de assertRaises
        # efface les compteurs, pas un courriel parti.
        partis = []
        self.patch(type(self.env["mail.mail"]), "send",
                   lambda courriels, *a, **kw: partis.extend(
                       courriels.mapped("email_to")) or True)
        with self.refuse(UserError):
            demande.line_ids.sorted(lambda l: l != ines).with_user(
                self.demandeur).action_resend_link()
        self.assertFalse([a for a in partis if "ines@" in (a or "")], partis)

    # ----------------------------------------------- ce qui annule la signature
    def test_annuler_la_demande_annule_les_signatures(self):
        demande = self._demande_signee()
        signature = self._signature(demande.line_ids)
        demande.with_user(self.demandeur).action_cancel()
        self.assertEqual(signature.state, "cancelled")

    def test_conclue_annule_les_signatures_facultatives(self):
        demande = self._demande_signee(lignes=[(self.invitee, True),
                                               (self.autre, False)])
        omar = self._ligne_de(demande, self.autre)
        self._signer(self._ligne_de(demande, self.invitee))
        self.assertEqual(demande.state, "approved")
        self.assertEqual(self._signature(omar).state, "cancelled")
        self.assertEqual(omar.decision, "pending")

    def test_remplacer_la_personne_annule_sa_signature(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        ancienne = self._signature(ligne)
        ligne.with_user(self.demandeur).partner_id = self.autre
        self.assertEqual(ancienne.state, "cancelled")
        nouvelle = self._signature(ligne)
        self.assertTrue(nouvelle)
        self.assertEqual(nouvelle.signer_ids.partner_id, self.autre)
        # Remplacée par une collègue : plus de signature du tout.
        ligne.with_user(self.demandeur).partner_id = self.anne.partner_id
        self.assertEqual(nouvelle.state, "cancelled")
        self.assertFalse(self._signature(ligne))

    def test_retirer_l_approbateur_annule_sa_signature(self):
        demande = self._demande_signee(lignes=[(self.invitee, True),
                                               (self.autre, True)])
        omar = self._ligne_de(demande, self.autre)
        signature = self._signature(omar)
        omar.with_user(self.demandeur).unlink()
        self.assertEqual(signature.state, "cancelled")

    # ------------------------------------------------- relances et renvoi
    def test_pas_de_relance_par_le_lien(self):
        from datetime import timedelta
        from odoo import fields
        demande = self._demande_signee()
        ligne = demande.line_ids
        ligne.sudo().invited_on = fields.Datetime.now() - timedelta(days=10)
        self.env["bf.approval.line"]._cron_relancer()
        self.assertEqual(ligne.reminder_count, 0)
        self.assertFalse(self._liens_d_approbation())

    def test_renvoyer_relance_la_signature(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        signature = self._signature(ligne)
        ligne.with_user(self.demandeur).action_resend_link()
        self.assertEqual(self._signature(ligne), signature)
        self.assertEqual(signature.signer_ids.reminder_count, 1)
        self.assertIn("again to Ines Invitee",
                      "".join(demande.message_ids.mapped("body")))
        # Une heure de garde, celle de Sign.
        with self.refuse(UserError):
            ligne.with_user(self.demandeur).action_resend_link()

    def test_renvoyer_a_une_adresse_corrigee_refait_la_signature(self):
        demande = self._demande_signee()
        ligne = demande.line_ids
        ancienne = self._signature(ligne)
        self.invitee.email = "ines.corrigee@example.org"
        # Une adresse changée : un gestionnaire des approbations seulement.
        with self.refuse(AccessError):
            ligne.with_user(self.demandeur).action_resend_link()
        self.demandeur.groups_id += self.env.ref(
            "bf_approval.group_bf_approval_manager")
        ligne.with_user(self.demandeur).action_resend_link()
        self.assertEqual(ancienne.state, "cancelled")
        nouvelle = self._signature(ligne)
        self.assertNotEqual(nouvelle, ancienne)
        self.assertEqual(nouvelle.signer_ids.email,
                         "ines.corrigee@example.org")
        self.assertEqual(ligne.invited_email, "ines.corrigee@example.org")
        self.assertEqual(ligne.decision, "pending")


@tagged("post_install", "-at_install")
class TestSignaturePage(_CommunSignature, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._preparer_signature()

    def test_le_lien_d_approbation_ne_sert_pas_une_ligne_a_signer(self):
        self.patch(type(self.env["mail.mail"]), "send",
                   lambda courriels, *a, **kw: True)
        demande = self._demande_signee()
        ligne = demande.line_ids.sudo()
        reponse = self.url_open(
            f"/approbation/{ligne.id}/{ligne.access_token}",
            allow_redirects=False)
        self.assertEqual(reponse.status_code, 404)
