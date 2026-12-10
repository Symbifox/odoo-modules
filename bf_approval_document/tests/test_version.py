"""La version de document attend sa demande d'approbation."""
import base64
from contextlib import contextmanager

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

GESTION = "base.group_user,project_knowledge_matrix.group_document_manager"

from odoo.addons.bf_approval.tests.test_lien import _Commun

USAGER = "base.group_user,project_knowledge_matrix.group_document_user"


@tagged("post_install", "-at_install")
class TestVersion(_Commun, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._preparer()
        cls.responsable = new_test_user(
            cls.env, "doc_responsable", name="Rita Responsable",
            groups=USAGER, email="rita@example.com", lang="en_US")
        cls.tremblay = new_test_user(
            cls.env, "doc_theo", name="Theo Exemple", groups=USAGER,
            email="theo@example.com", lang="en_US")
        cls.couture = new_test_user(
            cls.env, "doc_couture", name="Cleo Couture", groups=USAGER,
            email="cleo@example.com", lang="en_US")
        projet = cls.env["project.project"].create({"name": "Essai approbation"})
        projet.message_subscribe(partner_ids=(
            cls.responsable | cls.tremblay | cls.couture).partner_id.ids)
        matrice = cls.env["project.knowledge.matrix"].create({
            "name": "Matrice d'essai approbation", "project_id": projet.id})
        type_doc = cls.env["project.document.type"].create({
            "name": "Politique", "code": "P-APR-ESSAI"})
        cls.doc = cls.env["project.document"].create({
            "name": "Politique d'essai", "code": "POL-APR-ESSAI",
            "matrix_id": matrice.id, "type_id": type_doc.id,
            "project_id": projet.id, "owner_id": cls.responsable.id})

    def setUp(self):
        super().setUp()
        self._retenir_les_envois()
        self.version = self.env["project.document.version"].create({
            "document_id": self.doc.id, "version_number": "3.0"})
        self.fichier = self.env["ir.attachment"].create({
            "name": "politique-3.0.pdf", "raw": b"%PDF-1.4 version 3.0",
            "res_model": "project.document.version",
            "res_id": self.version.id})
        self.version.attachment_id = self.fichier
        self.V = self.version.with_user(self.responsable)

    @contextmanager
    def refuse(self, classe, motif=None):
        with self.assertRaises(UserError) as prise:
            yield
        self.assertIs(type(prise.exception), classe, str(prise.exception))
        if motif:
            self.assertIn(motif, str(prise.exception))

    def _preparer_demande(self, personnes=None, fichier=True):
        action = self.V._approval_preparer(
            personnes or [(self.invitee, True)],
            *((self.fichier.raw, self.fichier.name) if fichier else ()))
        return self.env["bf.approval.request"].browse(action["res_id"])

    def _envoyee(self, **kw):
        demande = self._preparer_demande(**kw)
        demande.with_user(self.responsable).action_send()
        return demande

    def _repondre(self, demande, decision="approved", motif=None):
        demande.line_ids.sudo()._repondre(decision, motif, par_lien=True)

    # ------------------------------------------------------------ préparer
    def test_preparer_reprend_les_approbateurs_et_le_fichier(self):
        Ligne = self.env["project.document.approver"]
        # Créées dans le désordre : l'ordre de la version fait foi.
        Ligne.create({"version_id": self.version.id, "sequence": 1,
                      "user_id": self.tremblay.id, "requis": True})
        Ligne.create({"version_id": self.version.id, "sequence": 0,
                      "user_id": self.couture.id, "requis": False})
        action = self.V.action_request_approval()
        demande = self.env["bf.approval.request"].browse(action["res_id"])
        self.assertEqual(demande.state, "draft")
        self.assertEqual((demande.res_model, demande.res_id),
                         ("project.document.version", self.version.id))
        self.assertEqual(demande.requester_id, self.responsable)
        lignes = demande.line_ids.sorted("sequence")
        self.assertEqual([l.partner_id for l in lignes],
                         [self.couture.partner_id, self.tremblay.partner_id])
        self.assertEqual(lignes.mapped("required"), [False, True])
        self.assertEqual(base64.b64decode(demande.document_file),
                         self.fichier.raw)
        self.assertEqual(demande.document_filename, "politique-3.0.pdf")
        self.assertTrue(demande.counts_for_lock)
        # Un deuxième clic rouvre le même brouillon.
        self.assertEqual(self.V.action_request_approval()["res_id"],
                         demande.id)

    def test_preparer_sans_fichier(self):
        self.version.attachment_id = False
        demande = self.env["bf.approval.request"].browse(
            self.V.action_request_approval()["res_id"])
        self.assertFalse(demande.document_file)
        self.assertFalse(demande.line_ids)

    def test_preparer_exige_de_lire_le_fichier(self):
        # Sans fiche, une pièce jointe n'est lisible que par qui l'a créée.
        prive = self.env["ir.attachment"].with_user(self.tremblay).create({
            "name": "prive.pdf", "raw": b"%PDF prive"})
        self.version.attachment_id = prive
        with self.refuse(AccessError):
            self.V.action_request_approval()
        self.assertFalse(self.env["bf.approval.request"].search([
            ("res_model", "=", "project.document.version"),
            ("res_id", "=", self.version.id)]))

    # ------------------------------------------------------------ le verrou
    def test_sans_demande_rien_ne_change(self):
        self.V.action_release()
        self.assertEqual(self.version.state, "released")

    def test_demande_en_cours_bloque_approuver_et_publier(self):
        demande = self._envoyee()
        with self.refuse(UserError, "Approve this version: refused"):
            self.V.action_approve()
        with self.refuse(UserError, "Publish this version: refused"):
            self.V.action_release()
        self.assertEqual(self.version.state, "draft")
        self.assertEqual(self.version.approval_state, "in_progress")
        with self.refuse(UserError, demande.reference):
            self.V.action_release()

    def test_brouillon_bloque_aussi(self):
        self._preparer_demande()
        with self.refuse(UserError, "is not complete"):
            self.V.action_release()

    def test_approuvee_debloque(self):
        demande = self._envoyee()
        self._repondre(demande)
        self.assertEqual(demande.state, "approved")
        self.assertEqual(self.version.approval_state, "approved")
        self.V.action_release()
        self.assertEqual(self.version.state, "released")

    def test_correction_demandee_bloque(self):
        demande = self._envoyee()
        self._repondre(demande, "changes", "Section 4 incomplete")
        with self.refuse(UserError, "requested changes"):
            self.V.action_release()

    def test_fichier_change_apres_approbation_bloque(self):
        demande = self._envoyee()
        self._repondre(demande)
        nouveau = self.env["ir.attachment"].create({
            "name": "politique-3.0-b.pdf", "raw": b"%PDF-1.4 autre texte",
            "res_model": "project.document.version",
            "res_id": self.version.id})
        self.version.attachment_id = nouveau
        with self.refuse(UserError, "was not given on what this version"):
            self.V.action_approve()
        with self.refuse(UserError, demande.reference):
            self.V.action_release()
        # Même fichier, contenu réécrit : refusé aussi.
        self.version.attachment_id = self.fichier
        self.fichier.raw = b"%PDF-1.4 version 3.0 retouchee"
        with self.refuse(UserError, "was not given on what this version"):
            self.V.action_release()
        # « Demander une approbation » repart du fichier actuel et débloque.
        suivante = self.env["bf.approval.request"].browse(
            self.V.action_request_approval()["res_id"])
        self.assertNotEqual(suivante, demande)
        self.assertEqual(base64.b64decode(suivante.document_file),
                         self.fichier.raw)
        # Les personnes du tour précédent sont reprises, et c'en est la suite.
        self.assertEqual(suivante.line_ids.partner_id, self.invitee)
        self.assertEqual(suivante.previous_id, demande)
        suivante.with_user(self.responsable).action_send()
        self._repondre(suivante)
        self.V.action_release()
        self.assertEqual(self.version.state, "released")

    def test_approuvee_sans_fichier_ne_vaut_pas_pour_un_fichier(self):
        demande = self._envoyee(fichier=False)
        self._repondre(demande)
        self.assertEqual(demande.state, "approved")
        with self.refuse(UserError, "was not given on what this version"):
            self.V.action_release()

    def test_version_sans_fichier_approuvee_sans_fichier(self):
        self.version.attachment_id = False
        demande = self._envoyee(fichier=False)
        self._repondre(demande)
        self.V.action_release()
        self.assertEqual(self.version.state, "released")

    def test_les_deux_verrous_tiennent(self):
        """Le tour de table interne de bf_document_approval garde son
        verrou : une demande approuvée ne le remplace pas."""
        self.env["project.document.approver"].create({
            "version_id": self.version.id, "user_id": self.tremblay.id})
        demande = self._envoyee()
        self._repondre(demande)
        with self.refuse(UserError, "Theo Exemple"):
            self.V.action_release()

    # ------------------------------------------- gestes de contournement
    def test_ecriture_directe_ne_contourne_pas_le_verrou(self):
        """`write({'state': ...})` passe par le verrou, comme les
        boutons."""
        self._envoyee()
        for qui in (self.responsable, self.tremblay):
            for etat in ("approved", "released"):
                with self.refuse(UserError, "refused"):
                    self.version.with_user(qui).write({"state": etat})
        self.assertEqual(self.version.state, "draft")

    def _publiee(self):
        demande = self._envoyee()
        self._repondre(demande)
        self.V.action_release()
        self.assertEqual(self.version.state, "released")
        return demande

    def test_version_publiee_et_approuvee_fige_ses_fichiers(self):
        """Après publication, ni le contenu du fichier, ni les fichiers
        de la version ne changent."""
        self._publiee()
        autre = self.env["ir.attachment"].create({
            "name": "annexe.pdf", "raw": b"%PDF annexe",
            "res_model": "project.document.version",
            "res_id": self.version.id})
        T = self.tremblay
        with self.refuse(UserError, "no longer change"):
            self.fichier.with_user(T).write({"raw": b"%PDF EVIL"})
        with self.refuse(UserError, "no longer change"):
            self.fichier.with_user(T).write({"datas": base64.b64encode(b"x")})
        with self.refuse(UserError, "no longer change"):
            self.fichier.with_user(T).unlink()
        with self.refuse(UserError, "no longer change"):
            self.version.with_user(T).write(
                {"attachment_ids": [(4, autre.id)]})
        with self.refuse(UserError, "no longer change"):
            self.version.with_user(T).write({"attachment_id": autre.id})
        self.assertEqual(self.fichier.raw, b"%PDF-1.4 version 3.0")
        # Renommer ne touche pas au contenu.
        self.fichier.with_user(T).write({"description": "ok"})

    def test_version_publiee_sans_approbation_n_est_pas_figee(self):
        self.V.action_release()
        self.fichier.with_user(self.tremblay).write({"raw": b"%PDF autre"})
        self.assertEqual(self.fichier.raw, b"%PDF autre")

    def test_annexe_ajoutee_apres_l_envoi(self):
        """Les fichiers supplémentaires font partie de ce qui est
        approuvé."""
        demande = self._envoyee()
        self._repondre(demande)
        annexe = self.env["ir.attachment"].create({
            "name": "annexe.pdf", "raw": b"%PDF annexe",
            "res_model": "project.document.version",
            "res_id": self.version.id})
        self.version.attachment_ids = [(4, annexe.id)]
        with self.refuse(UserError, "supplementary files"):
            self.V.action_release()
        # Retirée, la version revient à ce qui a été approuvé.
        self.version.attachment_ids = [(5, 0, 0)]
        self.V.action_release()
        self.assertEqual(self.version.state, "released")

    def test_annexe_reecrite_apres_l_envoi(self):
        annexe = self.env["ir.attachment"].create({
            "name": "annexe.pdf", "raw": b"%PDF annexe",
            "res_model": "project.document.version",
            "res_id": self.version.id})
        self.version.attachment_ids = [(4, annexe.id)]
        demande = self._envoyee()
        self._repondre(demande)
        annexe.raw = b"%PDF annexe retouchee"
        with self.refuse(UserError, demande.reference):
            self.V.action_release()

    def test_un_redacteur_ne_tient_pas_la_version(self):
        """Un rédacteur qui n'est pas responsable demande des avis sans
        bloquer la version (ni la débloquer)."""
        action = self.version.with_user(self.tremblay)._approval_preparer(
            [(self.invitee, True)], self.fichier.raw, self.fichier.name)
        demande = self.env["bf.approval.request"].browse(action["res_id"])
        demande.with_user(self.tremblay).action_send()
        self.assertFalse(demande.counts_for_lock)
        self.V.action_release()
        self.assertEqual(self.version.state, "released")

    def test_un_gestionnaire_des_documents_tient_la_version(self):
        gestion = new_test_user(self.env, "doc_gestion", name="Gaby Gestion",
                                groups=GESTION, lang="en_US")
        action = self.version.with_user(gestion)._approval_preparer(
            [(self.invitee, True)], self.fichier.raw, self.fichier.name)
        demande = self.env["bf.approval.request"].browse(action["res_id"])
        self.assertTrue(demande.counts_for_lock)

    def test_une_correction_tient_jusqu_au_tour_suivant(self):
        """Une demande plus récente, approuvée par soi-même, ne fait pas
        oublier la correction demandée par l'invitée."""
        a = self._envoyee()
        self._repondre(a, "changes", "Clause 7 non conforme")
        soi = self.env["bf.approval.request"].with_user(
            self.responsable).create({
                "name": "Moi seule", "res_model": "project.document.version",
                "res_id": self.version.id,
                "document_file": base64.b64encode(self.fichier.raw),
                "document_filename": self.fichier.name,
                "line_ids": [(0, 0, {
                    "partner_id": self.responsable.partner_id.id})]})
        soi.action_send()
        soi.line_ids.with_user(self.responsable).action_approve()
        self.assertEqual(soi.state, "approved")
        with self.refuse(UserError, "no later round answered them"):
            self.V.action_release()
        # « Demander une approbation » répond à la correction : l'invitée y
        # est reprise, et son approbation débloque.
        suivante = self.env["bf.approval.request"].browse(
            self.V.action_request_approval()["res_id"])
        self.assertEqual(suivante.previous_id, a)
        self.assertIn(self.invitee, suivante.line_ids.partner_id)
        suivante.line_ids.filtered(
            lambda l: l.partner_id != self.invitee).unlink()
        suivante.with_user(self.responsable).action_send()
        # Envoyé mais pas répondu : en cours, donc bloque encore.
        with self.refuse(UserError, "is not complete"):
            self.V.action_release()
        self._repondre(suivante)
        self.V.action_release()
        self.assertEqual(self.version.state, "released")

    def test_un_brouillon_de_tour_suivant_ne_repond_a_rien(self):
        a = self._envoyee()
        self._repondre(a, "changes", "Non")
        brouillon = self.env["bf.approval.request"].browse(
            self.V.action_request_approval()["res_id"])
        self.assertEqual(brouillon.previous_id, a)
        # Un brouillon resté ouvert, puis une demande plus récente approuvée :
        # le brouillon n'a rien répondu, la correction tient toujours.
        soi = self.env["bf.approval.request"].with_user(
            self.responsable).create({
                "name": "Moi seule", "res_model": "project.document.version",
                "res_id": self.version.id,
                "document_file": base64.b64encode(self.fichier.raw),
                "document_filename": self.fichier.name,
                "line_ids": [(0, 0, {
                    "partner_id": self.responsable.partner_id.id})]})
        soi.action_send()
        soi.line_ids.with_user(self.responsable).action_approve()
        with self.refuse(UserError, "no later round answered them"):
            self.V.action_release()
        brouillon.with_user(self.responsable).action_cancel()
        with self.refuse(UserError, "no later round answered them"):
            self.V.action_release()

    def test_fichier_vide_n_est_pas_un_document(self):
        """Un fichier vide ne bloque pas toute approbation."""
        self.fichier.raw = b""
        demande = self.env["bf.approval.request"].browse(
            self.V.action_request_approval()["res_id"])
        self.assertFalse(demande.document_file)
        demande.line_ids = [(0, 0, {"partner_id": self.invitee.id})]
        demande.with_user(self.responsable).action_send()
        self._repondre(demande)
        self.V.action_release()
        self.assertEqual(self.version.state, "released")

    def test_brouillon_rouvert_prend_le_fichier_actuel(self):
        """Rouvrir son brouillon remet le fichier à jour."""
        premier = self.V.action_request_approval()["res_id"]
        self.fichier.raw = b"%PDF-1.4 version 3.0 corrigee"
        demande = self.env["bf.approval.request"].browse(
            self.V.action_request_approval()["res_id"])
        self.assertEqual(demande.id, premier)
        self.assertEqual(base64.b64decode(demande.document_file),
                         b"%PDF-1.4 version 3.0 corrigee")

    def test_corps_redige_dans_odoo(self):
        """Le corps rédigé dans Odoo est joint en PDF, et l'approbation
        ne vaut que pour ce corps."""
        rendus = []

        def rendre(rapport, ref, ids, *a, **kw):
            rendus.append(ref)
            return b"%PDF corps", "pdf"
        self.patch(type(self.env["ir.actions.report"]), "_render_qweb_pdf",
                   rendre)
        self.version.attachment_id = False
        self.doc.body_source = "internal"
        section = self.env["project.document.section"].create({
            "document_id": self.doc.id, "code": "S1", "name": "Portee",
            "content": "<p>Texte approuve</p>"})
        demande = self.env["bf.approval.request"].browse(
            self.V.action_request_approval()["res_id"])
        self.assertEqual(rendus, [
            "project_knowledge_matrix.action_report_document_version_body"])
        self.assertEqual(base64.b64decode(demande.document_file),
                         b"%PDF corps")
        demande.line_ids = [(0, 0, {"partner_id": self.invitee.id})]
        demande.with_user(self.responsable).action_send()
        self._repondre(demande)
        section.content = "<p>Texte change apres coup</p>"
        with self.refuse(UserError, "its body"):
            self.V.action_release()

    def test_societe_du_projet(self):
        """La demande vit dans la société du projet du document, pas
        dans la société courante de qui clique."""
        une = self.env.company
        deux = self.env["res.company"].create({"name": "Filiale d'essai"})
        self.doc.project_id.company_id = une
        self.responsable.write({"company_ids": [(4, deux.id)],
                                "company_id": deux.id})
        demande = self.env["bf.approval.request"].browse(
            self.V.with_context(allowed_company_ids=[deux.id, une.id])
            .action_request_approval()["res_id"])
        self.assertEqual(demande.company_id, une)

