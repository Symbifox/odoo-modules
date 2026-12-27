"""Destruction : les défauts corrigés, un essai par défaut.

Un essai par constat, qui ROUGIT sans la correction (le numéro du constat est dans le nom
de la classe ou dans la première ligne de l'essai) :

* 1  : une demande qui n'a rien détruit, et dont un document est resté pour une raison qui
       se lève, ne se ferme pas « exécutée » ; une demande d'effacement SUPPRIME quand
       aucune évaluation d'anonymisation valide ne couvre ce qu'elle vise, et le dit AVANT
       l'approbation ; la méthode est figée à l'approbation ;
* 2, 3 : un consentement qui justifie encore quelque chose, et sa preuve, ne se suppriment
       par aucun chemin, `sudo()` compris ;
* 4  : sous « anonymize » aussi, l'entrée scellée dit que le consentement est resté ;
* 5, 17 : une demande dont le seul objet est un consentement retenu est mise en retenue,
       le dit une fois, et avise la personne responsable par UNE tâche ;
* 6  : l'approbation couvre ce qui a été approuvé ;
* 7  : les refus du bouton d'approbation valent pour une écriture directe de l'état ;
* 8  : `create` juge l'enregistrement, pas les valeurs ;
* 9  : la reprise de l'approbateur lit au plus serré ;
* 11 : « très faibles » ;
* 12 : qui approuve ;
* 13 : l'échéance de la tâche Nextcloud est au jour du destinataire ;
* 14, 15 : le modèle couvert existe, l'approbation couvre l'autrice, la date, le cadre, le
       nom et l'évaluation parente, l'intervalle de réévaluation est borné ;
* 18 : l'alerte d'intégrité nomme toutes les entrées rompues et se relance ;
* 19 : le registre ne s'écrit pas à la main, `skip_state_validation` ne vaut que pour le
       système, une demande ne naît pas exécutée, une copie ne garde rien de l'exécution ;
* X1 à X9 : neuf mutants qui survivaient aux essais d'avant.

⚠ Comme le reste du train : aucun essai ne suppose l'état de la base, chacun crée ses
fiches (adresses en `@example.invalid`), et rien ne part (les envois se COMPTENT).
"""
import importlib.util
import os
import re
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import SUPERUSER_ID, fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.privacy_consent.models import privacy_destruction_ops as ops

from .test_destruction_preuve import (
    ETIQUETTE, JOURNAL, JOURNAL_EVALUATION, M_A, M_B, M_C, SocleDestruction, _sans_role_vie_privee,
    evaluation_valide, liberer_les_modeles)


JOURNAL_REGISTRE = "odoo.addons.privacy_consent.models.privacy_destruction_register"
CLE_EFFACEMENT = "privacy_consent.erasure_method_without_assessment"
OCTETS = b"Qm9uam91cg=="


class SocleControle(SocleDestruction):

    def setUp(self):
        super().setUp()
        liberer_les_modeles(self.env)
        self.Param = self.env["ir.config_parameter"].sudo()
        # Les réglages que ces essais lisent sont à leur défaut, quoi qu'en dise la base.
        for cle in (CLE_EFFACEMENT, "privacy_consent.assessment_max_reassessment_months",
                    "privacy_consent.register_integrity_alerted"):
            self.Param.set_param(cle, False)
        self.Campaign = self.env["privacy.destruction.campaign"]
        interne = self.env.ref("base.group_user")
        contacts = self.env.ref("base.group_partner_manager")
        Users = self.env["res.users"].with_context(no_reset_password=True)
        self.second = Users.create({
            "name": "Seconde gestionnaire loi25d", "login": "g2-loi25d@example.invalid",
            "email": "g2-loi25d@example.invalid",
            "groups_id": [(6, 0, [interne.id, contacts.id, self.g_gestion.id])]})
        self.usager = Users.create({
            "name": "Usagère loi25d", "login": "usagere-loi25d@example.invalid",
            "email": "usagere-loi25d@example.invalid",
            "groups_id": [(6, 0, [interne.id, contacts.id])]})

    # -- outils ---------------------------------------------------------------

    @contextmanager
    def _identifiants(self, nombre=3):
        """Compte les appels à l'effacement des identifiants, sans dépendre du module qui
        les porte."""
        appels = []

        def faux(soi, partner):
            appels.append(partner.id)
            return nombre

        with patch.object(type(self.Request), "_destroy_partner_credentials", faux):
            yield appels

    def _executer(self, demande, usager=None):
        """Exécute, et rend le refus en ÉCHEC d'essai (pas en erreur) s'il y en a un."""
        try:
            with self.env.cr.savepoint():
                demande.with_user(usager or self.responsable).action_execute()
        except UserError as refus:
            self.fail("l'exécution est refusée : %s" % refus)

    def _refus(self, geste, *fragments):
        """Le geste est refusé (UserError) et rien de ce qu'il a fait ne reste."""
        with self.assertRaises(UserError) as refus, self.env.cr.savepoint():
            geste()
        for fragment in fragments:
            self.assertIn(fragment, str(refus.exception))
        self.env.invalidate_all()
        return str(refus.exception)

    def _effacement(self, classifications=None, calendrier=None, consentement=None, **extra):
        """Une demande de droit à l'effacement EN ATTENTE, sans politique."""
        vals = {
            "request_type": "erasure_right",
            "partner_id": self.personne.id,
            "trigger_date": fields.Datetime.now(),
            "scheduled_date": fields.Date.today(),
        }
        if classifications:
            vals["classification_ids"] = [(6, 0, classifications.ids)]
        if calendrier:
            vals["retention_calendar_id"] = calendrier.id
        if consentement:
            vals["consent_id"] = consentement.id
        vals.update(extra)
        return self.Request.create(vals)

    def _entrees(self, demande):
        return self.Register.search([("destruction_request_id", "=", demande.id)])

    def _vals(self, consentement):
        """De quoi créer une demande sur ce consentement, sans passer par `_demande`."""
        return {
            "consent_id": consentement.id, "policy_id": self.politique.id,
            "trigger_date": fields.Datetime.now(), "scheduled_date": fields.Date.today()}

    def _cron(self, passes=1):
        for _passe in range(passes):
            with mute_logger(JOURNAL):
                self.Request.cron_process_scheduled_destructions()
        self.env.flush_all()


