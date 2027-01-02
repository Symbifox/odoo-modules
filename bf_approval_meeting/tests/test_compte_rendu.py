"""« Demander l'approbation des participants » sur un compte rendu."""
import base64

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_approval.tests.test_lien import _Commun

PDF = b"%PDF-1.4 compte rendu"


@tagged("post_install", "-at_install")
class TestCompteRendu(_Commun, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._preparer()
        cls.animatrice = new_test_user(
            cls.env, "cr_animatrice", name="Alma Animatrice",
            email="alma@example.com", lang="en_US",
            groups="base.group_user,bf_meeting.group_meeting_user")
        cls.absent = cls.env["res.partner"].create({
            "name": "Abel Absent", "email": "abel@example.org"})
        cls.excuse = cls.env["res.partner"].create({
            "name": "Eva Excusee", "email": "eva@example.org"})

    def setUp(self):
        super().setUp()
        self._retenir_les_envois()
        self.rendus = []

        def rendre(rapport, ref, ids, *a, **kw):
            self.rendus.append((ref, list(ids), rapport.env.context.get("lang")))
            return PDF, "pdf"
        self.patch(type(self.env["ir.actions.report"]), "_render_qweb_pdf",
                   rendre)
        self.cr_ = self.env["meeting.record"].create({
            "name": "Comite de decembre", "date": "2026-12-03 15:00:00",
            "duration_minutes": 60})
        Presence = self.env["meeting.attendance"]
        for partenaire, statut in ((self.invitee, "present"),
                                   (self.anne.partner_id, "present"),
                                   (self.animatrice.partner_id, "present"),
                                   (self.absent, "absent"),
                                   (self.excuse, "excused")):
            Presence.create({"meeting_id": self.cr_.id,
                             "partner_id": partenaire.id, "status": statut})
        self.CR = self.cr_.with_user(self.animatrice)

    def _demande(self, action):
        return self.env["bf.approval.request"].browse(action["res_id"])

    def test_presents_sans_qui_demande_avec_le_pdf(self):
        demande = self._demande(self.CR.action_request_approval())
        self.assertEqual(demande.state, "draft")
        self.assertEqual((demande.res_model, demande.res_id),
                         ("meeting.record", self.cr_.id))
        self.assertEqual(demande.line_ids.partner_id,
                         self.invitee | self.anne.partner_id)
        self.assertTrue(all(demande.line_ids.mapped("required")))
        self.assertEqual(base64.b64decode(demande.document_file), PDF)
        self.assertEqual(demande.document_filename,
                         self.cr_._bf_nom_fichier_pdf() + ".pdf")
        self.assertTrue(demande.document_filename.endswith("2026-12-03.pdf"))
        self.assertEqual(self.rendus, [(
            "bf_meeting.action_report_meeting_record", [self.cr_.id],
            self.cr_._bf_langue_envoi())])
        # Un deuxième clic rouvre le même brouillon.
        self.assertEqual(self._demande(self.CR.action_request_approval()),
                         demande)

    def test_pdf_dans_la_langue_du_compte_rendu(self):
        """Le PDF suit la langue d'envoi du compte rendu, pas celle de qui
        clique (l'essai tourne en anglais)."""
        self.env["res.lang"]._activate_lang("fr_CA")
        self.cr_.write({"lang": "fr_CA", "lang_manual": True})
        self.assertEqual(self.cr_._bf_langue_envoi(), "fr_CA")
        self.CR.action_request_approval()
        self.assertEqual(self.rendus[-1][2], "fr_CA")

    def test_compte_rendu_hors_de_portee(self):
        """Un compte rendu en traitement n'est visible que des gestionnaires
        (règle de bf_meeting) : refusé avant tout rendu."""
        if "processing_state" not in self.cr_._fields:
            self.skipTest("bf_meeting sans traitement des enregistrements")
        self.cr_.processing_state = "queued"
        with self.assertRaises(AccessError):
            self.CR.action_request_approval()
        self.assertFalse(self.rendus)

    def test_participants_nommes_a_defaut_de_presences(self):
        self.cr_.attendance_ids.unlink()
        self.cr_.participant_ids = self.autre | self.animatrice.partner_id
        demande = self._demande(self.CR.action_request_approval())
        self.assertEqual(demande.line_ids.partner_id, self.autre)

    def test_tous_absents_ne_retombe_pas_sur_les_absents(self):
        """Des présences toutes absentes ou excusées ne retombent pas
        sur les participants nommés."""
        self.cr_.attendance_ids.filtered(
            lambda a: a.status == "present").unlink()
        self.cr_.participant_ids = self.absent | self.excuse
        with self.assertRaises(UserError) as prise:
            self.CR.action_request_approval()
        self.assertIn("No participant to ask", str(prise.exception))

    def test_personne_a_qui_demander(self):
        self.cr_.attendance_ids.filtered(
            lambda a: a.partner_id != self.animatrice.partner_id).unlink()
        with self.assertRaises(UserError) as prise:
            self.CR.action_request_approval()
        self.assertIn("No participant to ask", str(prise.exception))

    def test_sans_acces_au_compte_rendu(self):
        with self.assertRaises(AccessError):
            self.cr_.with_user(self.demandeur).action_request_approval()
        self.assertFalse(self.rendus)

    def test_etat_suivi_depuis_le_compte_rendu(self):
        self.assertEqual(self.cr_.approval_state, "none")
        demande = self._demande(self.CR.action_request_approval())
        demande.with_user(self.animatrice).action_send()
        self.cr_.invalidate_recordset(["approval_state"])
        self.assertEqual(self.cr_.approval_state, "in_progress")
        self.assertEqual(self.cr_.approval_request_count, 1)
        self._ligne_de(demande, self.invitee).sudo()._repondre(
            "approved", par_lien=True)
        self._ligne_de(demande, self.anne.partner_id).with_user(
            self.anne).action_approve()
        self.assertEqual(demande.state, "approved")
        self.cr_.invalidate_recordset(["approval_state"])
        self.assertEqual(self.cr_.approval_state, "approved")
        self.assertIn(demande.reference,
                      "".join(self.cr_.message_ids.mapped("body")))

    # une approbation partie compte parmi les sollicitations.

    def test_une_approbation_partie_compte_parmi_les_sollicitations(self):
        demande = self._demande(self.CR.action_request_approval())
        self.assertFalse(self.cr_._bf_solicited_partners(),
                         "un brouillon n'a sollicité personne")
        demande.with_user(self.animatrice).action_send()
        self.assertNotEqual(demande.state, "draft")
        self.assertEqual(self.cr_._bf_solicited_partners(),
                         self.invitee | self.anne.partner_id)
