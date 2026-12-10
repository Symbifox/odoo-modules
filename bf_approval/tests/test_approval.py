import base64
import hashlib
from contextlib import contextmanager

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_approval.models.approval_mixin import BfApprovalMixin


@tagged("post_install", "-at_install")
class TestApproval(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Langue fixée : les messages vérifiés ne dépendent pas de celle de la
        # base (souvent fr_CA). Pas de `tracking_disable` : l'abonnement et
        # le suivi font partie de ce qu'on mesure. Cibles vidées : la base
        # peut déjà en avoir.
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        cls.env["bf.approval.target"].search([]).unlink()
        cls.demandeur = new_test_user(cls.env, "apr_demandeur",
                                      groups="base.group_user",
                                      email="demandeur@example.com")
        # Qui peut MODIFIER la fiche : seules ses demandes tiennent le verrou.
        cls.proprio = new_test_user(
            cls.env, "apr_proprio",
            groups="base.group_user,base.group_partner_manager",
            email="proprio@example.com")
        cls.anne = new_test_user(cls.env, "apr_anne", groups="base.group_user",
                                 email="anne@example.com")
        cls.bruno = new_test_user(cls.env, "apr_bruno", groups="base.group_user",
                                  email="bruno@example.com")
        cls.tiers = new_test_user(cls.env, "apr_tiers", groups="base.group_user",
                                  email="tiers@example.com")
        cls.invitee = cls.env["res.partner"].create({
            "name": "Invitée externe", "email": "invitee@example.org"})
        # La fiche à approuver : un contact, qui a un fil de discussion.
        cls.fiche = cls.env["res.partner"].create({"name": "Procès-verbal"})

    @contextmanager
    def refuse(self, classe, motif=None):
        """Exige CETTE classe d'exception : `AccessError` hérite de
        `UserError`, et un refus de droits ne doit pas passer pour la garde
        qu'on croit mesurer."""
        with self.assertRaises(UserError) as prise:
            yield
        self.assertIs(type(prise.exception), classe, str(prise.exception))
        if motif:
            self.assertIn(motif, str(prise.exception))

    def _demande(self, lignes=None, qui=None, **vals):
        qui = qui or self.demandeur
        demande = self.env["bf.approval.request"].with_user(qui).create(dict({
            "name": "Approuver le procès-verbal",
            "res_model": "res.partner",
            "res_id": self.fiche.id,
        }, **vals))
        lignes = lignes if lignes is not None else [
            (self.anne.partner_id, True), (self.bruno.partner_id, True)]
        for partenaire, requis in lignes:
            self.env["bf.approval.line"].with_user(qui).create({
                "request_id": demande.id, "partner_id": partenaire.id,
                "required": requis})
        return demande

    def _ligne(self, demande, utilisateur):
        return demande.line_ids.filtered(
            lambda l: l.user_id == utilisateur).with_user(utilisateur)

    def _approuver_tous(self, demande):
        for ligne in demande.line_ids.filtered("user_id"):
            ligne.with_user(ligne.user_id).action_approve()

    # ------------------------------------------------------------ l'envoi
    def test_envoi_ouvre_le_tour_et_donne_une_activite_aux_collegues(self):
        demande = self._demande(lignes=[
            (self.anne.partner_id, True), (self.invitee, True)])
        self.assertTrue(demande.reference.startswith("APR-"))
        self.assertIn(demande.reference, demande.display_name)
        demande.action_send()
        self.assertEqual(demande.state, "in_progress")
        anne = self._ligne(demande, self.anne)
        self.assertEqual(anne.activity_id.user_id, self.anne)
        self.assertTrue(anne.invited_on)
        externe = demande.line_ids - anne
        self.assertTrue(externe.is_external)
        self.assertFalse(externe.user_id)
        self.assertFalse(externe.activity_id)

    def test_envoi_sans_reponse_requise_refuse(self):
        demande = self._demande(lignes=[(self.anne.partner_id, False)])
        with self.refuse(UserError, "at least one approver"):
            demande.action_send()
        self.assertEqual(demande.state, "draft")

    def test_fichier_fige_a_l_envoi(self):
        contenu = b"%PDF-1.4 proces-verbal"
        demande = self._demande(
            document_file=base64.b64encode(contenu),
            document_filename="pv.pdf")
        demande.action_send()
        self.assertEqual(demande.document_sha256,
                         hashlib.sha256(contenu).hexdigest())
        with self.refuse(UserError, "Once sent"):
            demande.write({"document_file": base64.b64encode(b"autre")})
        with self.refuse(UserError, "Once sent"):
            demande.write({"description": "<p>Autre chose</p>"})

    def test_fichier_fige_meme_par_la_piece_jointe(self):
        demande = self._demande(document_file=base64.b64encode(b"%PDF-1 v1"),
                                document_filename="pv.pdf")
        demande.action_send()
        piece = self.env["ir.attachment"].with_user(self.demandeur).search([
            ("res_model", "=", "bf.approval.request"),
            ("res_id", "=", demande.id), ("res_field", "=", "document_file")])
        self.assertTrue(piece)
        with self.refuse(UserError, "no longer changes"):
            piece.write({"datas": base64.b64encode(b"%PDF-1 v2")})
        with self.refuse(UserError, "no longer changes"):
            piece.unlink()

    # ------------------------------------------------------- la réponse
    def test_seule_la_personne_nommee_repond(self):
        demande = self._demande()
        demande.action_send()
        ligne_anne = demande.line_ids.filtered(
            lambda l: l.user_id == self.anne)
        with self.refuse(AccessError, "belongs to"):
            ligne_anne.with_user(self.bruno).action_approve()
        with self.refuse(AccessError, "belongs to"):
            ligne_anne.with_user(self.demandeur).action_approve()
        with self.refuse(AccessError, "belongs to"):
            ligne_anne.with_user(self.bruno).action_request_changes()
        self.assertEqual(ligne_anne.decision, "pending")

    def test_la_reponse_ne_s_ecrit_jamais_directement(self):
        demande = self._demande()
        demande.action_send()
        anne = self._ligne(demande, self.anne)
        with self.refuse(AccessError, "cannot be edited directly"):
            anne.write({"decision": "approved"})
        with self.refuse(AccessError, "cannot be edited directly"):
            demande.line_ids.with_user(self.demandeur).write(
                {"decision_date": "2026-12-08 00:00:00"})
        with self.refuse(AccessError, "cannot be edited directly"):
            self.env["bf.approval.line"].with_user(self.demandeur).with_context(
                default_decision="approved").create({
                    "request_id": demande.id,
                    "partner_id": self.invitee.id})
        self.assertEqual(anne.decision, "pending")

    def test_creation_de_ligne_ne_choisit_ni_activite_ni_jeton(self):
        autre = self.env["mail.activity"].create({
            "res_model_id": self.env["ir.model"]._get("res.partner").id,
            "res_id": self.fiche.id, "user_id": self.tiers.id,
            "summary": "Activité de quelqu'un d'autre"})
        demande = self._demande(lignes=[])
        with self.refuse(AccessError, "cannot be edited directly"):
            self.env["bf.approval.line"].with_user(self.demandeur).create({
                "request_id": demande.id, "partner_id": self.invitee.id,
                "activity_id": autre.id})
        self.assertTrue(autre.exists())
        ligne = self.env["bf.approval.line"].with_user(self.demandeur).create({
            "request_id": demande.id, "partner_id": self.invitee.id,
            "access_token": "choisi-par-l-appelant"})
        self.assertNotEqual(ligne.sudo().access_token, "choisi-par-l-appelant")

    def test_le_motif_appartient_a_l_approbateur(self):
        demande = self._demande()
        demande.action_send()
        ligne_anne = demande.line_ids.filtered(
            lambda l: l.user_id == self.anne)
        with self.refuse(AccessError):
            ligne_anne.with_user(self.demandeur).write({"comment": "Pour elle"})
        ligne_anne.with_user(self.anne).write({"comment": "Lu, d'accord"})
        self.assertEqual(ligne_anne.comment, "Lu, d'accord")
        # Bruno ne peut pas écrire la ligne d'Anne (règle d'écriture).
        with self.refuse(AccessError):
            ligne_anne.with_user(self.bruno).write({"comment": "Pour elle"})

    def test_correction_sans_motif_ouvre_la_fenetre(self):
        demande = self._demande()
        demande.action_send()
        anne = self._ligne(demande, self.anne)
        action = anne.action_request_changes()
        self.assertEqual(action["res_model"], "bf.approval.answer")
        self.assertEqual(anne.decision, "pending")
        fenetre = self.env["bf.approval.answer"].with_user(self.anne).create({
            "line_id": anne.id, "comment": "Le point 3 est inexact"})
        fenetre.action_confirm()
        self.assertEqual(anne.decision, "changes")
        self.assertEqual(anne.comment, "Le point 3 est inexact")
        with self.refuse(UserError, "without a reason"):
            self._ligne(demande, self.bruno)._repondre("changes", "  ")

    def test_la_fenetre_d_autrui_ne_se_lit_pas(self):
        demande = self._demande()
        demande.action_send()
        fenetre = self.env["bf.approval.answer"].with_user(self.anne).create({
            "line_id": self._ligne(demande, self.anne).id, "comment": "x"})
        self.assertFalse(self.env["bf.approval.answer"].with_user(
            self.bruno).search([("id", "=", fenetre.id)]))

    def test_une_reponse_donnee_ne_change_plus(self):
        demande = self._demande()
        demande.action_send()
        anne = self._ligne(demande, self.anne)
        anne.action_approve()
        # Avec un motif : sans lui, la demande de correction échouerait pour
        # une autre raison, et l'essai passerait sans mesurer la garde.
        with self.refuse(UserError, "no longer changes"):
            anne._repondre("changes", "Finalement non")
        with self.refuse(UserError, "no longer changes"):
            anne.action_approve()
        with self.refuse(UserError, "no longer changes"):
            anne.write({"comment": "Finalement non"})
        self.assertEqual(anne.decision, "approved")

    # ------------------------------------------------- le tour continue
    def test_une_correction_ne_ferme_pas_le_tour(self):
        demande = self._demande()
        demande.action_send()
        anne = self._ligne(demande, self.anne)
        anne.write({"comment": "Le point 3 est inexact"})
        anne.action_request_changes()
        self.assertEqual(demande.state, "in_progress",
                         "Bruno doit encore pouvoir répondre")
        self.assertFalse(anne.activity_id)
        bruno = self._ligne(demande, self.bruno)
        self.assertTrue(bruno.can_answer)
        bruno.action_approve()
        self.assertEqual(demande.state, "changes_requested")
        self.assertTrue(demande.closed_on)

    def test_tous_approuvent_et_les_activites_restantes_tombent(self):
        demande = self._demande(lignes=[
            (self.anne.partner_id, True), (self.bruno.partner_id, True),
            (self.tiers.partner_id, False)])
        demande.action_send()
        facultative = self._ligne(demande, self.tiers)
        self.assertTrue(facultative.activity_id)
        self._ligne(demande, self.anne).action_approve()
        self.assertEqual(demande.state, "in_progress")
        self.assertEqual(demande.progress, "1/2")
        self._ligne(demande, self.bruno).action_approve()
        self.assertEqual(demande.state, "approved")
        self.assertEqual(demande.progress, "2/2")
        # Celle de la personne facultative, qui n'a pas répondu, tombe aussi.
        self.assertFalse(facultative.activity_id)
        self.assertFalse(demande.activity_ids)
        corps = self.fiche.message_ids.mapped("body")
        self.assertTrue(any(demande.reference in (c or "") for c in corps),
                        "le fil de la fiche dit que c'est approuvé")

    def test_reponse_facultative_ne_retient_pas_mais_une_correction_tient(self):
        demande = self._demande(lignes=[
            (self.anne.partner_id, True), (self.bruno.partner_id, False)])
        demande.action_send()
        bruno = self._ligne(demande, self.bruno)
        bruno.write({"comment": "Une coquille"})
        bruno.action_request_changes()
        self.assertEqual(demande.state, "in_progress")
        self._ligne(demande, self.anne).action_approve()
        self.assertEqual(demande.state, "changes_requested")

    def test_demande_close_refuse_les_reponses_en_retard(self):
        demande = self._demande(lignes=[
            (self.anne.partner_id, True), (self.bruno.partner_id, False)])
        demande.action_send()
        self._ligne(demande, self.anne).action_approve()
        self.assertEqual(demande.state, "approved")
        bruno = self._ligne(demande, self.bruno)
        self.assertFalse(bruno.can_answer)
        with self.refuse(UserError, "not waiting for answers"):
            bruno.action_approve()

    # ------------------------------------------------ le tour de table
    def test_ligne_repondue_ne_se_retire_ni_ne_change(self):
        demande = self._demande()
        demande.action_send()
        self._ligne(demande, self.anne).action_approve()
        ligne = demande.line_ids.filtered(
            lambda l: l.user_id == self.anne).with_user(self.demandeur)
        with self.refuse(UserError, "has answered"):
            ligne.unlink()
        with self.refuse(UserError, "has answered"):
            ligne.write({"partner_id": self.tiers.partner_id.id})
        with self.refuse(UserError, "has answered"):
            ligne.write({"required": False})

    def test_retirer_celui_qui_manque_conclut_desabonne_et_se_dit(self):
        demande = self._demande()
        demande.action_send()
        self._ligne(demande, self.anne).action_approve()
        self.assertIn(self.bruno.partner_id, demande.message_partner_ids)
        demande.line_ids.filtered(
            lambda l: l.user_id == self.bruno
        ).with_user(self.demandeur).unlink()
        self.assertEqual(demande.state, "approved")
        self.assertNotIn(self.bruno.partner_id, demande.message_partner_ids)
        self.assertFalse(self.env["bf.approval.request"].with_user(
            self.bruno).search([("id", "=", demande.id)]),
            "la personne retirée ne garde pas la vue")
        corps = " ".join(demande.message_ids.mapped("body"))
        self.assertIn("removed", corps)

    def test_une_demande_en_cours_garde_une_reponse_requise(self):
        demande = self._demande()
        demande.action_send()
        lignes = demande.line_ids.with_user(self.demandeur)
        with self.refuse(UserError, "at least one approver"):
            lignes.write({"required": False})
        with self.refuse(UserError, "at least one approver"):
            lignes.unlink()
        self.assertEqual(demande.state, "in_progress")

    def test_un_approbateur_ne_compose_pas(self):
        demande = self._demande()
        demande.action_send()
        with self.refuse(AccessError):
            demande.with_user(self.anne).write({"name": "Autre chose"})
        ligne_bruno = demande.line_ids.filtered(
            lambda l: l.user_id == self.bruno)
        with self.refuse(AccessError):
            ligne_bruno.with_user(self.anne).unlink()
        with self.refuse(AccessError):
            ligne_bruno.with_user(self.anne).write({"required": False})
        with self.refuse(AccessError):
            demande.with_user(self.anne).action_cancel()
        with self.refuse(AccessError):
            demande.with_user(self.anne).message_subscribe(
                partner_ids=self.tiers.partner_id.ids)

    def test_ajout_apres_envoi_invite(self):
        demande = self._demande()
        demande.action_send()
        ligne = self.env["bf.approval.line"].with_user(self.demandeur).create({
            "request_id": demande.id, "partner_id": self.tiers.partner_id.id})
        self.assertEqual(ligne.activity_id.user_id, self.tiers)
        self.assertTrue(ligne.invited_on)

    def test_l_etat_et_les_calcules_ne_s_ecrivent_pas(self):
        demande = self._demande()
        with self.refuse(AccessError, "set by the request itself"):
            demande.write({"state": "approved"})
        demande.action_send()
        for vals in ({"pending_count": 0}, {"changes_count": 0},
                     {"res_name": "Contrat Y"}, {"progress": "2/2"},
                     {"counts_for_lock": True}):
            with self.refuse(AccessError, "set by the request itself"):
                demande.write(vals)
        Demande = self.env["bf.approval.request"].with_user(self.demandeur)
        with self.refuse(AccessError, "set by the request itself"):
            Demande.create({"name": "x", "state": "approved"})

    def test_les_defauts_du_contexte_ne_posent_pas_l_etat(self):
        Demande = self.env["bf.approval.request"].with_user(self.demandeur)
        for cle, valeur in (("default_state", "approved"),
                            ("default_counts_for_lock", True),
                            ("default_sent_on", "2026-12-08 00:00:00"),
                            ("default_document_sha256", "0" * 64),
                            ("default_previous_id", 1),
                            ("default_requester_id", self.anne.id)):
            demande = Demande.with_context(**{cle: valeur}).create({
                "name": "x", "res_model": "res.partner",
                "res_id": self.fiche.id})
            self.assertEqual(demande.state, "draft", cle)
            self.assertFalse(demande.sent_on or demande.document_sha256
                             or demande.previous_id, cle)
            self.assertEqual(demande.requester_id, self.demandeur, cle)
            self.assertFalse(demande.counts_for_lock, cle)
        defauts = Demande.with_context(default_previous_id=1,
                                       default_state="approved").default_get(
            ["previous_id", "state"])
        self.assertNotIn("previous_id", defauts)
        self.assertNotEqual(defauts.get("state"), "approved")

    def test_demande_au_nom_d_un_autre_refusee(self):
        # Refusé par la règle de création (demandeur = soi) avant la garde.
        with self.refuse(AccessError):
            self.env["bf.approval.request"].with_user(self.demandeur).create({
                "name": "x", "requester_id": self.anne.id})
        demande = self._demande(lignes=[])
        with self.refuse(AccessError, "approvals manager"):
            demande.write({"requester_id": self.anne.id})

    # ------------------------------------------------------------- le fil
    def test_le_fil_de_la_demande_ne_se_reecrit_pas(self):
        demande = self._demande()
        demande.action_send()
        self._ligne(demande, self.anne).action_approve()
        traces = demande.message_ids.with_user(self.demandeur)
        self.assertTrue(traces)
        with self.refuse(AccessError, "not edited or deleted"):
            traces.unlink()
        with self.refuse(AccessError, "not edited or deleted"):
            traces[:1].write({"body": "<p>Rien ne s'est passé</p>"})
        # Son propre commentaire reste à soi.
        commentaire = demande.with_user(self.anne).message_post(
            body="Une question", message_type="comment",
            subtype_xmlid="mail.mt_comment")
        self.assertEqual(commentaire.message_type, "comment")

    # ------------------------------------------------------- visibilité
    def test_un_tiers_ne_voit_pas_la_demande(self):
        demande = self._demande()
        demande.action_send()
        Demande = self.env["bf.approval.request"].with_user(self.tiers)
        self.assertFalse(Demande.search([("id", "=", demande.id)]))
        self.assertTrue(self.env["bf.approval.request"].with_user(
            self.anne).search([("id", "=", demande.id)]))
        # Les approbateurs voient les réponses des autres, comme dans
        # le tableau qu'on remplace.
        self.assertEqual(len(self.env["bf.approval.line"].with_user(
            self.anne).search([("request_id", "=", demande.id)])), 2)

    def test_un_abonne_voit_la_demande(self):
        demande = self._demande()
        demande.message_subscribe(partner_ids=self.tiers.partner_id.ids)
        self.assertTrue(self.env["bf.approval.request"].with_user(
            self.tiers).search([("id", "=", demande.id)]))
        with self.refuse(AccessError):
            demande.with_user(self.tiers).write({"name": "x"})

    def test_societe_d_un_approbateur(self):
        autre = self.env["res.company"].create({"name": "Autre société"})
        demande = self._demande(lignes=[])
        demande.sudo().company_id = autre
        with self.refuse(UserError, "has no access to"):
            self.env["bf.approval.line"].with_user(self.demandeur).sudo().create({
                "request_id": demande.id, "partner_id": self.anne.partner_id.id})

    # -------------------------------------------------------- nouveau tour
    def test_nouveau_tour_recopie_les_approbateurs(self):
        demande = self._demande()
        demande.action_send()
        anne = self._ligne(demande, self.anne)
        anne.write({"comment": "À revoir"})
        anne.action_request_changes()
        self._ligne(demande, self.bruno).action_approve()
        action = demande.action_new_round()
        nouvelle = self.env["bf.approval.request"].browse(action["res_id"])
        self.assertEqual(nouvelle.state, "draft")
        self.assertEqual(nouvelle.previous_id, demande)
        self.assertEqual(nouvelle.line_ids.mapped("decision"),
                         ["pending", "pending"])
        self.assertEqual(nouvelle.line_ids.partner_id,
                         demande.line_ids.partner_id)
        self.assertEqual(demande.state, "changes_requested")
        self.assertEqual(anne.decision, "changes")

    def test_annuler_retire_les_activites(self):
        demande = self._demande()
        demande.action_send()
        self.assertTrue(demande.activity_ids)
        demande.action_cancel()
        self.assertEqual(demande.state, "cancelled")
        self.assertFalse(demande.line_ids.activity_id)
        self.assertFalse(demande.activity_ids)
        with self.refuse(UserError, "kept as a record"):
            demande.unlink()

    def test_echeance_deplacee_deplace_les_activites(self):
        demande = self._demande(deadline="2026-12-20")
        demande.action_send()
        demande.write({"deadline": "2026-12-24"})
        self.assertEqual(
            {str(d) for d in demande.line_ids.activity_id.mapped(
                "date_deadline")}, {"2026-12-24"})

    # ------------------------------------------------------------ verrou
    def test_verrou_pour_un_module_hote(self):
        self.assertTrue(self.fiche.with_user(self.proprio).has_access("write"))
        # Sans demande, rien ne change.
        BfApprovalMixin._approval_require(self.fiche, "Publier")
        demande = self._demande(qui=self.proprio)
        self.assertTrue(demande.counts_for_lock)
        with self.refuse(UserError, "not complete"):
            BfApprovalMixin._approval_require(self.fiche, "Publier")
        demande.action_send()
        anne = self._ligne(demande, self.anne)
        anne.write({"comment": "Non"})
        anne.action_request_changes()
        self._ligne(demande, self.bruno).action_approve()
        with self.refuse(UserError, "requested changes"):
            BfApprovalMixin._approval_require(self.fiche, "Publier")
        nouvelle = self.env["bf.approval.request"].browse(
            demande.action_new_round()["res_id"])
        nouvelle.action_send()
        self._approuver_tous(nouvelle)
        BfApprovalMixin._approval_require(self.fiche, "Publier")

    def test_un_lecteur_ne_verrouille_ni_ne_deverrouille(self):
        self.assertFalse(self.fiche.with_user(self.demandeur).has_access("write"),
                         "précondition : le demandeur lit seulement la fiche")
        tenue = self._demande(qui=self.proprio)
        tenue.action_send()
        anne = self._ligne(tenue, self.anne)
        anne.write({"comment": "Non"})
        anne.action_request_changes()
        self._ligne(tenue, self.bruno).action_approve()
        # Un simple lecteur s'approuve seul : le verrou ne bouge pas.
        lecteur = self._demande(lignes=[(self.demandeur.partner_id, True)])
        self.assertFalse(lecteur.counts_for_lock)
        lecteur.action_send()
        self._ligne(lecteur, self.demandeur).action_approve()
        self.assertEqual(lecteur.state, "approved")
        with self.refuse(UserError, "requested changes"):
            BfApprovalMixin._approval_require(self.fiche, "Publier")

    def test_une_demande_en_cours_n_est_pas_doublee_par_une_plus_recente(self):
        """Le propriétaire ne contourne pas la demande qui attend en s'en
        faisant une autre, à lui-même, qu'il approuve."""
        attente = self._demande(qui=self.proprio)
        attente.action_send()
        soi = self._demande(qui=self.proprio,
                            lignes=[(self.proprio.partner_id, True)])
        soi.action_send()
        self._ligne(soi, self.proprio).action_approve()
        self.assertEqual(soi.state, "approved")
        with self.refuse(UserError, attente.reference):
            BfApprovalMixin._approval_require(self.fiche, "Publier")
        # Annulée (le fil de la fiche le dit), elle ne retient plus rien.
        attente.with_user(self.proprio).action_cancel()
        self.assertIn(attente.reference, "".join(
            self.fiche.message_ids.mapped("body")))
        BfApprovalMixin._approval_require(self.fiche, "Publier")

    def test_demande_annulee_ne_compte_pas(self):
        demande = self._demande(qui=self.proprio)
        demande.action_cancel()
        BfApprovalMixin._approval_require(self.fiche, "Publier")

    # ------------------------------------------------------------ cibles
    def test_modeles_configurables(self):
        cible = self.env["bf.approval.target"].create({
            "model_id": self.env["ir.model"]._get("res.partner").id})
        self.assertEqual(cible.action_id.binding_model_id.model, "res.partner")
        action = self.env["bf.approval.request"].with_user(
            self.demandeur).action_new_for(self.fiche)
        self.assertEqual(action["context"]["default_res_id"], self.fiche.id)
        with self.refuse(UserError, "one record at a time"):
            self.env["bf.approval.request"].action_new_for(
                self.fiche | self.invitee)
        action_serveur = cible.action_id
        cible.unlink()
        self.assertFalse(action_serveur.exists())

    def test_action_du_menu_pour_qui_lit_seulement(self):
        """Un employé qui ne peut que LIRE la fiche lance quand même l'action
        (sans groupe, Odoo exige l'écriture)."""
        cible = self.env["bf.approval.target"].create({
            "model_id": self.env["ir.model"]._get("res.partner").id})
        self.assertFalse(self.demandeur.has_group("base.group_partner_manager"))
        action = cible.action_id.with_user(self.demandeur).with_context(
            active_model="res.partner", active_id=self.fiche.id,
            active_ids=[self.fiche.id]).run()
        self.assertEqual(action["res_model"], "bf.approval.request")
        self.assertEqual(action["context"]["default_res_id"], self.fiche.id)

    def test_la_cible_ne_se_reecrit_pas(self):
        gestion = new_test_user(
            self.env, "apr_gestion",
            groups="base.group_user,bf_approval.group_bf_approval_manager")
        cible = self.env["bf.approval.target"].create({
            "model_id": self.env["ir.model"]._get("res.partner").id})
        autre = self.env["ir.actions.server"].create({
            "name": "Action d'autrui", "state": "code", "code": "pass",
            "model_id": self.env["ir.model"]._get("res.partner").id})
        with self.refuse(UserError, "Remove this line"):
            cible.with_user(gestion).write({"action_id": autre.id})
        self.assertTrue(autre.exists())

    def test_modeles_exclus(self):
        with self.refuse(UserError, "cannot be enabled"):
            self.env["bf.approval.target"].create({
                "model_id": self.env["ir.model"]._get(
                    "bf.approval.request").id})
        with self.refuse(UserError, "this kind of record"):
            self.env["bf.approval.request"].with_user(self.demandeur).create({
                "name": "x", "res_model": "bf.approval.line", "res_id": 1})