# ---------------------------------------------------------------------------
# 1 : rien détruit, rien certifié ; l'effacement supprime faute d'évaluation
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestControleEffacement(SocleControle):

    def setUp(self):
        super().setUp()
        self.anonymise = self._calendrier("R1Dloi25A", "anonymize")

    # -- 1 (a) ----------------------------------------------------------------

    def test_rien_detruit_faute_d_evaluation_la_demande_leve_et_reste_approuvee(self):
        piece = self._piece()
        demande = self._demande_documentaire(
            self._classer(piece, self.anonymise), self.anonymise)
        message = self._refus(
            lambda: demande.with_user(self.responsable).action_execute(),
            "destroyed nothing", "stays approved",
            "no anonymization assessment covers this model")
        self.assertIn(demande.certificate_number, message)
        self.assertEqual(demande.state, "approved")
        self.assertFalse(demande.executed_at)
        self.assertFalse(demande.certificate_content,
                         "un certificat de destruction à zéro document détruit est émis")
        self.assertFalse(demande.verification_hash)
        self.assertFalse(self._entrees(demande))
        self.assertEqual(piece.datas, OCTETS)
        # Le jour où l'évaluation est approuvée, la même demande s'exécute.
        evaluation_valide(self.env, "ir.attachment", self.responsable)
        self._executer(demande)
        self.assertEqual(demande.state, "executed")
        self.assertFalse(piece.datas)
        self.assertEqual(demande.held_back_count, 0)

    def test_une_partie_detruite_la_demande_se_ferme_et_nomme_le_reste(self):
        """Une destruction partielle EST une destruction : le certificat nomme le reste."""
        evaluation_valide(self.env, "ir.attachment", self.responsable)
        piece = self._piece()
        contact = self.env["res.partner"].create({
            "name": "Non couvert loi25d", "email": "non-couvert-loi25d@example.invalid"})
        classes = self._classer(piece, self.anonymise) | self._classer(contact, self.anonymise)
        demande = self._demande_documentaire(classes, self.anonymise)
        self._executer(demande)
        self.assertEqual(demande.state, "executed")
        self.assertEqual((demande.destroyed_count, demande.skipped_count), (1, 1))
        self.assertEqual(demande.held_back_count, 1)
        self.assertEqual(contact.name, "Non couvert loi25d")
        self.assertIn("NOT destroyed: 1", demande.certificate_content)

    def test_le_travail_planifie_ne_redit_pas_le_meme_echec_chaque_nuit(self):
        piece = self._piece()
        demande = self._demande_documentaire(
            self._classer(piece, self.anonymise), self.anonymise)
        self._cron(3)
        demande.invalidate_recordset()
        self.assertEqual(demande.state, "approved",
                         "la demande se ferme « exécutée » sans avoir rien détruit")
        self.assertEqual(piece.datas, OCTETS)
        self.assertEqual(len(self._messages(demande, "Échec de l'exécution")), 1,
                         "le même échec est redit à chaque passage")
        self.assertTrue((demande.job_block_logged or "").startswith("failed:"))
        # L'évaluation approuvée, le travail exécute, et la mémoire de l'échec tombe.
        evaluation_valide(self.env, "ir.attachment", self.responsable)
        self._cron()
        demande.invalidate_recordset()
        self.assertEqual(demande.state, "executed")
        self.assertFalse(piece.datas)
        self.assertFalse(demande.job_block_logged)

    def test_un_autre_echec_se_dit_lui_aussi_une_fois(self):
        """La mémoire porte sur la RAISON : une raison neuve s'écrit."""
        piece = self._piece()
        demande = self._demande_documentaire(
            self._classer(piece, self.anonymise), self.anonymise)
        self._cron(2)
        self.assertEqual(len(self._messages(demande, "Échec de l'exécution")), 1)
        classe = type(self.Request)

        def autre_panne(soi, methode):
            raise UserError("Panne d'essai loi25d")

        with patch.object(classe, "_execute_destruction", autre_panne):
            self._cron(2)
        self.assertEqual(len(self._messages(demande, "Échec de l'exécution")), 2)
        self.assertEqual(len(self._messages(demande, "Panne d'essai loi25d")), 1)

    # -- 1 (b) ----------------------------------------------------------------

    def test_un_effacement_sans_evaluation_supprime_au_lieu_de_ne_rien_faire(self):
        piece = self._piece()
        classe = self._classer(piece, self.anonymise, sujet=self.personne)
        demande = self._effacement(classe, self.anonymise)
        demande.with_user(self.gestionnaire).action_approve()
        with self._identifiants(nombre=0):
            self._executer(demande)
        self.assertFalse(piece.exists(),
                         "le droit à l'effacement se ferme sans avoir rien effacé")
        self.assertEqual(demande.state, "executed")
        self.assertEqual(demande.destruction_method_used, "delete")
        self.assertEqual(demande.approved_method, "delete")
        self.assertEqual((demande.destroyed_count, demande.skipped_count), (1, 0))
        entree = self._entrees(demande)
        self.assertEqual(entree.destruction_method, "delete")

    def test_l_ecran_le_dit_avant_l_approbation(self):
        piece = self._piece()
        classe = self._classer(piece, self.anonymise, sujet=self.personne)
        demande = self._effacement(classe, self.anonymise)
        self.assertEqual(demande.state, "pending")
        self.assertEqual(demande.planned_method, "delete")
        self.assertFalse(demande.approved_method)
        for fragment in ("No valid anonymization assessment covers these documents",
                         "Attachment", "DELETED, not anonymized",
                         "have an anonymization assessment approved first"):
            self.assertIn(fragment, demande.method_notice)
        # Le bandeau est sur la fiche, pas seulement dans le modèle.
        vue = self.Request.get_view(
            self.env.ref("privacy_consent.privacy_destruction_request_view_form").id, "form")
        self.assertRegex(vue["arch"], r'alert-warning[^>]*invisible="not method_notice"')
        self.assertIn('name="planned_method"', vue["arch"])
        # Une demande qui n'est pas un effacement garde sa méthode et n'a pas de bandeau.
        autre = self._piece("autre-loi25d.txt")
        documentaire = self.Request.create({
            "request_type": "document", "retention_calendar_id": self.anonymise.id,
            "classification_ids": [(6, 0, self._classer(autre, self.anonymise).ids)],
            "trigger_date": fields.Datetime.now(), "scheduled_date": fields.Date.today()})
        self.assertEqual(documentaire.planned_method, "anonymize")
        self.assertFalse(documentaire.method_notice)

    def test_un_effacement_couvert_par_une_evaluation_anonymise(self):
        evaluation_valide(self.env, "ir.attachment", self.responsable)
        piece = self._piece()
        classe = self._classer(piece, self.anonymise, sujet=self.personne)
        demande = self._effacement(classe, self.anonymise)
        self.assertEqual(demande.planned_method, "anonymize")
        self.assertFalse(demande.method_notice)
        demande.with_user(self.gestionnaire).action_approve()
        self.assertEqual(demande.approved_method, "anonymize")
        with self._identifiants(nombre=0):
            self._executer(demande)
        self.assertTrue(piece.exists())
        self.assertFalse(piece.datas)
        self.assertEqual(demande.destruction_method_used, "anonymize")

    def test_un_seul_modele_non_couvert_et_la_demande_supprime(self):
        """Une demande applique UNE méthode : un modèle sans évaluation suffit."""
        evaluation_valide(self.env, "ir.attachment", self.responsable)
        piece = self._piece()
        contact = self.env["res.partner"].create({
            "name": "Fiche non couverte loi25d", "email": "fiche-loi25d@example.invalid"})
        classes = (self._classer(piece, self.anonymise, sujet=self.personne)
                   | self._classer(contact, self.anonymise, sujet=self.personne))
        demande = self._effacement(classes, self.anonymise)
        self.assertEqual(demande.planned_method, "delete")
        self.assertIn("Contact", demande.method_notice)
        self.assertNotIn("Attachment", demande.method_notice,
                         "le bandeau nomme un modèle qui est couvert")

    def test_une_evaluation_d_une_autre_societe_ne_couvre_pas_l_effacement(self):
        autre_societe = self.env["res.company"].create({"name": "Autre société loi25d R1"})
        self.responsable.sudo().write({"company_ids": [(4, autre_societe.id)]})
        evaluation_valide(self.env, "ir.attachment", self.responsable, societe=autre_societe)
        piece = self._piece()
        demande = self._effacement(
            self._classer(piece, self.anonymise, sujet=self.personne), self.anonymise)
        self.assertEqual(demande.company_id, self.env.company)
        self.assertEqual(demande.planned_method, "delete")

    def test_un_effacement_sans_document_supprime_le_consentement(self):
        """Ce qui reste à détruire est le consentement, qui ne s'anonymise pas."""
        consentement = self._consentement()
        demande = self._effacement(consentement=consentement)
        self.assertEqual(demande.planned_method, "delete")
        self.assertIn("a consent cannot be anonymized", demande.method_notice)
        demande.with_user(self.gestionnaire).action_approve()
        with self._identifiants(nombre=0):
            self._executer(demande)
        self.assertFalse(consentement.exists())

    def test_le_reglage_garde_l_anonymisation_et_l_execution_est_alors_refusee(self):
        """Où le défaut se règle : un paramètre système. « anonymize » : rien ne se supprime
        à la place, et rien ne se ferme sans évaluation."""
        self.Param.set_param(CLE_EFFACEMENT, "anonymize")
        piece = self._piece()
        demande = self._effacement(
            self._classer(piece, self.anonymise, sujet=self.personne), self.anonymise)
        self.assertEqual(demande.planned_method, "anonymize")
        self.assertIn("nothing will be anonymized", demande.method_notice)
        self.assertIn("refused until an anonymization assessment is approved",
                      demande.method_notice)
        demande.with_user(self.gestionnaire).action_approve()
        self.assertEqual(demande.approved_method, "anonymize")
        with self._identifiants(nombre=0):
            self._refus(lambda: demande.with_user(self.responsable).action_execute(),
                        "destroyed nothing")
        self.assertEqual(demande.state, "approved")
        self.assertTrue(piece.exists() and piece.datas == OCTETS)
        # Toute autre valeur que « anonymize » vaut le défaut.
        self.Param.set_param(CLE_EFFACEMENT, "n'importe quoi")
        seconde = self._effacement(
            self._classer(self._piece("b-loi25d.txt"), self.anonymise, sujet=self.personne),
            self.anonymise)
        self.assertEqual(seconde.planned_method, "delete")

    def test_la_methode_est_figee_a_l_approbation(self):
        consentement = self._consentement()
        demande = self._approuvee(consentement)
        # La politique change APRÈS l'approbation : ce qui a été approuvé, c'est « supprimer ».
        self.politique.destruction_method = "anonymize"
        self._executer(demande)
        self.assertFalse(consentement.exists(),
                         "la méthode a changé entre l'approbation et l'exécution")
        self.assertEqual(demande.destruction_method_used, "delete")
        self.assertEqual(demande.approved_method, "delete")

    def test_une_nouvelle_approbation_reprend_la_methode_du_jour(self):
        demande = self._approuvee(self._consentement())
        self.assertEqual(demande.approved_method, "delete")
        self.politique.destruction_method = "archive"
        self.assertEqual(demande.planned_method, "delete", "l'écran oublie ce qui est approuvé")
        demande.with_user(self.gestionnaire).action_back_to_pending()
        self.assertFalse(demande.approved_method)
        self.assertEqual(demande.planned_method, "archive")
        demande.with_user(self.gestionnaire).action_approve()
        self.assertEqual(demande.approved_method, "archive")

    def test_la_methode_approuvee_ne_s_ecrit_pas_a_la_main(self):
        demande = self._approuvee(self._consentement())
        self._refus(lambda: demande.with_user(self.gestionnaire).write(
            {"approved_method": "archive"}), "cannot be set by hand")
        self._refus(lambda: self.Request.with_user(self.gestionnaire).create(dict(
            self._vals(self._consentement()), approved_method="archive")),
            "cannot be set by hand")
        self.assertEqual(demande.approved_method, "delete")

    # -- 4 --------------------------------------------------------------------

    def test_sous_anonymize_l_entree_dit_que_le_consentement_est_reste(self):
        consentement = self._consentement()
        evaluation_valide(self.env, "ir.attachment", self.responsable)
        piece = self._piece()
        demande = self._effacement(
            self._classer(piece, self.anonymise, sujet=self.personne), self.anonymise,
            consentement=consentement)
        demande.with_user(self.gestionnaire).action_approve()
        with self._identifiants(nombre=0):
            self._executer(demande)
        self.assertEqual(demande.destruction_method_used, "anonymize")
        self.assertTrue(consentement.exists())
        self.assertFalse(demande.consent_applied)
        entree = self._entrees(demande)
        self.assertEqual(len(entree), 1)
        self.assertIn("Consent NOT destroyed", entree.document_description)
        self.assertNotIn("Consentement :", entree.document_description,
                         "l'entrée scellée nomme le consentement comme s'il avait été atteint")
        self.assertFalse(entree.res_name, "l'entrée garde le nom du consentement pour cible")
        self.assertFalse(entree.res_model)
        self.assertNotIn(self.finalite.name, entree.pi_categories or "",
                         "l'entrée cite la finalité du consentement resté en place")
        self.assertTrue(self.Register._request_kept_its_consent(demande))


