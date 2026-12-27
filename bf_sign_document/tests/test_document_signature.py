# -*- coding: utf-8 -*-
"""Le filet du pont : ce qui doit être vrai quel que soit le chemin emprunté.

Les contrôles portent sur des **invariants** (« aucune écriture ne passe une
distribution à accusé reçu sans signature ») plutôt que sur les parcours des
boutons. Un parcours vérifié laisse passer celui qu'on n'a pas pensé à écrire ;
ici le portail, qui n'est même pas une dépendance de ce module.
"""
import base64

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDocumentSignature(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Document = cls.env["project.document"]
        Version = cls.env["project.document.version"]

        cls.type_interne = cls.env["project.document.type"].create({
            "name": "Politique d'essai (interne)",
            "code": "SIGNDOC-INT",
            "is_internal": True,
        })
        cls.employe = cls.env["res.users"].create({
            "name": "Employée d'essai",
            "login": "signdoc.employe",
            "email": "signdoc.employe@nunyabiznu.invalid",
        })
        cls.client_partner = cls.env["res.partner"].create({
            "name": "Client d'essai",
            "is_company": True,
            "email": "signdoc.client@nunyabiznu.invalid",
        })

        cls.document = Document.create({
            "name": "Politique d'essai signature",
            "code": "SIGNDOC-A",
            "type_id": cls.type_interne.id,
        })
        cls.version = Version.create({
            "document_id": cls.document.id,
            "version_number": "1.0",
            "state": "released",
            # The matrix refuses a released version without its release date.
            "release_date": fields.Datetime.now(),
        })
        # Un PDF minimal mais réel : bf_sign refuse tout ce qui ne commence pas
        # par %PDF-, et un faux blob passerait ici pour échouer à l'envoi.
        cls.pdf_bytes = (
            b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]>>endobj\n"
            b"trailer<</Root 1 0 R>>\n%%EOF\n"
        )
        cls.piece = cls.env["ir.attachment"].create({
            "name": "politique-essai.pdf",
            "mimetype": "application/pdf",
            "datas": base64.b64encode(cls.pdf_bytes),
            "res_model": "project.document.version",
            "res_id": cls.version.id,
        })
        cls.version.attachment_id = cls.piece.id

    def _distribution(self, **surcharges):
        vals = {
            "version_id": self.version.id,
            "recipient_type": "employee",
            "user_id": self.employe.id,
            "distribution_method": "email",
        }
        vals.update(surcharges)
        return self.env["project.document.distribution"].create(vals)

    # ── Le verrou ────────────────────────────────────────────────────────────
    def test_accuse_refuse_quand_signature_exigee(self):
        """Le bouton du back-office ne passe pas sans signature."""
        dist = self._distribution(requires_signature=True)
        with self.assertRaises(UserError):
            dist.action_acknowledge()
        self.assertEqual(dist.state, "pending")

    def test_verrou_tient_sur_une_ecriture_directe(self):
        """L'invariant, pas le parcours : write() direct, même refus.

        C'est ce contrôle qui couvre le portail, les tâches planifiées et
        XML-RPC : aucun d'eux ne passe par `action_acknowledge`.
        """
        dist = self._distribution(requires_signature=True)
        with self.assertRaises(UserError):
            dist.write({"state": "acknowledged"})
        self.assertEqual(dist.state, "pending")

    def test_verrou_attrape_la_case_cochee_dans_la_meme_ecriture(self):
        """Cocher « signature requise » et accuser d'un seul write ne passe pas."""
        dist = self._distribution()
        with self.assertRaises(UserError):
            dist.write({"requires_signature": True, "state": "acknowledged"})

    def test_verrou_attrape_l_effacement_de_la_date(self):
        """Effacer la date et accuser du même geste ne passe pas non plus.

        Ce qu'il faut peser n'est pas l'état en base mais l'état après
        l'écriture : un verrou qui lit la date déjà stockée laisserait passer
        celle-ci.
        """
        dist = self._distribution(requires_signature=True)
        dist.signature_date = "2026-08-27 12:00:00"
        with self.assertRaises(UserError):
            dist.write({"signature_date": False, "state": "acknowledged"})

    def test_accuse_libre_sans_exigence_de_signature(self):
        """Rien ne change pour une distribution qui n'exige pas de signature."""
        dist = self._distribution()
        dist.action_acknowledge()
        self.assertEqual(dist.state, "acknowledged")
        self.assertTrue(dist.acknowledged_date)

    def test_signature_manuscrite_rouvre_l_accuse(self):
        """Une date de signature inscrite à la main suffit au verrou.

        L'aide du champ d'origine dit « électronique ou manuscrite ». Exiger
        bf_sign fermerait le chemin papier, qui existe.
        """
        dist = self._distribution(requires_signature=True)
        dist.signature_date = "2026-08-27 12:00:00"
        dist.action_acknowledge()
        self.assertEqual(dist.state, "acknowledged")

    def test_remise_en_attente_referme_le_verrou(self):
        """`action_set_pending` efface la date : le verrou redevient actif."""
        dist = self._distribution(requires_signature=True)
        dist.signature_date = "2026-08-27 12:00:00"
        dist.action_acknowledge()
        dist.action_set_pending()
        self.assertFalse(dist.signature_date)
        with self.assertRaises(UserError):
            dist.action_acknowledge()

    def test_portail_ne_contourne_pas(self):
        """Le portail rend False plutôt que d'accuser réception."""
        dist = self._distribution(requires_signature=True)
        self.assertFalse(dist._portal_acknowledge())
        self.assertEqual(dist.state, "pending")

    def test_portail_passe_encore_quand_rien_n_est_exige(self):
        """Et la surcharge n'avale pas le portail : le super() se chaîne bien.

        Sans ce contrôle, une surcharge qui rendrait toujours False passerait
        pour un verrou correct tout en cassant l'accusé de réception au portail
        pour tout le monde. Il vaut aussi contrôle d'ordre de résolution : si
        le portail gagnait le MRO, `super()` ne trouverait pas sa
        méthode et le test tomberait.
        """
        dist = self._distribution()
        # The portal's acknowledgement comes from an optional portal module
        # this one deliberately does not require: without it there is no
        # parent to chain to, and the override rightly answers False.
        ici = "odoo.addons.bf_sign_document.models.document_distribution"
        if not any("_portal_acknowledge" in vars(classe) and classe.__module__ != ici
                   for classe in type(dist).__mro__):
            self.skipTest("no acknowledgment portal installed")
        self.assertTrue(dist._portal_acknowledge())
        self.assertEqual(dist.state, "acknowledged")

    # ── Ce qui se fait signer ────────────────────────────────────────────────
    def test_document_signe_est_la_piece_jointe_de_la_version(self):
        dist = self._distribution()
        self.assertEqual(
            base64.b64decode(dist._sign_document_file()), self.pdf_bytes)

    def test_docx_n_est_pas_pris_pour_un_pdf(self):
        """Une pièce jointe non-PDF est écartée, avec une phrase utile.

        bf_sign refuse tout ce qui ne commence pas par %PDF- au moment de
        l'envoi ; sans ce tri, l'échec arriverait après la création de la
        demande, avec un message qui parle d'octets.
        """
        docx = self.env["ir.attachment"].create({
            "name": "politique-essai.docx",
            "mimetype": "application/vnd.openxmlformats-officedocument"
                        ".wordprocessingml.document",
            "datas": base64.b64encode(b"PK\x03\x04 pas un PDF"),
        })
        self.version.attachment_id = docx.id
        self.version.attachment_ids = [(6, 0, [])]
        dist = self._distribution()
        self.assertFalse(dist._sign_document_file())
        with self.assertRaises(UserError):
            dist.action_send_for_signature()
        self.version.attachment_id = self.piece.id

    def test_corps_interne_prime_sur_la_piece_jointe(self):
        """Le chemin principal des P&P Blue Fox : corps rédigé dans Odoo.

        Le PDF est rendu par le même rapport que sert le portail, donc le
        destinataire signe ce qu'il a lu. Le contrôle porte sur le rendu réel :
        un test qui se contenterait de vérifier que la méthode ne rend pas None
        laisserait passer un rapport branché sur le mauvais modèle, exactement
        le défaut qui a cassé la signature des consentements.
        """
        self.document.body_source = "internal"
        self.env["project.document.section"].create({
            "document_id": self.document.id,
            "name": "Objet",
            "code": "OBJET",
            "sequence": 10,
            "content": "<p>Le corps de la politique d'essai.</p>",
        })
        dist = self._distribution()
        # ⚠️ Sous `--test-enable`, `_render_qweb_pdf` rend du HTML et saute
        # wkhtmltopdf : sans `force_report_rendering`, ce contrôle passerait sur
        # une sortie qui n'est pas un PDF, donc sans rien prouver de ce que
        # bf_sign recevra en production (il refuse tout ce qui ne commence pas
        # par %PDF-).
        rendu = dist.with_context(
            force_report_rendering=True)._sign_document_file()
        octets = base64.b64decode(rendu)
        self.assertTrue(octets.startswith(b"%PDF-"))
        self.assertNotEqual(octets, self.pdf_bytes)
        self.document.body_source = "external"

    def test_nom_de_fichier_porte_le_code_et_la_version(self):
        dist = self._distribution()
        self.assertEqual(dist._sign_document_filename(), "SIGNDOC-A - v1.0.pdf")

    # ── Signataires ──────────────────────────────────────────────────────────
    def test_signataire_employe(self):
        dist = self._distribution()
        signataires = dist._sign_default_signers()
        self.assertEqual(len(signataires), 1)
        self.assertEqual(signataires[0]["partner_id"], self.employe.partner_id.id)
        self.assertEqual(signataires[0]["email"], "signdoc.employe@nunyabiznu.invalid")

    def test_signataire_client(self):
        dist = self._distribution(
            recipient_type="partner", user_id=False,
            partner_id=self.client_partner.id)
        signataires = dist._sign_default_signers()
        self.assertEqual(signataires[0]["partner_id"], self.client_partner.id)

    # ── Garde d'envoi ────────────────────────────────────────────────────────
    def test_version_non_approuvee_ne_part_pas(self):
        brouillon = self.env["project.document.version"].create({
            "document_id": self.document.id,
            "version_number": "2.0",
            "state": "draft",
            "attachment_id": self.piece.id,
        })
        dist = self._distribution(version_id=brouillon.id)
        with self.assertRaises(UserError):
            dist.action_send_for_signature()

    def test_distribution_rappelee_ne_part_pas(self):
        dist = self._distribution()
        dist.action_recall()
        with self.assertRaises(UserError):
            dist.action_send_for_signature()

    def test_envoi_cree_la_demande_et_coche_l_exigence(self):
        dist = self._distribution()
        action = dist.action_send_for_signature()
        demande = self.env["bf.sign.request"].browse(action["res_id"])
        self.assertEqual(demande.res_model, "project.document.distribution")
        self.assertEqual(demande.res_id, dist.id)
        self.assertEqual(base64.b64decode(demande.document_file), self.pdf_bytes)
        self.assertEqual(len(demande.signer_ids), 1)
        self.assertTrue(dist.requires_signature)
        self.assertEqual(dist.sign_request_count, 1)

    # ── Retours de bf_sign ───────────────────────────────────────────────────
    def test_signature_vaut_accuse_de_reception(self):
        dist = self._distribution()
        action = dist.action_send_for_signature()
        demande = self.env["bf.sign.request"].browse(action["res_id"])
        demande.signed_on = "2026-08-27 15:30:00"

        dist._sign_on_signed(demande)

        self.assertEqual(dist.state, "acknowledged")
        self.assertEqual(str(dist.signature_date), "2026-08-27 15:30:00")
        self.assertEqual(str(dist.acknowledged_date), "2026-08-27 15:30:00")
        self.assertEqual(dist.acknowledged_by_user_id, self.employe)

    def test_refus_ne_deplace_pas_l_etat(self):
        dist = self._distribution()
        action = dist.action_send_for_signature()
        demande = self.env["bf.sign.request"].browse(action["res_id"])
        avant = len(dist.message_ids)

        dist._sign_on_refused(demande, demande.signer_ids[0], reason="Pas d'accord")

        self.assertEqual(dist.state, "pending")
        self.assertFalse(dist.signature_date)
        self.assertGreater(len(dist.message_ids), avant)