# ---------------------------------------------------------------------------
# 2, 3 : la preuve tient au plus bas
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestControlePreuveAuPlusBas(SocleControle):

    def _preuve(self, consentement):
        return self.env["privacy.consent.evidence"].create({
            "consent_id": consentement.id, "evidence_type": "verbal_note",
            "note": "Preuve d'essai loi25d"})

    def test_supprimer_un_consentement_qui_justifie_est_refuse_meme_sous_sudo(self):
        consentement = self._consentement()
        preuve = self._preuve(consentement)
        with self._justifie(consentement):
            for nom, geste in (
                    ("une gestionnaire", lambda: consentement.with_user(self.gestionnaire).unlink()),
                    ("sudo", lambda: consentement.sudo().unlink()),
                    ("le compte système", lambda: consentement.with_user(SUPERUSER_ID).unlink()),
                    ("la primitive", lambda: ops.destroy_record(consentement, "delete")),
                    ("la primitive, effacement sûr",
                     lambda: ops.destroy_record(consentement, "secure_wipe"))):
                with self.subTest(chemin=nom):
                    message = self._refus(geste, "is not deleted", ETIQUETTE)
                    self.assertIn("still the proof for", message)
                    self.assertTrue(consentement.exists(), "supprimé par : %s" % nom)
                    self.assertTrue(preuve.exists())
        # Le refus est le sien, que les exécutants reconnaissent.
        with self._justifie(consentement):
            with self.assertRaises(ops.ProofRetained), self.env.cr.savepoint():
                consentement.sudo().unlink()
        # Quand il ne justifie plus rien, il se supprime comme avant.
        consentement.sudo().unlink()
        self.assertFalse(consentement.exists())
        self.assertFalse(preuve.exists())

    def test_la_preuve_d_un_consentement_garde_ne_se_supprime_pas(self):
        consentement = self._consentement()
        preuve = self._preuve(consentement)
        with self._justifie(consentement):
            for nom, geste in (
                    ("sudo", lambda: preuve.sudo().unlink()),
                    ("la primitive", lambda: ops.destroy_record(preuve, "delete"))):
                with self.subTest(chemin=nom):
                    self._refus(geste, "The evidence of consent", "is not deleted", ETIQUETTE)
                    self.assertTrue(preuve.exists(), "supprimée par : %s" % nom)
        preuve.sudo().unlink()
        self.assertFalse(preuve.exists())

    def test_un_lot_dont_un_seul_justifie_est_refuse_en_entier(self):
        retenu = self._consentement()
        libre = self._consentement(personne=self.env["res.partner"].create({
            "name": "Libre R1 loi25d", "email": "libre-r1-loi25d@example.invalid"}))
        with self._justifie(retenu):
            self._refus(lambda: (retenu | libre).sudo().unlink(), ETIQUETTE)
        self.assertTrue(retenu.exists() and libre.exists())

    def test_une_demande_documentaire_qui_classe_un_consentement_retenu_le_laisse(self):
        consentement = self._consentement()
        piece = self._piece()
        calendrier = self._calendrier("R1Dloi25P", "delete")
        classes = (self._classer(consentement, calendrier, sujet=self.personne)
                   | self._classer(piece, calendrier, sujet=self.personne))
        demande = self._demande_documentaire(classes, calendrier)
        with self._justifie(consentement):
            self._executer(demande)
        self.assertTrue(consentement.exists(),
                        "une demande documentaire supprime la preuve qu'elle classe")
        self.assertFalse(piece.exists())
        self.assertEqual(demande.state, "executed")
        self.assertEqual((demande.destroyed_count, demande.skipped_count), (1, 1))
        self.assertEqual(demande.held_back_count, 1)
        self.assertIn("non détruit, retenu", demande.execution_log)
        self.assertIn(ETIQUETTE, demande.execution_log)
        self.assertNotIn("destruction en échec", demande.execution_log,
                         "la retenue est consignée comme une panne")
        self.assertIn("NOT destroyed: 1", demande.certificate_content)
        self.assertFalse(self.Register.search([
            ("res_model", "=", "privacy.consent"), ("res_id", "=", consentement.id)]))

    def test_seule_la_preuve_retenue_visee_la_demande_leve_et_reste_approuvee(self):
        """Un effacement qui ne vise que la preuve d'un consentement gardé : elle reste, et
        aucun certificat ne dit le contraire."""
        consentement = self._consentement()
        preuve = self._preuve(consentement)
        calendrier = self._calendrier("R1Dloi25E", "delete")
        demande = self._effacement(
            self._classer(preuve, calendrier, sujet=self.personne), calendrier,
            consentement=consentement, policy_id=self.politique.id)
        demande.with_user(self.gestionnaire).action_approve()
        with self._justifie(consentement), self._identifiants(nombre=0):
            self._refus(lambda: demande.with_user(self.responsable).action_execute(),
                        "destroyed nothing", "non détruit, retenu")
        self.assertTrue(preuve.exists(), "la preuve d'un consentement gardé est détruite")
        self.assertTrue(consentement.exists())
        self.assertEqual(demande.state, "approved")
        self.assertFalse(self._entrees(demande))

    def test_une_campagne_laisse_le_consentement_retenu_et_le_dit(self):
        consentement = self._consentement()
        calendrier = self._calendrier("R1Dloi25C", "delete")
        self._classer(consentement, calendrier, sujet=self.personne)
        campagne = self.Campaign.create({
            "name": "Campagne R1 loi25d", "retention_calendar_id": calendrier.id,
            "cutoff_date": fields.Date.today() + timedelta(days=1)})
        campagne.action_scan()
        ligne = campagne.line_ids.filtered(
            lambda l: l.res_model == "privacy.consent" and l.res_id == consentement.id)
        self.assertEqual(len(ligne), 1)
        campagne.with_user(self.responsable).action_approve()
        with self._justifie(consentement):
            campagne.with_user(self.responsable).action_execute()
        self.assertTrue(consentement.exists(), "une campagne supprime la preuve qu'elle classe")
        self.assertEqual(ligne.state, "skipped", "la retenue est consignée comme une panne")
        self.assertIn("Non détruit, retenu", ligne.error_message)
        self.assertIn(ETIQUETTE, ligne.error_message)
        self.assertFalse(ligne.register_entry_id)

    def test_les_deux_aides_ne_disent_plus_le_contraire(self):
        aide = self.Consent._fields["destruction_hold_reason"].help
        self.assertIn("cannot be deleted", aide)
        self.assertIn("by hand", aide)
        aide = self.Request._fields["justification_hold"].help
        self.assertIn("cannot be deleted, by this request or by any other path", aide)


# ---------------------------------------------------------------------------
# 5, 17 : la retenue se dit une fois, à quelqu'un
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestControleRetenue(SocleControle):

    def test_un_effacement_dont_le_seul_objet_est_un_consentement_retenu_est_en_retenue(self):
        consentement = self._consentement()
        demande = self._effacement(consentement=consentement, policy_id=self.politique.id)
        self.assertFalse(demande._privacy_hold_reason())
        demande.with_user(self.gestionnaire).action_approve()
        with self._justifie(consentement):
            self.assertEqual(demande._privacy_hold_reason(), ETIQUETTE,
                             "la demande n'est pas en retenue : elle échouera chaque nuit")
            self._cron()
            apres_un = self._envois()
            self._cron(2)
            self.assertEqual(demande.state, "approved")
            self.assertFalse(self._messages(demande, "Échec de l'exécution"),
                             "le refus revient en échec à chaque passage")
            self.assertEqual(len(self._messages(demande, "Request on hold")), 1)
            self.assertEqual(len(self._taches(demande)), 1)
            self.assertEqual(self._envois(), apres_un, "les passages suivants envoient encore")
            # Le bouton dit la même chose, avant d'avoir touché à quoi que ce soit.
            self._refus(lambda: demande.with_user(self.responsable).action_execute(),
                        "cannot be executed", ETIQUETTE)
        self.assertTrue(consentement.exists())
        # La retenue tombe : le travail exécute.
        with self._identifiants(nombre=0):
            self._cron()
        demande.invalidate_recordset()
        self.assertEqual(demande.state, "executed")
        self.assertFalse(consentement.exists())
        self.assertFalse(demande.hold_activity_id)

    def test_un_effacement_qui_a_autre_chose_a_detruire_n_est_pas_retenu(self):
        consentement = self._consentement()
        calendrier = self._calendrier("R1Dloi25H", "delete")
        piece = self._piece()
        demande = self._effacement(
            self._classer(piece, calendrier, sujet=self.personne), calendrier,
            consentement=consentement, policy_id=self.politique.id)
        with self._justifie(consentement):
            self.assertFalse(demande._privacy_hold_reason())
            self.assertEqual(demande.justification_hold, ETIQUETTE,
                             "l'écran ne dit plus ce que le consentement justifie")

    def test_des_identifiants_a_effacer_suffisent_a_ne_pas_retenir(self):
        consentement = self._consentement()
        demande = self._effacement(consentement=consentement, policy_id=self.politique.id)
        classe = type(self.Request)
        with self._justifie(consentement):
            self.assertEqual(demande._privacy_hold_reason(), ETIQUETTE)
            with patch.object(classe, "_privacy_partner_credentials",
                              lambda soi, partner: self.personne):
                self.assertFalse(demande._privacy_hold_reason())

    def test_une_retenue_avise_la_personne_responsable_par_une_tache_une_fois(self):
        consentement = self._consentement()
        demande = self._demande(consentement)
        avant = self._envois()
        with self._justifie(consentement):
            self._cron()
            tache = self._taches(demande)
            self.assertEqual(len(tache), 1, "personne n'est avisé de la retenue")
            self.assertEqual(tache.user_id, self.responsable)
            self.assertEqual(tache, demande.hold_activity_id)
            self.assertEqual(tache.summary, "Destruction request on hold")
            self.assertIn(ETIQUETTE, tache.note)
            self.assertEqual(tache.date_deadline, fields.Date.context_today(
                self.Request.with_context(tz=self.responsable.tz or "UTC")))
            apres_un = self._envois()
            self.assertNotEqual(apres_un, avant, "la tâche n'avise pas sa destinataire")
            self.assertEqual(len(self._messages(demande, "Request on hold")), 1)
            # Cochée par la responsable : elle ne revient pas tant que la retenue dure.
            # (Cocher une tâche écrit au fil qu'elle est faite, avec son texte.)
            tache.action_done()
            au_fil = len(self._messages(demande, "Request on hold"))
            apres_un = self._envois()
            self._cron(3)
            self.assertFalse(self._taches(demande), "la tâche revient à chaque passage")
            self.assertEqual(self._envois(), apres_un)
            self.assertEqual(len(self._messages(demande, "Request on hold")), au_fil,
                             "le motif est redit au fil à chaque passage")
        # La retenue tombe : la tâche d'approbation vient, à quelqu'un qui peut approuver.
        self._cron()
        approbation = self._taches(demande)
        self.assertEqual(len(approbation), 1)
        self.assertEqual(approbation.summary, "Demande de destruction en attente d'approbation")
        self.assertFalse(demande.hold_activity_id)

    def test_la_tache_de_retenue_encore_ouverte_part_quand_la_retenue_tombe(self):
        consentement = self._consentement()
        demande = self._demande(consentement)
        with self._justifie(consentement):
            self._cron()
            tache = demande.hold_activity_id
            self.assertTrue(tache)
        # Approuvée à la main une fois la retenue tombée : la tâche n'a plus rien de vrai.
        demande.with_user(self.gestionnaire).action_approve()
        self.assertFalse(tache.exists(), "la tâche de retenue reste après l'approbation")
        self.assertFalse(demande.hold_activity_id)

    def test_sans_personne_a_aviser_la_retenue_se_redit_au_passage_suivant(self):
        consentement = self._consentement()
        demande = self._demande(consentement)
        self.responsable.active = False
        self.gestionnaire.active = False
        self.second.active = False
        self.env.ref("base.user_admin").sudo().write(
            {"groups_id": _sans_role_vie_privee(self.env, self.g_officier, self.g_gestion)})
        with self._justifie(consentement):
            with self.assertLogs(JOURNAL, level="WARNING") as journal:
                self.Request.cron_process_scheduled_destructions()
            self.assertTrue(any("nobody can be told" in ligne for ligne in journal.output))
            self.assertFalse(demande.job_block_logged, "la retenue est tenue pour dite")
            self.assertFalse(self._taches(demande))
            self.assertFalse(self._messages(demande, "Request on hold"))
            self.responsable.active = True
            self._cron()
            self.assertEqual(self._taches(demande).user_id, self.responsable)
            self.assertEqual(demande.job_block_logged, "hold")


# ---------------------------------------------------------------------------
# 6, 7, 12 : l'approbation
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestControleApprobation(SocleControle):

    def _autre_consentement(self, nom="Autre R1 loi25d"):
        autre = self.env["res.partner"].create({
            "name": nom, "email": "%s@example.invalid" % nom.lower().replace(" ", "-")})
        return self._consentement(statut="granted", personne=autre)

    # -- 6 --------------------------------------------------------------------

    def test_la_liste_de_ce_que_l_approbation_couvre_tient_en_un_endroit(self):
        self.assertEqual(set(self.Request._APPROVAL_COVERS), {
            "consent_id", "partner_id", "request_type", "classification_ids",
            "policy_id", "retention_calendar_id", "company_id"})
        self.assertEqual(set(self.Request._APPROVAL_FIELDS),
                         {"approved_by_id", "approved_at", "approved_method"})

    def test_une_demande_approuvee_ne_change_plus_de_cible(self):
        demande = self._approuvee(self._consentement())
        approuvee_le = demande.approved_at
        autre = self._autre_consentement()
        calendrier = self._calendrier("R1Dloi25T", "delete")
        politique = self.env["privacy.retention.policy"].create({
            "purpose_id": self.env["privacy.purpose"].create({
                "code": "Tloi25DR1", "name": "Seconde finalité loi25d",
                "plain_language_summary": "Essai loi25d."}).id,
            "retention_days": 5, "trigger_on": "both", "destruction_method": "archive"})
        societe = self.env["res.company"].create({"name": "Société R1 loi25d"})
        classe = self._classer(self._piece(), calendrier)
        ecritures = {
            "consent_id": autre.id,
            "partner_id": autre.subject_partner_id.id,
            "request_type": "erasure_right",
            "classification_ids": [(6, 0, classe.ids)],
            "policy_id": politique.id,
            "retention_calendar_id": calendrier.id,
            "company_id": societe.id,
        }
        self.assertEqual(set(ecritures), set(self.Request._APPROVAL_COVERS))
        for champ, valeur in ecritures.items():
            with self.subTest(champ=champ):
                avant = demande.read([champ])[0][champ]
                self._refus(
                    lambda: demande.with_user(self.second).write({champ: valeur}),
                    "is approved", "Send the request back to pending")
                self.assertEqual(demande.read([champ])[0][champ], avant,
                                 "%s a changé sous l'approbation" % champ)
                # `sudo()` ne lève pas ce refus : c'est l'approbation qui est en jeu.
                self._refus(lambda: demande.sudo().write({champ: valeur}), "is approved")
        self.assertEqual(demande.state, "approved")
        self.assertEqual(demande.approved_by_id, self.gestionnaire)
        self.assertEqual(demande.approved_at, approuvee_le)
        # Ce que l'approbation ne couvre pas s'écrit toujours.
        demande.with_user(self.second).write({"notes": "Note d'essai loi25d"})
        self.assertEqual(demande.notes, "Note d'essai loi25d")

    def test_le_cas_mesure_une_autre_personne_ne_peut_plus_devier_la_demande(self):
        approuve = self._consentement()
        demande = self._approuvee(approuve)
        en_vigueur = self._autre_consentement("Déviée R1 loi25d")
        self._refus(lambda: demande.with_user(self.second).write({
            "consent_id": en_vigueur.id, "partner_id": en_vigueur.subject_partner_id.id,
            "request_type": "erasure_right"}), "Send the request back to pending")
        with self._identifiants(nombre=3) as appels:
            self._cron()
        self.assertTrue(en_vigueur.exists(),
                        "le consentement en vigueur d'une autre personne est détruit")
        self.assertEqual(appels, [], "les identifiants d'une autre personne sont effacés")
        self.assertFalse(approuve.exists(), "ce qui avait été approuvé n'est pas exécuté")

    def test_le_retour_en_attente_vide_l_approbation_et_le_dit(self):
        demande = self._approuvee(self._consentement())
        autre = self._autre_consentement()
        demande.with_user(self.second).action_back_to_pending()
        self.assertEqual(demande.state, "pending")
        self.assertFalse(demande.approved_by_id)
        self.assertFalse(demande.approved_at)
        self.assertFalse(demande.approved_method)
        trace = self._messages(demande, "Sent back to pending")
        self.assertEqual(len(trace), 1)
        self.assertIn("Seconde gestionnaire loi25d", trace.body)
        self.assertIn("Gestionnaire loi25d", trace.body)
        # En attente, la cible se change ; puis la demande se fait approuver de nouveau.
        demande.with_user(self.second).write({
            "consent_id": autre.id, "partner_id": autre.subject_partner_id.id})
        demande.with_user(self.second).action_approve()
        self.assertEqual(demande.approved_by_id, self.second)
        self.assertEqual(demande.consent_id, autre)

    def test_renvoyer_en_attente_et_changer_la_cible_d_une_seule_ecriture(self):
        demande = self._approuvee(self._consentement())
        autre = self._autre_consentement()
        demande.with_user(self.second).write({"state": "pending", "consent_id": autre.id})
        self.assertEqual(demande.state, "pending")
        self.assertEqual(demande.consent_id, autre)
        self.assertFalse(demande.approved_by_id)

    def test_approuver_et_changer_la_cible_d_une_seule_ecriture_est_refuse(self):
        demande = self._demande(self._consentement())
        autre = self._autre_consentement()
        self._refus(lambda: demande.with_user(self.gestionnaire).write(
            {"state": "approved", "consent_id": autre.id}), "changed first and approved after")
        self.assertEqual(demande.state, "pending")
        self.assertFalse(demande.approved_by_id)

    def test_seule_une_demande_approuvee_se_renvoie_en_attente(self):
        demande = self._demande(self._consentement())
        self._refus(lambda: demande.with_user(self.gestionnaire).action_back_to_pending(),
                    "Only approved requests")
        approuvee = self._approuvee(self._consentement(personne=self.env["res.partner"].create({
            "name": "Exécutée R1 loi25d", "email": "executee-r1-loi25d@example.invalid"})))
        self._executer(approuvee)
        self._refus(lambda: approuvee.with_user(self.gestionnaire).action_back_to_pending(),
                    "Only approved requests")
        self._refus(lambda: approuvee.with_user(self.gestionnaire).write({"state": "pending"}),
                    "Invalid state transition")

    # -- 7 --------------------------------------------------------------------

    def test_ecrire_l_etat_approuve_rencontre_le_refus_de_la_retenue(self):
        consentement = self._consentement()
        demande = self._demande(consentement)
        with self._justifie(consentement):
            self._refus(lambda: demande.with_user(self.gestionnaire).write({"state": "approved"}),
                        "cannot be approved", ETIQUETTE)
            self.assertEqual(demande.state, "pending")
            self.assertFalse(demande.approved_by_id)
            # Née approuvée : le même refus.
            self._refus(lambda: self.Request.with_user(self.gestionnaire).create(dict(
                self._vals(consentement), state="approved")), "cannot be approved", ETIQUETTE)
        demande.with_user(self.gestionnaire).write({"state": "approved"})
        self.assertEqual(demande.approved_by_id, self.gestionnaire)

    def test_ecrire_l_etat_approuve_rencontre_le_refus_de_la_seconde_demande(self):
        calendrier = self._calendrier("R1Dloi25S", "delete")
        classe = self._classer(self._piece(), calendrier)
        premiere = self._demande_documentaire(classe, calendrier)
        seconde = self.Request.create({
            "request_type": "document", "classification_ids": [(6, 0, classe.ids)],
            "retention_calendar_id": calendrier.id,
            "trigger_date": fields.Datetime.now(), "scheduled_date": fields.Date.today()})
        self._refus(lambda: seconde.with_user(self.gestionnaire).write({"state": "approved"}),
                    "already approved request", premiere.certificate_number)
        self.assertEqual(seconde.state, "pending")
        self._refus(lambda: self.Request.with_user(self.gestionnaire).create({
            "request_type": "document", "classification_ids": [(6, 0, classe.ids)],
            "retention_calendar_id": calendrier.id, "state": "approved",
            "trigger_date": fields.Datetime.now(), "scheduled_date": fields.Date.today()}),
            "already approved request")

    def test_ecrire_l_etat_approuve_demande_le_groupe(self):
        demande = self._demande(self._consentement())
        self._refus(lambda: demande.with_user(self.usager).sudo().write({"state": "approved"}),
                    "Only a privacy manager or officer")
        self.assertEqual(demande.state, "pending")

    # -- 12 -------------------------------------------------------------------

    def test_le_compte_systeme_n_approuve_pas_la_demande_d_une_personne(self):
        demande = self.Request.with_user(self.gestionnaire).create(
            self._vals(self._consentement()))
        self.assertEqual(demande.create_uid, self.gestionnaire)
        for nom, geste in (
                ("le bouton", lambda: demande.with_user(SUPERUSER_ID).action_approve()),
                ("l'écriture", lambda: demande.with_user(SUPERUSER_ID).write({"state": "approved"}))):
            with self.subTest(chemin=nom):
                self._refus(geste, "the system account does not approve it")
                self.assertEqual(demande.state, "pending")
        # Ce que le système a soumis lui-même, il peut l'approuver.
        du_systeme = self._demande(self._consentement(personne=self.env["res.partner"].create({
            "name": "Du système R1 loi25d", "email": "du-systeme-r1-loi25d@example.invalid"})))
        self.assertEqual(du_systeme.create_uid.id, SUPERUSER_ID)
        du_systeme.with_user(SUPERUSER_ID).action_approve()
        self.assertEqual(du_systeme.approved_by_id.id, SUPERUSER_ID)

    def test_sudo_ne_donne_pas_le_droit_d_approuver(self):
        """`with_user(u).sudo()` : les droits d'accès sont levés, la personne reste."""
        demande = self._demande(self._consentement())
        self._refus(lambda: demande.with_user(self.usager).sudo().action_approve(),
                    "Only a privacy manager or officer")
        self.assertEqual(demande.state, "pending")
        self.assertFalse(demande.approved_by_id)

        calendrier = self._calendrier("R1Dloi25U", "delete")
        self._classer(self._piece(), calendrier)
        campagne = self.Campaign.create({
            "name": "Campagne sudo loi25d", "retention_calendar_id": calendrier.id,
            "cutoff_date": fields.Date.today() + timedelta(days=1)})
        campagne.action_scan()
        self._refus(lambda: campagne.with_user(self.gestionnaire).sudo().action_approve(),
                    "Only the privacy officer")
        self.assertFalse(campagne.approved_by_id)
        self.assertNotEqual(campagne.state, "approved")

        evaluation = evaluation_valide(self.env, M_A, self.responsable)
        evaluation.sudo().write({"approved_by_id": False, "approval_date": False})
        self._refus(lambda: evaluation.with_user(self.gestionnaire).sudo().action_approve(),
                    "Only the privacy officer")
        self.assertFalse(evaluation.approved_by_id)

    def test_le_compte_qui_a_approuve_ne_se_supprime_pas_sous_son_approbation(self):
        for modele in ("privacy.destruction.request", "privacy.destruction.campaign",
                       "privacy.anonymization.assessment"):
            with self.subTest(modele=modele):
                champ = self.env[modele]._fields["approved_by_id"]
                self.assertEqual(champ.ondelete, "restrict")
                # Et en base : c'est la contrainte qui tient, pas la déclaration.
                self.env.cr.execute(
                    """SELECT c.confdeltype FROM pg_constraint c
                         JOIN pg_class t ON t.oid = c.conrelid
                         JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(c.conkey)
                        WHERE c.contype = 'f' AND t.relname = %s AND a.attname = 'approved_by_id'""",
                    (self.env[modele]._table,))
                self.assertEqual([ligne[0] for ligne in self.env.cr.fetchall()], ["r"])

    def test_l_approbateur_d_une_campagne_ne_s_ecrit_pas_a_la_main(self):
        calendrier = self._calendrier("R1Dloi25K", "delete")
        self._classer(self._piece(), calendrier)
        campagne = self.Campaign.create({
            "name": "Campagne R1 main loi25d", "retention_calendar_id": calendrier.id,
            "cutoff_date": fields.Date.today() + timedelta(days=1)})
        campagne.action_scan()
        for vals in ({"approved_by_id": self.responsable.id},
                     {"approved_date": fields.Datetime.now()},
                     {"approved_by_id": False}):
            with self.subTest(vals=sorted(vals)):
                self._refus(lambda: campagne.with_user(self.gestionnaire).write(vals),
                            "cannot be set by hand")
        self._refus(lambda: self.Campaign.with_user(self.gestionnaire).create({
            "name": "Née approuvée loi25d", "retention_calendar_id": calendrier.id,
            "cutoff_date": fields.Date.today(), "approved_by_id": self.responsable.id}),
            "cannot be set by hand")
        # Un défaut au contexte ne passe pas davantage.
        nee = self.Campaign.with_user(self.gestionnaire).with_context(
            default_approved_by_id=self.responsable.id).create({
                "name": "Défaut au contexte loi25d", "retention_calendar_id": calendrier.id,
                "cutoff_date": fields.Date.today()})
        self.assertFalse(nee.approved_by_id, "un défaut au contexte nomme l'approbateur")
        # Écrire l'état « approuvée » : la personne qui écrit est l'approbatrice, et il lui
        # faut le groupe.
        self._refus(lambda: campagne.with_user(self.gestionnaire).write({"state": "approved"}),
                    "Only the privacy officer")
        campagne.with_user(self.responsable).action_approve()
        self.assertEqual(campagne.approved_by_id, self.responsable)
        self.assertTrue(campagne.approved_date)


# ---------------------------------------------------------------------------
# 8, 19 : ce qui ne se crée pas à la main
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestControleCreationsALaMain(SocleControle):

    def test_un_defaut_au_contexte_ne_fabrique_pas_une_evaluation_approuvee(self):
        fabrique = self.Assessment.with_user(self.gestionnaire).with_context(
            default_approved_by_id=self.responsable.id,
            default_approval_date=fields.Date.today())
        self._refus(lambda: fabrique.create({
            "name": "Fabriquée loi25d", "dataset_description": "Essai",
            "applies_to_model": M_A}), "cannot be set by hand")
        self.assertFalse(self.Assessment.search([("name", "=", "Fabriquée loi25d")]))
        # Un seul des deux champs suffit au refus.
        self._refus(lambda: self.Assessment.with_user(self.gestionnaire).with_context(
            default_approval_date=fields.Date.today()).create({
                "name": "Fabriquée 2 loi25d", "dataset_description": "Essai"}),
            "cannot be set by hand")
        # Sans cela, une évaluation se crée comme avant.
        self.assertTrue(self.Assessment.with_user(self.gestionnaire).create({
            "name": "Honnête loi25d", "dataset_description": "Essai"}))

    def test_une_demande_ne_nait_pas_executee(self):
        consentement = self._consentement()
        vals = self._vals(consentement)
        self._refus(lambda: self.Request.with_user(self.gestionnaire).create(
            dict(vals, state="executed")), "not created already executed")
        self._refus(lambda: self.Request.with_user(self.gestionnaire).with_context(
            default_state="executed").create(dict(vals)), "not created already executed")
        self._refus(lambda: self.Request.with_user(self.gestionnaire).sudo().create(
            dict(vals, state="executed")), "not created already executed")
        self.assertFalse(self.Request.search([
            ("consent_id", "=", consentement.id), ("state", "=", "executed")]))

    def test_skip_state_validation_ne_vaut_que_pour_le_systeme(self):
        demande = self._approuvee(self._consentement())
        self._executer(demande)
        self.assertEqual(demande.state, "executed")
        saut = {"skip_state_validation": True}
        self._refus(lambda: demande.with_user(self.gestionnaire).with_context(**saut).write(
            {"state": "approved"}), "Invalid state transition")
        self._refus(lambda: demande.with_user(self.responsable).sudo().with_context(**saut).write(
            {"state": "pending"}), "Invalid state transition")
        self.assertEqual(demande.state, "executed")
        # Le compte système, lui, garde ce passage (reprises de données).
        demande.with_user(SUPERUSER_ID).with_context(**saut).write({"state": "cancelled"})
        self.assertEqual(demande.state, "cancelled")

        evaluation = self.Assessment.create({
            "name": "Saut loi25d", "dataset_description": "Essai"})
        self._refus(lambda: evaluation.with_user(self.gestionnaire).with_context(**saut).write(
            {"state": "completed"}), "Invalid state transition")
        self.assertEqual(evaluation.state, "draft")
        evaluation.with_user(SUPERUSER_ID).with_context(**saut).write({"state": "completed"})
        self.assertEqual(evaluation.state, "completed")

    def test_la_copie_d_une_demande_executee_ne_garde_rien_de_l_execution(self):
        demande = self._approuvee(self._consentement())
        self._executer(demande)
        self.assertTrue(demande.executed_at and demande.verification_hash)
        copie = demande.with_user(self.second).copy()
        self.assertEqual(copie.state, "pending")
        for champ in ("executed_at", "executed_by_id", "destruction_method_used",
                      "verification_hash", "approved_by_id", "approved_at", "approved_method",
                      "certificate_content", "hold_activity_id"):
            with self.subTest(champ=champ):
                self.assertFalse(copie[champ], "la copie garde %s" % champ)
        self.assertEqual(copie.held_back_count, 0)

    def test_une_entree_du_registre_ne_se_cree_pas_a_la_main(self):
        vals = {
            "document_description": "Entrée d'essai loi25d",
            "destruction_method": "delete",
            "destruction_date": fields.Date.today(),
            "legal_basis": "Essai",
            "approved_by_id": self.responsable.id,
            "destroyed_by_id": self.gestionnaire.id,
        }
        avant = self.Register.search_count([])
        for nom, usager in (("une gestionnaire", self.gestionnaire),
                            ("le responsable", self.responsable)):
            with self.subTest(qui=nom):
                self._refus(lambda: self.Register.with_user(usager).create(dict(vals)),
                            "cannot be created by hand")
        # En se nommant soi-même non plus : une entrée atteste une destruction qui a eu lieu.
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.Register.with_user(self.gestionnaire).create(
                dict(vals, approved_by_id=self.gestionnaire.id))
        self.assertEqual(self.Register.search_count([]), avant)
        # Les chemins du serveur écrivent toujours : l'exécution d'une demande.
        demande = self._approuvee(self._consentement())
        self._executer(demande)
        entree = self._entrees(demande)
        self.assertEqual(len(entree), 1)
        self.assertEqual(entree.approved_by_id, self.gestionnaire)
        self.assertEqual(entree.destroyed_by_id, self.responsable)


# ---------------------------------------------------------------------------
# 9 : la reprise lit l'approbateur au plus serré
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestControleReprise(SocleControle):

    PHRASE = "Demande de destruction approuvée."

    def _reprise(self):
        chemin = os.path.join(os.path.dirname(__file__), "..", "migrations", "18.0.6.5.0",
                              "post-destruction.py")
        spec = importlib.util.spec_from_file_location("reprise_loi25_destruction_r1", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _ancienne(self, nom, approbateur=None, phrase=True):
        """Une demande approuvée comme l'ancien code le faisait : l'état, la phrase au fil,
        le suivi du champ « État », et PAS d'approbateur consigné."""
        demande = self._demande(self._consentement(personne=self.env["res.partner"].create({
            "name": nom, "email": "%s@example.invalid" % re.sub(r"\W+", "-", nom.lower())})))
        # Le suivi d'une transaction s'écrit sous le compte du PREMIER geste suivi. En
        # service chaque geste a sa transaction ; ici on solde ceux de la création d'abord.
        self.env.flush_all()
        self.env.cr.precommit.run()
        demande.with_user(approbateur or self.gestionnaire).write({"state": "approved"})
        if phrase:
            demande.with_user(approbateur or self.gestionnaire).message_post(
                body=self.PHRASE, message_type="notification")
        self.env.flush_all()
        self.env.cr.precommit.run()
        self.env.cr.execute(
            "UPDATE privacy_destruction_request SET approved_by_id = NULL, approved_at = NULL, "
            "approved_method = NULL, job_block_logged = NULL WHERE id = %s", (demande.id,))
        demande.invalidate_recordset()
        return demande

    def _passer(self):
        self.env.flush_all()
        self.env.cr.precommit.run()
        avant = self._envois()
        with mute_logger(JOURNAL):
            self._reprise().migrate(self.env.cr, "18.0.6.4.0")
        self.env.invalidate_all()
        self.assertEqual(self._envois(), avant, "une montée de version n'envoie rien")

    def test_la_phrase_de_l_approbation_rend_son_auteur(self):
        demande = self._ancienne("Reprise juste loi25d")
        self._passer()
        self.assertEqual(demande.approved_by_id, self.gestionnaire)
        self.assertTrue(demande.approved_at)
        self.assertFalse(self._messages(demande, "no recorded approver"))

    def test_un_commentaire_qui_cite_la_phrase_ne_fait_pas_un_approbateur(self):
        demande = self._ancienne("Reprise commentaire loi25d", phrase=False)
        demande.with_user(self.second).message_post(
            body="Je note : « %s » selon le courriel d'hier." % self.PHRASE,
            message_type="comment")
        self._passer()
        self.assertFalse(demande.approved_by_id,
                         "l'autrice d'un commentaire qui cite la phrase devient l'approbatrice")
        self.assertEqual(len(self._messages(demande, "no recorded approver")), 1)

    def test_une_note_ecrite_a_la_main_ne_fait_pas_un_approbateur(self):
        """Le corps est ÉGAL à la phrase, écrite par la personne même qui a changé l'état :
        mais c'est un commentaire, pas l'avis que le bouton écrit."""
        demande = self._ancienne("Reprise note loi25d", phrase=False)
        demande.with_user(self.gestionnaire).message_post(
            body=self.PHRASE, message_type="comment",
            subtype_xmlid="mail.mt_note")
        self._passer()
        self.assertFalse(demande.approved_by_id,
                         "une note écrite à la main vaut une approbation")

    def test_la_phrase_suivie_d_autre_chose_ne_suffit_pas(self):
        demande = self._ancienne("Reprise suffixe loi25d", phrase=False)
        demande.with_user(self.gestionnaire).message_post(
            body=self.PHRASE + " Ou presque.", message_type="notification")
        self._passer()
        self.assertFalse(demande.approved_by_id, "un corps qui CONTIENT la phrase suffit")

    def test_un_auteur_archive_ou_externe_n_est_pas_repris(self):
        archivee = self._ancienne("Reprise archivée loi25d", approbateur=self.second)
        externe = self._ancienne("Reprise externe loi25d", approbateur=self.gestionnaire)
        temoin = self._ancienne("Reprise témoin loi25d", approbateur=self.responsable)
        self.second.active = False
        # Devenue un compte du portail depuis : ce n'est plus une usagère interne.
        self.gestionnaire.sudo().write(
            {"groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})
        self.assertTrue(self.gestionnaire.share)
        self._passer()
        self.assertFalse(archivee.approved_by_id, "un compte archivé est repris")
        self.assertFalse(externe.approved_by_id, "un compte externe est repris")
        self.assertEqual(temoin.approved_by_id, self.responsable,
                         "le témoin n'est pas repris : l'essai ne mesure rien")

    def test_un_message_ecrit_au_nom_de_quelqu_un_d_autre_ne_compte_pas(self):
        """`message_post` laisse nommer un autre auteur : la personne qui a écrit le message
        (son créateur) et son auteur affiché doivent être la même."""
        demande = self._ancienne("Reprise au nom de loi25d", phrase=False)
        demande.with_user(self.gestionnaire).message_post(
            body=self.PHRASE, message_type="notification",
            author_id=self.responsable.partner_id.id)
        self._passer()
        self.assertFalse(demande.approved_by_id,
                         "un message écrit au nom de quelqu'un d'autre fait un approbateur")

    def test_le_compte_systeme_n_est_pas_repris(self):
        demande = self._demande(self._consentement())
        demande.with_user(SUPERUSER_ID).action_approve()
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_destruction_request SET approved_by_id = NULL, approved_at = NULL "
            "WHERE id = %s", (demande.id,))
        demande.invalidate_recordset()
        self._passer()
        self.assertFalse(demande.approved_by_id)

    def test_la_phrase_deposee_par_quelqu_un_qui_n_a_pas_change_l_etat_ne_compte_pas(self):
        """Une personne dépose la phrase, en avis, sur la demande qu'une autre a approuvée :
        c'est la plus récente. Elle n'a pas changé l'état : ce n'est pas son approbation."""
        demande = self._ancienne("Reprise déposée loi25d")
        demande.with_user(self.second).message_post(
            body=self.PHRASE, message_type="notification")
        self._passer()
        self.assertEqual(demande.approved_by_id, self.gestionnaire,
                         "la reprise prend l'autrice du dernier message, pas l'approbatrice")

    def test_sans_approbateur_la_demande_le_dit_une_fois_et_ne_s_execute_pas(self):
        demande = self._ancienne("Reprise muette loi25d", phrase=False)
        self._passer()
        self.assertFalse(demande.approved_by_id)
        note = self._messages(demande, "no recorded approver")
        self.assertEqual(len(note), 1, "la demande sans approbateur ne le dit pas")
        self.assertIn("Send it back to pending", note.body)
        self.assertEqual(demande.job_block_logged, "approver")
        # Rejouée, puis le travail planifié : rien de plus.
        self._passer()
        self._cron(2)
        self.assertEqual(len(self._messages(demande, "no recorded approver")), 1)
        self.assertEqual(demande.state, "approved")
        # Le remède que la note donne fonctionne.
        demande.with_user(self.gestionnaire).action_back_to_pending()
        demande.with_user(self.gestionnaire).action_approve()
        self.assertEqual(demande.approved_by_id, self.gestionnaire)

    def test_une_demande_retenue_sans_approbateur_n_est_pas_avisee_par_la_reprise(self):
        """La note d'une retenue vient avec une tâche, donc une notification : c'est le
        travail planifié qui la pose, pas une montée de version."""
        demande = self._ancienne("Reprise retenue loi25d", phrase=False)
        with self._justifie(demande.consent_id):
            self._passer()
            self.assertFalse(self._taches(demande))
            self.assertFalse(demande.job_block_logged)

    def test_la_reprise_recalcule_effectivement_anonyme(self):
        """« Faible » aux trois critères n'est plus « effectivement anonyme » : le champ est
        stocké, une montée ne le recalcule pas seule."""
        evaluation = self.Assessment.create({
            "name": "Ancienne cote loi25d", "dataset_description": "Essai",
            "individualization_risk": "low", "correlation_risk": "low",
            "inference_risk": "low"})
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_anonymization_assessment SET is_effectively_anonymous = TRUE "
            "WHERE id = %s", (evaluation.id,))
        evaluation.invalidate_recordset()
        self.assertTrue(evaluation.is_effectively_anonymous)
        fil = self.env["mail.message"].sudo().search_count([
            ("model", "=", evaluation._name), ("res_id", "=", evaluation.id)])
        self._passer()
        self.env.cr.execute(
            "SELECT is_effectively_anonymous, overall_risk "
            "FROM privacy_anonymization_assessment WHERE id = %s", (evaluation.id,))
        self.assertEqual(self.env.cr.fetchone(), (False, "low"))
        self.env.cr.precommit.run()
        self.assertEqual(self.env["mail.message"].sudo().search_count([
            ("model", "=", evaluation._name), ("res_id", "=", evaluation.id)]), fil,
            "la reprise écrit au fil de l'évaluation")


# ---------------------------------------------------------------------------
# 11, 14, 15 et X1, X2, X3, X5, X9 : l'évaluation
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestControleEvaluation(SocleControle):

    # -- 11 -------------------------------------------------------------------

    def test_faible_ne_suffit_plus_il_faut_tres_faible(self):
        niveaux = [cle for cle, _libelle in self.Assessment.RISK_LEVELS]
        self.assertEqual(niveaux, ["very_low", "low", "medium", "high"])
        faible = evaluation_valide(
            self.env, M_A, self.responsable, individualization_risk="low",
            correlation_risk="low", inference_risk="low")
        self.assertEqual(faible.overall_risk, "low")
        self.assertFalse(faible.is_effectively_anonymous,
                         "« Faible » aux trois critères passe pour « très faibles »")
        self.assertFalse(faible.anonymization_ready)
        self.assertFalse(self.Assessment._privacy_valid_for(M_A))
        self.assertTrue(any("very low risk" in manque
                            for manque in faible._privacy_anonymization_gaps()))
        for critere in ("individualization_risk", "correlation_risk", "inference_risk"):
            with self.subTest(critere=critere):
                liberer_les_modeles(self.env, [M_B])
                presque = evaluation_valide(self.env, M_B, self.responsable, **{critere: "low"})
                self.assertFalse(presque.is_effectively_anonymous)
                self.assertFalse(self.Assessment._privacy_valid_for(M_B))
        tres_faible = evaluation_valide(self.env, M_C, self.responsable)
        self.assertEqual(tres_faible.overall_risk, "very_low")
        self.assertTrue(tres_faible.is_effectively_anonymous)
        self.assertEqual(self.Assessment._privacy_valid_for(M_C), tres_faible)

    def test_tres_faible_se_lit_en_francais(self):
        self.env["res.lang"]._activate_lang("fr_CA")
        self.env["ir.module.module"]._load_module_terms(
            ["privacy_consent"], ["fr_CA"], overwrite=True)
        libelles = dict(self.Assessment.with_context(lang="fr_CA").fields_get(
            ["inference_risk"])["inference_risk"]["selection"])
        self.assertEqual(libelles["very_low"], "Très faible")
        self.assertEqual(libelles["low"], "Faible")
        aide = self.Assessment.with_context(lang="fr_CA").fields_get(
            ["is_effectively_anonymous"])["is_effectively_anonymous"]["help"]
        self.assertIn("très faible", aide)

    def test_la_vue_ne_verdit_plus_faible(self):
        for xmlid in ("privacy_consent.privacy_anonymization_assessment_view_form",
                      "privacy_consent.privacy_anonymization_assessment_view_list"):
            vue = self.env.ref(xmlid, raise_if_not_found=False)
            if not vue:
                continue
            self.assertNotIn("decoration-success=\"overall_risk == 'low'\"", vue.arch)
        vues = self.env["ir.ui.view"].search([
            ("model", "=", "privacy.anonymization.assessment"),
            ("arch_db", "ilike", "decoration-success")])
        self.assertTrue(vues, "la vue témoin a disparu : l'essai ne mesure rien")
        for vue in vues:
            self.assertIn("decoration-success=\"overall_risk == 'very_low'\"", vue.arch)

    def test_sans_societe_passee_c_est_la_societe_courante_qui_vaut(self):
        """Une évaluation d'une autre société ne vaut jamais, même quand l'appelant ne dit
        pas pour quelle société il demande."""
        autre_societe = self.env["res.company"].create({"name": "Société E2 loi25d"})
        self.responsable.sudo().write({"company_ids": [(4, autre_societe.id)]})
        ailleurs = evaluation_valide(self.env, M_A, self.responsable, societe=autre_societe)
        self.assertEqual(self.Assessment._privacy_valid_for(M_A, autre_societe), ailleurs)
        self.assertFalse(self.Assessment._privacy_valid_for(M_A),
                         "sans société passée, l'évaluation de n'importe quelle société vaut")
        self.assertIn("no anonymization assessment covers this model",
                      self.Assessment._privacy_refusal_for(M_A))
        # Une évaluation sans société vaut pour toutes.
        partout = evaluation_valide(self.env, M_B, self.responsable)
        self.assertFalse(partout.company_id)
        self.assertEqual(self.Assessment._privacy_valid_for(M_B), partout)
        self.assertEqual(self.Assessment._privacy_valid_for(M_B, autre_societe), partout)

    # -- 14 -------------------------------------------------------------------

    def test_le_modele_couvert_est_normalise_et_existe(self):
        evaluation = self.Assessment.with_user(self.gestionnaire).create({
            "name": "Normalisée loi25d", "dataset_description": "Essai",
            "applies_to_model": "  Res.Bank  "})
        self.assertEqual(evaluation.applies_to_model, M_A,
                         "des espaces ou une majuscule font une évaluation qui ne couvre rien")
        evaluation.with_user(self.gestionnaire).write({"applies_to_model": " RES.country.STATE "})
        self.assertEqual(evaluation.applies_to_model, M_B)
        evaluation.with_user(self.gestionnaire).write({"applies_to_model": "   "})
        self.assertFalse(evaluation.applies_to_model)
        for faux in ("x.inexistant.loi25d", "res.partner; DROP", "partner"):
            with self.subTest(modele=faux):
                with self.assertRaises(ValidationError) as refus, self.env.cr.savepoint():
                    evaluation.with_user(self.gestionnaire).write({"applies_to_model": faux})
                self.assertIn("is not a model of this database", str(refus.exception))
                with self.assertRaises(ValidationError), self.env.cr.savepoint():
                    self.Assessment.with_user(self.gestionnaire).create({
                        "name": "Fausse loi25d", "dataset_description": "Essai",
                        "applies_to_model": faux})

    # -- 15, X1, X2 -----------------------------------------------------------

    def test_ce_que_l_approbation_d_une_evaluation_couvre(self):
        cadre = self.env["privacy.framework"].search([], limit=2)
        parente = self.Assessment.create({
            "name": "Parente loi25d", "dataset_description": "Essai"})
        autre_societe = self.env["res.company"].create({"name": "Société X1 loi25d"})
        for usager in (self.gestionnaire, self.responsable):
            usager.sudo().write({"company_ids": [(4, autre_societe.id)]})
        ecritures = {
            # 15 : les cinq champs trouvés hors de l'approbation.
            "name": "Renommée loi25d",
            "assessed_by_id": self.second.id,
            "assessment_date": fields.Date.today() - timedelta(days=40),
            "parent_assessment_id": parente.id,
            # X1 et X2 : la société et l'intervalle de réévaluation.
            "company_id": autre_societe.id,
            "reassessment_interval_months": 36,
        }
        for champ in ecritures:
            self.assertIn(champ, self.Assessment._APPROVAL_COVERS)
        self.assertIn("framework_id", self.Assessment._APPROVAL_COVERS)
        for champ, valeur in ecritures.items():
            with self.subTest(champ=champ):
                liberer_les_modeles(self.env, [M_A])
                evaluation = evaluation_valide(self.env, M_A, self.responsable)
                self.assertTrue(evaluation.approved_by_id)
                evaluation.with_user(self.gestionnaire).write({champ: valeur})
                self.assertFalse(evaluation.approved_by_id,
                                 "changer %s garde l'approbation" % champ)
                self.assertFalse(evaluation.approval_date)
                self.assertFalse(self.Assessment._privacy_valid_for(M_A, evaluation.company_id))
                self.assertEqual(len(self._messages(evaluation, "Approval withdrawn")), 1)
        if len(cadre) > 1:
            liberer_les_modeles(self.env, [M_A])
            evaluation = evaluation_valide(self.env, M_A, self.responsable)
            neuf = (cadre - evaluation.framework_id)[:1]
            evaluation.with_user(self.gestionnaire).write({"framework_id": neuf.id})
            self.assertFalse(evaluation.approved_by_id, "changer le cadre garde l'approbation")

    def test_l_intervalle_de_reevaluation_est_borne(self):
        self.assertEqual(self.Assessment._privacy_max_reassessment_months(), 60)
        evaluation = self.Assessment.create({
            "name": "Intervalle loi25d", "dataset_description": "Essai"})
        for mauvais in (1200, 61, 0, -3):
            with self.subTest(mois=mauvais):
                with self.assertRaises(ValidationError) as refus, self.env.cr.savepoint():
                    evaluation.with_user(self.gestionnaire).write(
                        {"reassessment_interval_months": mauvais})
                self.assertIn("between 1 and 60 months", str(refus.exception))
        evaluation.with_user(self.gestionnaire).write({"reassessment_interval_months": 60})
        self.assertEqual(evaluation.reassessment_interval_months, 60)
        # La borne se règle, et un réglage illisible retombe sur 60.
        self.Param.set_param("privacy_consent.assessment_max_reassessment_months", "24")
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            evaluation.with_user(self.gestionnaire).write({"reassessment_interval_months": 36})
        self.Param.set_param("privacy_consent.assessment_max_reassessment_months", "beaucoup")
        self.assertEqual(self.Assessment._privacy_max_reassessment_months(), 60)
        self.Param.set_param("privacy_consent.assessment_max_reassessment_months", "0")
        self.assertEqual(self.Assessment._privacy_max_reassessment_months(), 60)

    def test_une_evaluation_deja_la_avec_un_intervalle_hors_borne_ne_vaut_pas(self):
        """Une évaluation approuvée avant la borne (ou une borne resserrée depuis)."""
        evaluation = evaluation_valide(self.env, M_A, self.responsable)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_anonymization_assessment SET reassessment_interval_months = 1200, "
            "next_reassessment_date = %s WHERE id = %s",
            (fields.Date.today() + timedelta(days=36000), evaluation.id))
        evaluation.invalidate_recordset()
        self.assertTrue(any("reassessment interval between 1 and 60 months" in manque
                            for manque in evaluation._privacy_anonymization_gaps()))
        self.assertFalse(self.Assessment._privacy_valid_for(M_A))

    # -- X3 -------------------------------------------------------------------

    def test_le_jour_meme_de_la_reevaluation_l_evaluation_ne_vaut_plus(self):
        evaluation = evaluation_valide(self.env, M_A, self.responsable)
        echeance = evaluation.next_reassessment_date
        self.assertTrue(echeance)
        with freeze_time(fields.Datetime.to_datetime(echeance) - timedelta(hours=12)):
            self.assertEqual(self.Assessment._privacy_valid_for(M_A), evaluation,
                             "la veille, l'évaluation ne vaut déjà plus")
        with freeze_time(fields.Datetime.to_datetime(echeance) + timedelta(hours=12)):
            self.assertEqual(fields.Date.context_today(evaluation), echeance)
            self.assertFalse(self.Assessment._privacy_valid_for(M_A),
                             "le jour de sa réévaluation, l'évaluation vaut encore")
            self.assertTrue(any("reassessment is due" in manque
                                for manque in evaluation._privacy_anonymization_gaps()))

    # -- X5 -------------------------------------------------------------------

    def test_la_tache_qui_reclame_l_evaluation_est_due_au_jour_de_sa_destinataire(self):
        for fuseau, attendu in (("Pacific/Auckland", "2027-03-02"),
                                ("America/Montreal", "2027-03-01")):
            with self.subTest(fuseau=fuseau):
                liberer_les_modeles(self.env, [M_A])
                self.Assessment.sudo().search([("applies_to_model", "=", False),
                                               ("job_request_date", "!=", False)]).write(
                    {"job_request_date": False})
                self.responsable.sudo().tz = fuseau
                # 22 h UTC le 1er mars : déjà le 2 à Auckland, encore le 1er à Montréal. Le
                # jour du serveur (UTC) est le 1er.
                with freeze_time("2027-03-01 22:00:00"):
                    evaluation = self.Assessment.with_context(tz=False)._privacy_ask_for(
                        M_A, company=self.env.company)
                    tache = self._taches(evaluation)
                self.assertEqual(tache.user_id, self.responsable)
                self.assertEqual(fields.Date.to_string(tache.date_deadline), attendu)
                self.assertEqual(fields.Date.to_string(evaluation.job_request_date), attendu)

    # -- X9 -------------------------------------------------------------------

    def test_une_reevaluation_due_sans_personne_a_aviser_ne_cree_pas_de_tache(self):
        evaluation = evaluation_valide(
            self.env, M_A, self.responsable, assessed_by_id=SUPERUSER_ID)
        self.assertTrue(evaluation.approved_by_id)
        self.responsable.active = False
        self.gestionnaire.active = False
        self.second.active = False
        self.env.ref("base.user_admin").sudo().write(
            {"groups_id": _sans_role_vie_privee(self.env, self.g_officier, self.g_gestion)})
        with freeze_time(fields.Datetime.now() + timedelta(days=400)):
            with self.assertLogs(JOURNAL_EVALUATION, level="WARNING") as journal:
                self.Assessment.cron_check_reassessment_due()
            self.assertTrue(any("nobody can be told" in ligne for ligne in journal.output))
            self.assertEqual(evaluation.state, "completed",
                             "signalée « à réévaluer » sans que personne le sache")
            self.assertFalse(
                self.Activity.search([("res_model", "=", evaluation._name),
                                      ("res_id", "=", evaluation.id)]),
                "une tâche est créée au compte courant, que personne ne lit")
            # Dès qu'une personne responsable existe, le passage suivant la signale.
            self.responsable.active = True
            self.Assessment.cron_check_reassessment_due()
            self.assertEqual(evaluation.state, "reassessment_due")
            self.assertEqual(self._taches(evaluation).user_id, self.responsable)


# ---------------------------------------------------------------------------
# 13 et X4, X6, X7 : les demandes et les campagnes
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestControleExecution(SocleControle):

    # -- 13 -------------------------------------------------------------------

    def test_la_tache_nextcloud_est_due_au_jour_de_sa_destinataire(self):
        for fuseau, attendu in (("Pacific/Auckland", "2027-03-02"),
                                ("America/Montreal", "2027-03-01")):
            with self.subTest(fuseau=fuseau):
                personne = self.env["res.partner"].create({
                    "name": "Effacée %s loi25d" % fuseau,
                    "email": "effacee-%s-loi25d@example.invalid" % fuseau[:3].lower()})
                self.responsable.sudo().tz = fuseau
                self.env.company.partner_id.sudo().privacy_officer_partner_id = (
                    self.responsable.partner_id)
                demande = self._approuvee(
                    self._consentement(personne=personne), request_type="erasure_right",
                    partner_id=personne.id)
                # Sous le travail planifié : compte système, contexte sans fuseau.
                with freeze_time("2027-03-01 22:00:00"), self._identifiants(nombre=2):
                    demande.with_user(SUPERUSER_ID).with_context(tz=False).action_execute()
                tache = demande.nextcloud_activity_id
                self.assertEqual(tache.user_id, self.responsable)
                self.assertEqual(fields.Date.to_string(tache.date_deadline), attendu,
                                 "l'échéance est au jour du serveur, pas de sa destinataire")

    # -- X6 -------------------------------------------------------------------

    def test_une_tache_nextcloud_posee_avant_l_execution_n_est_pas_certifiee(self):
        demande = self._approuvee(self._consentement())
        fausse = self.Activity.create({
            "res_model_id": self.env["ir.model"]._get(demande._name).id,
            "res_id": demande.id, "activity_type_id": self.todo.id,
            "summary": "Fausse tâche Nextcloud loi25d", "user_id": self.responsable.id})
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_destruction_request SET nextcloud_activity_id = %s WHERE id = %s",
            (fausse.id, demande.id))
        demande.invalidate_recordset()
        self.assertEqual(demande.nextcloud_activity_id, fausse)
        self._executer(demande)
        self.assertEqual(demande.state, "executed")
        self.assertFalse(demande.nextcloud_activity_id,
                         "une échéance de consentement est liée à une suppression Nextcloud")
        self.assertNotIn("MANUAL DELETION PENDING", demande.certificate_content)

    # -- X7 -------------------------------------------------------------------

    def test_la_demande_anonymise_pour_le_compte_de_sa_societe(self):
        autre_societe = self.env["res.company"].create({"name": "Société X7 loi25d"})
        self.responsable.sudo().write({"company_ids": [(4, autre_societe.id)]})
        self.gestionnaire.sudo().write({"company_ids": [(4, autre_societe.id)]})
        calendrier = self._calendrier("R1Dloi25X7", "anonymize")
        # L'évaluation ne vaut que pour l'AUTRE société ; la société courante n'en a pas.
        evaluation_valide(self.env, "ir.attachment", self.responsable, societe=autre_societe)
        self.assertFalse(self.Assessment._privacy_valid_for("ir.attachment", self.env.company))
        piece = self._piece()
        demande = self._demande_documentaire(
            self._classer(piece, calendrier), calendrier, company_id=autre_societe.id)
        self.assertEqual(demande.company_id, autre_societe)
        self.assertNotEqual(self.env.company, autre_societe)
        self._executer(demande)
        self.assertFalse(piece.datas,
                         "la demande lit l'évaluation de la société courante, pas la sienne")
        # Et l'inverse : la demande de la société courante ne prend pas celle de l'autre.
        seconde_piece = self._piece("x7-loi25d.txt")
        seconde = self._demande_documentaire(
            self._classer(seconde_piece, calendrier), calendrier)
        self._refus(lambda: seconde.with_user(self.responsable).action_execute(),
                    "destroyed nothing")
        self.assertEqual(seconde_piece.datas, OCTETS)

    # -- X4 -------------------------------------------------------------------

    def test_la_revue_d_une_campagne_retombe_sur_la_personne_qui_execute(self):
        """Approuvée par le compte système, sans responsable : la revue des lignes ignorées
        va à la personne qui exécute, quand c'en est une."""
        # « Révision manuelle » ne retire rien : la ligne est ignorée, pas détruite.
        calendrier = self._calendrier("R1Dloi25X4", "manual")
        self._classer(self._piece(), calendrier)
        campagne = self.Campaign.create({
            "name": "Campagne X4 loi25d", "retention_calendar_id": calendrier.id,
            "cutoff_date": fields.Date.today() + timedelta(days=1)})
        campagne.action_scan()
        campagne.with_user(SUPERUSER_ID).action_approve()
        self.assertEqual(campagne.approved_by_id.id, SUPERUSER_ID)
        self.responsable.active = False
        self.gestionnaire.active = False
        self.second.active = False
        self.env.company.partner_id.sudo().privacy_officer_partner_id = False
        self.env.ref("base.user_admin").sudo().write(
            {"groups_id": _sans_role_vie_privee(self.env, self.g_officier, self.g_gestion)})
        self.assertFalse(self.Request._privacy_responsible_user(campagne))
        campagne.with_user(self.usager).sudo().action_execute()
        self.assertTrue(campagne.line_ids.filtered(lambda l: l.state == "skipped"),
                        "aucune ligne ignorée : l'essai ne mesure rien")
        revue = self.Activity.search([
            ("res_model", "=", campagne._name), ("res_id", "=", campagne.id)])
        self.assertEqual(len(revue), 1, "personne n'est saisi des lignes ignorées")
        self.assertEqual(revue.user_id, self.usager)


# ---------------------------------------------------------------------------
# 18 et X8 : l'alerte d'intégrité
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestControleAlerteIntegrite(SocleControle):

    def setUp(self):
        super().setUp()
        # Une société à soi : sa chaîne ne doit rien aux entrées déjà en base, et son
        # alerte non plus.
        self.societe = self.env["res.company"].create({"name": "Société alerte loi25d"})
        self.societe.partner_id.lang = "en_US"
        for usager in (self.responsable, self.gestionnaire):
            usager.sudo().write({"company_ids": [(4, self.societe.id)]})
        # L'alerte s'écrit dans la langue de la personne qui la lit.
        self.responsable.sudo().lang = "en_US"

    def _entree(self, n):
        return self.Register.sudo().create({
            "document_description": "Entrée d'alerte %s loi25d" % n,
            "destruction_method": "delete",
            "destruction_date": fields.Date.today(),
            "legal_basis": "Essai",
            "approved_by_id": self.responsable.id,
            "destroyed_by_id": self.responsable.id,
            "company_id": self.societe.id,
        })

    def _rompre(self, entree):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_destruction_register SET verification_hash = %s WHERE id = %s",
            ("faux-loi25d-%s" % entree.id, entree.id))
        self.env.invalidate_all()

    def _avis(self):
        return self.env["mail.message"].sudo().search([
            ("model", "=", "privacy.destruction.register"),
            ("message_type", "=", "user_notification"),
            ("res_id", "in", self.Register.sudo().search(
                [("company_id", "=", self.societe.id)]).ids)], order="id")

    def _verifier(self):
        with mute_logger(JOURNAL_REGISTRE):
            return self.Register.cron_verify_chain_integrity()

    def test_l_alerte_nomme_toutes_les_entrees_rompues_et_porte_un_lien(self):
        entrees = self._entree(1) | self._entree(2) | self._entree(3) | self._entree(4)
        self._rompre(entrees[1])
        self.assertGreaterEqual(self._verifier(), 1)
        avis = self._avis()
        self.assertEqual(len(avis), 1)
        self.assertEqual(avis.partner_ids, self.responsable.partner_id)
        # Une entrée au milieu de la chaîne rompt aussi le chaînage de la suivante.
        rompues = entrees[1] | entrees[2]
        for entree in rompues:
            self.assertIn(entree.register_number, avis.body)
        self.assertNotIn(entrees[0].register_number, avis.body)
        self.assertIn("2 entry(ies)", avis.body, "l'alerte ne dit pas combien d'entrées")
        self.assertEqual(avis.res_id, rompues[0].id)
        self.assertIn('href="%s/odoo/privacy.destruction.register/%s"' % (
            rompues[0].get_base_url(), rompues[0].id), avis.body,
            "l'alerte ne porte pas de lien vers l'entrée")

    def test_l_alerte_se_relance_quand_l_ensemble_change_et_seulement_alors(self):
        entrees = self._entree(1) | self._entree(2) | self._entree(3) | self._entree(4)
        self._rompre(entrees[3])
        self._verifier()
        self.assertEqual(len(self._avis()), 1)
        avant = self._envois()
        self._verifier()
        self._verifier()
        self.assertEqual(len(self._avis()), 1, "l'alerte est redite à chaque passage")
        self.assertEqual(self._envois(), avant)
        # Une seconde rupture, ailleurs dans la chaîne : personne n'en était avisé.
        self._rompre(entrees[0])
        self._verifier()
        avis = self._avis()
        self.assertEqual(len(avis), 2, "une seconde rupture n'avise personne")
        self.assertIn(entrees[0].register_number, avis[-1].body)
        self.assertIn(entrees[3].register_number, avis[-1].body)
        self.assertEqual(avis[-1].res_id, entrees[0].id)
        self._verifier()
        self.assertEqual(len(self._avis()), 2)

    def test_au_dela_de_dix_l_alerte_compte_le_reste(self):
        entrees = self.Register.browse()
        for n in range(13):
            entrees |= self._entree(n)
        for entree in entrees:
            self._rompre(entree)
        self._verifier()
        avis = self._avis()
        self.assertEqual(len(avis), 1)
        self.assertIn("13 entry(ies)", avis.body)
        self.assertIn("and 3 more", avis.body)
        self.assertIn(entrees[9].register_number, avis.body)
        self.assertNotIn(entrees[10].register_number, avis.body)

    def test_l_alerte_se_lit_dans_la_langue_de_sa_destinataire(self):
        self.env["res.lang"]._activate_lang("fr_CA")
        self.env["ir.module.module"]._load_module_terms(
            ["privacy_consent"], ["fr_CA"], overwrite=True)
        self.responsable.sudo().lang = "fr_CA"
        entrees = self._entree(1) | self._entree(2)
        for entree in entrees:
            self._rompre(entree)
        self._verifier()
        avis = self._avis()
        self.assertEqual(len(avis), 1)
        self.assertIn("2 entrée(s) du registre de destruction", avis.body)
        self.assertIn("Ouvrir l'entrée %s" % entrees[0].register_number, avis.body)
        self.assertNotIn("entry(ies)", avis.body)

    def test_sans_responsable_l_alerte_retombe_sur_le_compte_d_administration(self):
        """X8. Et sans lui non plus : rien n'est retenu, l'alerte part au passage qui suit la
        désignation d'une personne responsable."""
        entree = self._entree(1)
        self._rompre(entree)
        admin = self.env.ref("base.user_admin")
        admin.sudo().write({"groups_id": _sans_role_vie_privee(self.env, self.g_officier, self.g_gestion),
                            "company_ids": [(4, self.societe.id)]})
        self.responsable.active = False
        self.gestionnaire.active = False
        self.second.active = False
        self.assertFalse(self.Request._privacy_responsible_user(entree))
        if not self.Request._privacy_person(admin):
            self.skipTest("le compte d'administration de cette base n'est lu par personne")
        self._verifier()
        avis = self._avis()
        self.assertEqual(len(avis), 1, "sans responsable, l'alerte n'atteint personne")
        self.assertEqual(avis.partner_ids, admin.partner_id)

    def test_sans_personne_l_alerte_n_est_pas_tenue_pour_dite(self):
        entree = self._entree(1)
        self._rompre(entree)
        self.responsable.active = False
        self.gestionnaire.active = False
        self.second.active = False
        self.env.cr.execute("UPDATE res_users SET active = FALSE WHERE id = %s",
                            (self.env.ref("base.user_admin").id,))
        self.env.invalidate_all()
        with self.assertLogs(JOURNAL_REGISTRE, level="ERROR") as journal:
            self.Register.cron_verify_chain_integrity()
        self.assertTrue(any("nobody to tell" in ligne for ligne in journal.output))
        self.assertFalse(self._avis())
        self.responsable.active = True
        self._verifier()
        self.assertEqual(len(self._avis()), 1)
        self.assertEqual(self._avis().partner_ids, self.responsable.partner_id)

    def test_la_chaine_reparee_l_alerte_se_rearme(self):
        entree = self._entree(1)
        bonne = entree.verification_hash
        self._rompre(entree)
        self._verifier()
        self.assertEqual(len(self._avis()), 1)
        self.env.cr.execute(
            "UPDATE privacy_destruction_register SET verification_hash = %s WHERE id = %s",
            (bonne, entree.id))
        self.env.invalidate_all()
        self._verifier()
        self._rompre(entree)
        self._verifier()
        self.assertEqual(len(self._avis()), 2,
                         "la même rupture, revenue après réparation, n'avise plus personne")


# ---------------------------------------------------------------------------
# Le PDF rendu
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestControleCertificat(SocleControle):

    def _rendu(self, demande):
        html = self.env["ir.actions.report"]._render_qweb_html(
            "privacy_consent.action_report_destruction_certificate", demande.ids)[0]
        return html.decode() if isinstance(html, bytes) else str(html)

    def _ligne_approuve_par(self, html):
        ligne = re.search(
            r"Approuvé par / Approved By:</strong>\s*</td>\s*<td[^>]*>(.*?)</td>", html, re.S)
        self.assertTrue(ligne, "la ligne « Approuvé par » n'est pas au PDF rendu")
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", ligne.group(1))).strip()

    def test_le_pdf_rendu_nomme_la_personne_qui_a_approuve(self):
        demande = self._approuvee(self._consentement())
        self._executer(demande)
        ligne = self._ligne_approuve_par(self._rendu(demande))
        self.assertIn("Gestionnaire loi25d", ligne)
        self.assertNotIn("Responsable loi25d", ligne,
                         "le PDF nomme la personne qui exécute comme approbatrice")
        self.assertNotIn("N/A", ligne)
        self.assertRegex(ligne, r"\(\S.*\d{4}.*\)", "la date de l'approbation n'y est pas")

    def test_le_pdf_rendu_ne_nomme_personne_quand_personne_n_a_approuve(self):
        demande = self._approuvee(self._consentement())
        self._executer(demande)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_destruction_request SET approved_by_id = NULL, approved_at = NULL "
            "WHERE id = %s", (demande.id,))
        demande.invalidate_recordset()
        self.assertEqual(self._ligne_approuve_par(self._rendu(demande)), "N/A")
