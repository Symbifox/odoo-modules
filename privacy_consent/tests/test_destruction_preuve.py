"""Destruction : la preuve gardée, l'approbation consignée, l'avis au responsable.

Ce que ces essais tiennent, défaut par défaut de l'audit du 2026-12-25 :

* **A8, A13** : une destruction née d'une échéance de consentement ou d'un document ne
  touche ni aux identifiants des projets de la personne ni à son dossier client. Seule la
  demande de droit à l'effacement le fait, et le certificat ne dit que ce qui a eu lieu.
* **A9** : la preuve ne part pas avant ce qu'elle justifie. Un consentement qui justifie
  encore quelque chose n'est pas proposé à la destruction, et une demande qui le vise est
  refusée à l'approbation et à l'exécution.
* **A10** : l'approbation écrit qui approuve et quand ; le registre lit cet approbateur.
* **A16** : une tâche levée par un travail planifié va à quelqu'un qui la lit.
* **B3** : aucune anonymisation sans évaluation complétée, approuvée et à jour.

⚠ Aucun essai ne suppose l'état de la base : chacun crée ses fiches (adresses en
`@example.invalid`, codes en `loi25D`), vide les groupes de responsables avant d'y mettre
les siens, et écrit le registre en anglais (la source) pour que les chaînes se comparent.
"""
import importlib.util
import os
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import SUPERUSER_ID, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


def _sans_role_vie_privee(env, *groupes):
    """Retirer un compte des rôles Vie privée, y compris par un groupe qui les implique.

    Un module voisin peut faire impliquer le rôle par un de ses groupes (une école, par
    exemple) : retirer le seul groupe direct laisse alors le compte dans le rôle."""
    cibles = env["res.groups"].browse([g.id for g in groupes])
    impliquants = env["res.groups"].sudo().search([]).filtered(
        lambda g: g in cibles or g.trans_implied_ids & cibles)
    return [(3, g.id) for g in impliquants]


JOURNAL = "odoo.addons.privacy_consent.models.privacy_destruction"
JOURNAL_EVALUATION = "odoo.addons.privacy_consent.models.privacy_anonymization_assessment"
ETIQUETTE = "2 documents d'essai loi25d"


# `applies_to_model` est maintenant un modèle qui EXISTE. Les essais prennent
# des modèles du socle que rien n'anonymise, et `liberer_les_modeles` retire d'abord ce
# qu'une évaluation déjà en base en dirait.
M_A, M_B, M_C = "res.bank", "res.country.state", "res.country.group"
M_TITRE, M_SECTEUR, M_ETIQUETTE = "res.partner.title", "res.partner.industry", "res.partner.category"
MODELES_D_ESSAI = (M_A, M_B, M_C, M_TITRE, M_SECTEUR, M_ETIQUETTE, "ir.attachment", "res.partner")


def liberer_les_modeles(env, modeles=MODELES_D_ESSAI):
    """Aucune évaluation déjà là ne couvre plus ces modèles (annulé avec l'essai)."""
    Assessment = env["privacy.anonymization.assessment"].sudo()
    if "applies_to_model" in Assessment._fields:
        Assessment.search([("applies_to_model", "in", list(modeles))]).write(
            {"applies_to_model": False})


def evaluation_valide(env, modele, responsable, societe=None, **extra):
    """Une évaluation d'anonymisation qui permet d'anonymiser `modele` : tout y est."""
    superviseur = env["res.partner"].create({
        "name": "Superviseure loi25d", "email": "superviseure-loi25d@example.invalid"})
    vals = {
        "name": "Évaluation loi25d %s" % modele,
        "dataset_description": "Jeu d'essai loi25d",
        "applies_to_model": modele,
        "company_id": societe.id if societe else False,
        "intended_purposes": "Statistiques d'essai",
        "supervisor_partner_id": superviseur.id,
        "supervisor_competence": "Essai",
        "direct_identifiers_removed": True,
        "identifiers_list": "nom, courriel",
        # « Très faibles » : ce que l'article 7 du règlement demande.
        "individualization_risk": "very_low",
        "correlation_risk": "very_low",
        "inference_risk": "very_low",
        "techniques_used": "suppression",
        "protection_measures": "droits d'accès",
        "other_information_analysis": "aucune source publique",
        "reidentification_means": "hors de portée",
    }
    vals.update(extra)
    evaluation = env["privacy.anonymization.assessment"].create(vals)
    evaluation.action_start_analysis()
    evaluation.action_complete()
    evaluation.with_user(responsable).action_approve()
    return evaluation


class SocleDestruction(TransactionCase):
    """Le jeu d'essai commun : des responsables connus, une finalité, une personne."""

    def setUp(self):
        super().setUp()
        self.Request = self.env["privacy.destruction.request"]
        self.Register = self.env["privacy.destruction.register"]
        self.Consent = self.env["privacy.consent"]
        self.Assessment = self.env["privacy.anonymization.assessment"]
        self.Activity = self.env["mail.activity"]
        self.todo = self.env.ref("mail.mail_activity_data_todo")
        # Le registre, le journal et le certificat s'écrivent dans la langue de la société.
        self.env["res.lang"]._activate_lang("en_US")
        self.env.company.partner_id.lang = "en_US"
        self.assertEqual(self.Register._langue_du_registre(), "en_US")

        self.g_officier = self.env.ref("privacy_consent.group_privacy_officer")
        self.g_gestion = self.env.ref("privacy_consent.group_privacy_manager")
        self.g_usager = self.env.ref("privacy_consent.group_privacy_user")
        interne = self.env.ref("base.group_user")
        contacts = self.env.ref("base.group_partner_manager")
        # Les responsables déjà en base (administration, copie de production) fausseraient
        # le choix du destinataire.
        self.g_officier.sudo().write({"users": [(5, 0, 0)]})
        self.g_gestion.sudo().write({"users": [(5, 0, 0)]})
        self.env.company.partner_id.sudo().privacy_officer_partner_id = False
        Users = self.env["res.users"].with_context(no_reset_password=True)
        self.responsable = Users.create({
            "name": "Responsable loi25d", "login": "responsable-loi25d@example.invalid",
            "email": "responsable-loi25d@example.invalid",
            "groups_id": [(6, 0, [interne.id, contacts.id, self.g_officier.id])]})
        self.gestionnaire = Users.create({
            "name": "Gestionnaire loi25d", "login": "gestionnaire-loi25d@example.invalid",
            "email": "gestionnaire-loi25d@example.invalid",
            "groups_id": [(6, 0, [interne.id, contacts.id, self.g_gestion.id])]})
        self.assertLess(self.responsable.id, self.gestionnaire.id)

        self.finalite = self.env["privacy.purpose"].create({
            "code": "Tloi25D", "name": "Finalité d'essai loi25d",
            "default_validity_days": 180, "plain_language_summary": "Essai loi25d."})
        self.politique = self.env["privacy.retention.policy"].create({
            "purpose_id": self.finalite.id, "retention_days": 30,
            "trigger_on": "both", "destruction_method": "delete"})
        self.personne = self.env["res.partner"].create({
            "name": "Personne loi25d", "email": "personne-loi25d@example.invalid"})

    # -- outils ---------------------------------------------------------------

    def _consentement(self, statut="expired", personne=None):
        maintenant = fields.Datetime.now()
        vals = {
            "subject_partner_id": (personne or self.personne).id,
            "purpose_id": self.finalite.id,
            "status": statut,
            "granted_at": maintenant - timedelta(days=400),
            "expires_at": maintenant - timedelta(days=200),
        }
        if statut == "withdrawn":
            vals["withdrawn_at"] = maintenant - timedelta(days=250)
        return self.Consent.create(vals)

    def _demande(self, consentement, echue=True, **extra):
        vals = {
            "consent_id": consentement.id,
            "policy_id": self.politique.id,
            "trigger_date": fields.Datetime.now() - timedelta(days=200),
            "scheduled_date": fields.Date.today() + timedelta(days=-1 if echue else 30),
        }
        vals.update(extra)
        return self.Request.create(vals)

    def _approuvee(self, consentement, **extra):
        demande = self._demande(consentement, **extra)
        demande.with_user(self.gestionnaire).action_approve()
        return demande

    @contextmanager
    def _justifie(self, *consentements):
        """Fait dire à ces consentements, comme le ferait un pont, qu'ils justifient
        encore quelque chose."""
        ids = {c.id for c in consentements}
        classe = type(self.env["privacy.consent"])
        d_origine = classe._privacy_still_justifies

        def faux(soi):
            justifie = list(d_origine(soi))
            if soi.id in ids:
                justifie.append({"model": "x.essai", "count": 2, "label": ETIQUETTE})
            return justifie

        with patch.object(classe, "_privacy_still_justifies", faux):
            yield

    def _envois(self):
        """Tout ce par quoi un message part : le courriel, la notification, et l'envoi
        différé de `mail_post_defer`."""
        self.env.flush_all()
        self.assertIn("mail.message.schedule", self.env)
        return tuple(
            self.env[modele].sudo().with_context(active_test=False).search_count([])
            for modele in ("mail.mail", "mail.notification", "mail.message.schedule"))

    def _taches(self, fiche):
        return self.Activity.search([
            ("res_model", "=", fiche._name), ("res_id", "=", fiche.id),
            ("activity_type_id", "=", self.todo.id)])

    def _messages(self, fiche, fragment):
        # Ce qui se lit au fil : l'avis d'assignation d'une tâche (`user_notification`)
        # reprend le texte de la tâche et ne s'y affiche pas.
        return self.env["mail.message"].sudo().search([
            ("model", "=", fiche._name), ("res_id", "=", fiche.id),
            ("message_type", "!=", "user_notification"),
            ("body", "ilike", fragment)])

    def _piece(self, nom="piece-loi25d.txt"):
        return self.env["ir.attachment"].create({"name": nom, "datas": "Qm9uam91cg=="})

    def _calendrier(self, code, methode):
        return self.env["privacy.retention.calendar"].create({
            "name": "Conservation loi25d (%s)" % methode, "code": code,
            "document_type": "contract", "legal_basis": "Essai",
            "active_retention_years": 0, "semi_active_retention_years": 0,
            "destruction_method": methode})

    def _classer(self, fiche, calendrier, sujet=None):
        return self.env["privacy.document.classification"].create({
            "res_model": fiche._name, "res_id": fiche.id,
            "pi_category": "identification", "retention_calendar_id": calendrier.id,
            "subject_partner_id": sujet.id if sujet else False})

    def _demande_documentaire(self, classifications, calendrier, type_demande="document",
                              **extra):
        vals = {
            "request_type": type_demande,
            "classification_ids": [(6, 0, classifications.ids)],
            "trigger_date": fields.Datetime.now(),
            "scheduled_date": fields.Date.today(),
            "retention_calendar_id": calendrier.id,
        }
        vals.update(extra)
        demande = self.Request.create(vals)
        demande.with_user(self.gestionnaire).action_approve()
        return demande


# ---------------------------------------------------------------------------
# A8, A13 : la portée d'une destruction
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestPorteeDeLaDestruction(SocleDestruction):

    @contextmanager
    def _identifiants(self, nombre=3):
        """Compte les appels à l'effacement des identifiants, sans dépendre du module
        qui les porte."""
        classe = type(self.Request)
        appels = []

        def faux(soi, partner):
            appels.append(partner.id)
            return nombre

        with patch.object(classe, "_destroy_partner_credentials", faux):
            yield appels

    def test_une_echeance_de_consentement_laisse_les_identifiants_et_le_dossier(self):
        consentement = self._consentement()
        demande = self._approuvee(consentement)
        with self._identifiants() as appels:
            demande.with_user(self.responsable).action_execute()
        self.assertEqual(demande.state, "executed")
        self.assertFalse(consentement.exists(), "le consentement, lui, est détruit")
        self.assertEqual(appels, [], "les identifiants des projets de la personne sont effacés")
        self.assertEqual(demande.credentials_destroyed, 0)
        self.assertFalse(demande.nextcloud_activity_id)
        self.assertFalse(demande.nextcloud_folder_path)
        self.assertFalse(self._taches(demande), "aucune tâche de suppression du dossier client")
        self.assertNotIn("Project credentials (", demande.certificate_content)
        self.assertNotIn("Nextcloud files", demande.certificate_content)
        self.assertIn("Credentials Destroyed: 0", demande.certificate_content)
        self.assertIn("Nextcloud Folder: N/A", demande.certificate_content)
        entree = self.Register.search([("destruction_request_id", "=", demande.id)])
        self.assertEqual(len(entree), 1)
        self.assertNotIn("Nextcloud", entree.document_description)
        self.assertNotIn("Identifiants", entree.document_description)

    def test_une_demande_documentaire_laisse_les_identifiants_et_le_dossier(self):
        calendrier = self._calendrier("Tloi25DDOC", "delete")
        piece = self._piece()
        classification = self._classer(piece, calendrier, sujet=self.personne)
        demande = self._demande_documentaire(
            classification, calendrier, partner_id=self.personne.id)
        with self._identifiants() as appels:
            demande.with_user(self.responsable).action_execute()
        self.assertEqual(demande.state, "executed")
        self.assertFalse(piece.exists())
        self.assertEqual(appels, [])
        self.assertEqual(demande.credentials_destroyed, 0)
        self.assertFalse(demande.nextcloud_activity_id)
        self.assertFalse(demande.nextcloud_folder_path)

    def test_le_droit_a_l_effacement_efface_les_identifiants_et_demande_le_dossier(self):
        consentement = self._consentement()
        demande = self._approuvee(
            consentement, request_type="erasure_right", partner_id=self.personne.id)
        with self._identifiants(nombre=3) as appels:
            demande.action_execute()
        self.assertEqual(demande.state, "executed")
        self.assertEqual(appels, [self.personne.id])
        self.assertEqual(demande.credentials_destroyed, 3)
        self.assertTrue(demande.nextcloud_activity_id)
        self.assertEqual(demande.nextcloud_folder_path, "/Clients/Personne loi25d")
        self.assertIn("Project credentials (3)", demande.certificate_content)
        self.assertIn("Nextcloud files: MANUAL DELETION PENDING", demande.certificate_content)

    def test_un_identifiant_reel_survit_a_une_echeance_de_consentement(self):
        if "project.credential" not in self.env:
            self.skipTest("le module des identifiants de projet n'est pas installé")
        type_identifiant = self.env["project.credential.type"].search([], limit=1)
        if not type_identifiant:
            self.skipTest("aucun type d'identifiant : la fiche ne peut pas être créée")
        projet = self.env["project.project"].create({
            "name": "Mandat loi25d", "partner_id": self.personne.id})
        identifiant = self.env["project.credential"].create({
            "name": "Accès loi25d", "project_id": projet.id, "type_id": type_identifiant.id,
            "username": "essai-loi25d"})
        consentement = self._consentement()
        demande = self._approuvee(consentement)
        demande.with_user(self.responsable).action_execute()
        self.assertEqual(demande.state, "executed")
        self.assertTrue(identifiant.exists(), "l'identifiant du mandat a été effacé")
        self.assertEqual(identifiant.username, "essai-loi25d")

    def test_un_compteur_pose_a_la_main_n_est_pas_certifie(self):
        """`readonly` ne vaut qu'à l'écran : un compteur posé avant l'exécution ferait
        dire au certificat que des identifiants ont été détruits."""
        consentement = self._consentement()
        demande = self._approuvee(consentement)
        demande.sudo().write({"credentials_destroyed": 5,
                              "nextcloud_folder_path": "/Clients/Faux loi25d"})
        demande.with_user(self.responsable).action_execute()
        self.assertEqual(demande.credentials_destroyed, 0)
        self.assertFalse(demande.nextcloud_folder_path)
        self.assertNotIn("Project credentials (", demande.certificate_content)
        self.assertNotIn("Faux loi25d", demande.certificate_content)

    def test_le_certificat_ne_cite_l_effacement_que_pour_une_demande_d_effacement(self):
        echeance = self._approuvee(self._consentement())
        echeance.with_user(self.responsable).action_execute()
        self.assertNotIn("Right to erasure", echeance.certificate_content)
        self.assertNotIn("droit à l'effacement", echeance.certificate_content)
        autre = self.env["res.partner"].create({
            "name": "Autre personne loi25d", "email": "autre-loi25d@example.invalid"})
        effacement = self._approuvee(
            self._consentement(personne=autre), request_type="erasure_right",
            partner_id=autre.id)
        with self._identifiants(nombre=0):
            effacement.with_user(self.responsable).action_execute()
        self.assertIn("Right to erasure", effacement.certificate_content)


# ---------------------------------------------------------------------------
# A9 : la preuve ne part pas avant ce qu'elle justifie
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestPreuveRetenue(SocleDestruction):

    def test_seul_le_socle_ne_retient_rien(self):
        consentement = self._consentement()
        self.assertEqual(consentement._privacy_still_justifies(), [])
        self.assertEqual(consentement._privacy_justification_summary(), "")
        with self._justifie(consentement):
            self.assertEqual(consentement._privacy_justification_summary(), ETIQUETTE)

    def test_la_creation_saute_le_consentement_qui_justifie_encore_et_le_dit(self):
        retenu = self._consentement()
        autre = self.env["res.partner"].create({
            "name": "Libre loi25d", "email": "libre-loi25d@example.invalid"})
        libre = self._consentement(personne=autre)
        with self._justifie(retenu), self.assertLogs(JOURNAL, level="INFO") as journal:
            sautes = self.Request.cron_create_destruction_requests()
        self.assertFalse(self.Request.search([("consent_id", "=", retenu.id)]),
                         "une demande vise un consentement qui justifie encore quelque chose")
        self.assertEqual(len(self.Request.search([("consent_id", "=", libre.id)])), 1)
        self.assertGreaterEqual(sautes, 1)
        attendu = "privacy.consent %s is not proposed for destruction" % retenu.id
        self.assertTrue(any(attendu in ligne and ETIQUETTE in ligne for ligne in journal.output),
                        journal.output)
        # Le jour où il ne justifie plus rien, il est proposé.
        self.Request.cron_create_destruction_requests()
        self.assertEqual(len(self.Request.search([("consent_id", "=", retenu.id)])), 1)

    def test_l_approbation_est_refusee_tant_que_le_consentement_justifie(self):
        consentement = self._consentement()
        demande = self._demande(consentement)
        with self._justifie(consentement), self.assertRaises(UserError) as refus:
            demande.with_user(self.gestionnaire).action_approve()
        self.assertIn(ETIQUETTE, str(refus.exception))
        self.assertEqual(demande.state, "pending")
        self.assertFalse(demande.approved_by_id)
        demande.with_user(self.gestionnaire).action_approve()
        self.assertEqual(demande.state, "approved")

    def test_l_execution_reverifie_et_ne_touche_a_rien(self):
        consentement = self._consentement()
        demande = self._approuvee(consentement)
        with self._justifie(consentement), self.assertRaises(UserError) as refus:
            demande.with_user(self.responsable).action_execute()
        self.assertIn(ETIQUETTE, str(refus.exception))
        self.assertIn("cannot be executed", str(refus.exception),
                      "le refus vient après coup, d'une autre garde")
        self.assertEqual(demande.state, "approved")
        self.assertTrue(consentement.exists(), "la preuve est partie avant ce qu'elle justifie")
        self.assertFalse(self.Register.search([("destruction_request_id", "=", demande.id)]))

    def test_le_cron_ne_reclame_pas_l_approbation_d_une_demande_retenue(self):
        consentement = self._consentement()
        demande = self._demande(consentement)
        with self._justifie(consentement):
            self.Request.cron_process_scheduled_destructions()
            apres_un = self._envois()
            self.Request.cron_process_scheduled_destructions()
            # La retenue avise la personne responsable par UNE tâche, qui
            # n'est pas une demande d'approbation.
            tache = self._taches(demande)
            self.assertEqual(len(tache), 1, "la retenue avise une fois, par une tâche")
            self.assertEqual(tache, demande.hold_activity_id)
            self.assertEqual(tache.summary, "Destruction request on hold")
            self.assertNotIn("approbation", tache.summary,
                             "une approbation est réclamée pour rien")
            self.assertEqual(len(self._messages(demande, "Request on hold")), 1,
                             "le motif s'écrit au fil une fois, pas à chaque passage")
            self.assertEqual(demande.job_block_logged, "hold")
            self.assertEqual(self._envois(), apres_un,
                             "le second passage envoie de nouveau quelque chose")
        # La retenue levée, sa tâche part, la tâche d'approbation vient, et le motif se
        # réarme.
        self.Request.cron_process_scheduled_destructions()
        self.assertFalse(tache.exists(), "la tâche de retenue reste après la retenue")
        self.assertEqual(self._taches(demande).user_id, self.responsable)
        self.assertEqual(self._taches(demande).summary,
                         "Demande de destruction en attente d'approbation")
        self.assertFalse(demande.job_block_logged)

    def test_le_cron_n_execute_pas_une_demande_approuvee_retenue(self):
        consentement = self._consentement()
        demande = self._approuvee(consentement)
        with self._justifie(consentement):
            self.Request.cron_process_scheduled_destructions()
            self.Request.cron_process_scheduled_destructions()
        self.assertEqual(demande.state, "approved")
        self.assertTrue(consentement.exists())
        self.assertFalse(self._messages(demande, "Échec de l'exécution"),
                         "le refus revient en échec à chaque passage")
        self.assertEqual(len(self._messages(demande, "Request on hold")), 1)

    def test_un_effacement_garde_le_consentement_qui_justifie_encore(self):
        calendrier = self._calendrier("Tloi25DEFF", "delete")
        piece = self._piece()
        classification = self._classer(piece, calendrier, sujet=self.personne)
        consentement = self._consentement()
        demande = self._demande_documentaire(
            classification, calendrier, type_demande="erasure_right",
            partner_id=self.personne.id, consent_id=consentement.id,
            policy_id=self.politique.id)
        with self._justifie(consentement):
            self.assertFalse(demande._privacy_hold_reason(),
                             "une demande d'effacement est retenue par le consentement")
            try:
                demande.with_user(self.responsable).action_execute()
            except UserError as refus:
                self.fail("l'effacement est refusé à cause de la preuve gardée : %s" % refus)
        self.assertEqual(demande.state, "executed")
        self.assertFalse(piece.exists(), "les documents de la personne, eux, sont détruits")
        self.assertTrue(consentement.exists(), "la preuve est partie avant ce qu'elle justifie")
        self.assertFalse(demande.consent_applied)
        self.assertIn(ETIQUETTE, demande.consent_refused_reason)
        self.assertIn("NOT DESTROYED", demande.certificate_content)
        self.assertNotIn("- Enregistrement de consentement / Consent record",
                         demande.certificate_content)
        # Le registre atteste les documents, pas le consentement resté en place.
        entree = self.Register.search([("destruction_request_id", "=", demande.id)])
        self.assertEqual(len(entree), 1)
        self.assertFalse(entree.res_model, "le registre désigne le consentement comme détruit")
        self.assertFalse(entree.res_id)
        self.assertFalse(entree.res_name)
        self.assertIn("Consent NOT destroyed", entree.document_description)
        self.assertIn(ETIQUETTE, entree.document_description)

    def test_la_demande_affiche_ce_qui_la_retient(self):
        consentement = self._consentement()
        demande = self._demande(consentement)
        self.assertFalse(demande.justification_hold)
        with self._justifie(consentement):
            demande.invalidate_recordset(["justification_hold"])
            self.assertEqual(demande.justification_hold, ETIQUETTE)
            consentement.invalidate_recordset(["destruction_hold_reason"])
            self.assertEqual(consentement.destruction_hold_reason, ETIQUETTE)


# ---------------------------------------------------------------------------
# A10 : « approuvé par »
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestApprobateur(SocleDestruction):

    def _reprise(self):
        chemin = os.path.join(os.path.dirname(__file__), "..", "migrations", "18.0.6.5.0",
                              "post-destruction.py")
        spec = importlib.util.spec_from_file_location("reprise_loi25_destruction", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_l_approbation_ecrit_qui_approuve_et_quand(self):
        demande = self._demande(self._consentement())
        self.assertFalse(demande.approved_by_id)
        avant = fields.Datetime.now().replace(microsecond=0)
        demande.with_user(self.gestionnaire).action_approve()
        self.assertEqual(demande.approved_by_id, self.gestionnaire)
        self.assertGreaterEqual(demande.approved_at, avant)

    def test_le_registre_lit_l_approbateur_pas_l_executant(self):
        demande = self._approuvee(self._consentement())
        demande.with_user(self.responsable).action_execute()
        entree = self.Register.search([("destruction_request_id", "=", demande.id)])
        self.assertEqual(len(entree), 1)
        self.assertEqual(entree.approved_by_id, self.gestionnaire,
                         "« approuvé par » reprend la personne qui exécute")
        self.assertEqual(entree.destroyed_by_id, self.responsable)
        self.assertEqual(demande.executed_by_id, self.responsable)
        self.assertIn("Approved By: Gestionnaire loi25d", demande.certificate_content)

    def test_sous_le_travail_planifie_l_approbateur_reste_la_personne(self):
        demande = self._approuvee(self._consentement())
        self.Request.cron_process_scheduled_destructions()
        self.assertEqual(demande.state, "executed")
        entree = self.Register.search([("destruction_request_id", "=", demande.id)])
        self.assertEqual(entree.approved_by_id, self.gestionnaire)
        self.assertEqual(entree.destroyed_by_id.id, SUPERUSER_ID)

    def test_l_approbateur_ne_s_ecrit_pas_a_la_main(self):
        demande = self._demande(self._consentement())
        with self.assertRaises(UserError):
            demande.with_user(self.gestionnaire).write({"approved_by_id": self.responsable.id})
        with self.assertRaises(UserError):
            demande.with_user(self.gestionnaire).write({
                "approved_at": fields.Datetime.now() - timedelta(days=30)})
        autre = self._consentement(personne=self.env["res.partner"].create({
            "name": "Autre loi25d", "email": "autre-a10-loi25d@example.invalid"}))
        with self.assertRaises(UserError):
            self._demande(autre, approved_by_id=self.responsable.id)
        par_defaut = self.Request.with_context(
            default_approved_by_id=self.responsable.id).create({
                "consent_id": autre.id, "policy_id": self.politique.id,
                "trigger_date": fields.Datetime.now(),
                "scheduled_date": fields.Date.today()})
        self.assertFalse(par_defaut.approved_by_id,
                         "une valeur par défaut du contexte nomme un approbateur")
        # Vider l'approbateur efface qui a approuvé : refusé aussi.
        demande.with_user(self.gestionnaire).action_approve()
        with self.assertRaises(UserError):
            demande.with_user(self.gestionnaire).write({"approved_by_id": False})
        self.assertEqual(demande.approved_by_id, self.gestionnaire)

    def test_une_ecriture_directe_de_l_etat_consigne_aussi_l_approbateur(self):
        demande = self._demande(self._consentement())
        demande.with_user(self.gestionnaire).write({"state": "approved"})
        self.assertEqual(demande.approved_by_id, self.gestionnaire)
        self.assertTrue(demande.approved_at)
        # Réécrire le même état ne change pas l'approbateur.
        demande.with_user(self.responsable).write({"state": "approved"})
        self.assertEqual(demande.approved_by_id, self.gestionnaire)
        nee_approuvee = self.Request.with_user(self.gestionnaire).create({
            "consent_id": self._consentement(personne=self.env["res.partner"].create({
                "name": "Née approuvée loi25d",
                "email": "nee-loi25d@example.invalid"})).id,
            "policy_id": self.politique.id, "state": "approved",
            "trigger_date": fields.Datetime.now(), "scheduled_date": fields.Date.today()})
        self.assertEqual(nee_approuvee.approved_by_id, self.gestionnaire)

    def _sans_approbateur(self, demande):
        """Une demande approuvée avant que l'approbation soit consignée."""
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_destruction_request SET approved_by_id = NULL, approved_at = NULL "
            "WHERE id = %s", (demande.id,))
        demande.invalidate_recordset(["approved_by_id", "approved_at"])
        self.assertFalse(demande.approved_by_id)

    def test_une_demande_sans_approbateur_ne_s_execute_pas(self):
        consentement = self._consentement()
        demande = self._approuvee(consentement)
        self._sans_approbateur(demande)
        # Le refus vient AVANT tout effet. Le registre refuse lui aussi une demande sans
        # approbateur, mais APRÈS la destruction : sans lire que la destruction n'a pas été
        # lancée, son refus passait pour celui de l'exécution (mutant D20).
        with patch.object(type(demande), "_execute_destruction", autospec=True) as destruction:
            with self.assertRaises(UserError) as refus:
                demande.with_user(self.responsable).action_execute()
        self.assertFalse(destruction.called, "la destruction a été lancée avant le refus")
        self.assertIn("no recorded approver", str(refus.exception))
        self.assertIn("Send this request back to pending", str(refus.exception))
        self.assertTrue(consentement.exists(), "la destruction a eu lieu avant le refus")
        self.assertEqual(demande.state, "approved")
        # Le travail planifié la laisse, le dit une fois, et ne rejoue pas d'échec.
        self.Request.cron_process_scheduled_destructions()
        self.Request.cron_process_scheduled_destructions()
        self.assertTrue(consentement.exists())
        self.assertEqual(len(self._messages(demande, "no recorded approver")), 1)
        self.assertFalse(self._messages(demande, "Échec de l'exécution"))

    def test_le_registre_refuse_lui_aussi_une_demande_sans_approbateur(self):
        demande = self._approuvee(self._consentement())
        self._sans_approbateur(demande)
        levee = None
        try:
            with self.env.cr.savepoint():
                self.Register.create_from_destruction_request(demande)
        except Exception as exc:  # une erreur de base n'est pas le refus attendu
            levee = exc
        self.assertIsInstance(levee, UserError, "le registre n'a pas refusé : %r" % levee)
        self.assertIn("no recorded approver", str(levee))
        self.assertFalse(self.Register.search([("destruction_request_id", "=", demande.id)]))

    def test_la_reprise_retrouve_l_approbateur_d_une_demande_deja_approuvee(self):
        def nouvelle(nom):
            return self._demande(self._consentement(personne=self.env["res.partner"].create({
                "name": nom, "email": "%s@example.invalid" % nom.lower().replace(" ", "-")})))

        def approuver(demande, usager=None):
            # La reprise lit, à côté de la phrase, le suivi du champ « État »
            # écrit par la même personne dans la même transaction. Le suivi d'une
            # transaction s'écrit sous le compte de son PREMIER geste suivi : en service
            # chaque geste a la sienne ; ici on solde ceux de la création d'abord.
            self.env.flush_all()
            self.env.cr.precommit.run()
            if usager is None:
                demande.action_approve()
            else:
                demande.with_user(usager).action_approve()
            self.env.flush_all()
            self.env.cr.precommit.run()
            return demande

        demande = approuver(self._demande(self._consentement()), self.gestionnaire)
        self._sans_approbateur(demande)
        autre = approuver(nouvelle("Sans message loi25d"), self.gestionnaire)
        self._sans_approbateur(autre)
        self._messages(autre, "Demande de destruction approuvée").unlink()
        autre.with_user(self.gestionnaire).message_post(body="Note sans rapport loi25d")

        # Approuvée par le compte système : ce compte n'approuve rien.
        par_le_systeme = approuver(nouvelle("Par le système loi25d"))
        self._sans_approbateur(par_le_systeme)
        # Un approbateur déjà consigné ne se réécrit pas.
        deja = approuver(nouvelle("Déjà consignée loi25d"), self.gestionnaire)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_destruction_request SET approved_by_id = %s WHERE id = %s",
            (self.responsable.id, deja.id))
        deja.invalidate_recordset(["approved_by_id"])
        # Une demande déjà exécutée n'est pas reprise : son entrée de registre est scellée.
        executee = approuver(nouvelle("Déjà exécutée loi25d"), self.gestionnaire)
        executee.with_user(self.responsable).action_execute()
        self._sans_approbateur(executee)
        self.env.flush_all()
        # Le suivi du champ « État » s'écrit à la validation : la reprise le lit.
        self.env.cr.precommit.run()
        avant = self._envois()
        self._reprise().migrate(self.env.cr, "18.0.6.4.0")
        self.assertEqual(demande.approved_by_id, self.gestionnaire)
        self.assertTrue(demande.approved_at)
        self.assertFalse(autre.approved_by_id, "un approbateur est inventé sans trace")
        self.assertFalse(par_le_systeme.approved_by_id,
                         "le compte système est repris comme approbateur")
        self.assertEqual(deja.approved_by_id, self.responsable,
                         "un approbateur consigné est réécrit")
        self.assertFalse(executee.approved_by_id, "une demande exécutée est reprise")
        self.assertEqual(self._envois(), avant, "une montée de version n'envoie rien")
        demande.with_user(self.responsable).action_execute()
        entree = self.Register.search([("destruction_request_id", "=", demande.id)])
        self.assertEqual(entree.approved_by_id, self.gestionnaire)


    def test_la_reprise_fige_la_methode_ou_renvoie_en_attente(self):
        """Une demande approuvée avant la 6.5.0 n'a pas de méthode consignée. Sans
        reprise, l'exécution prendrait la méthode calculée aujourd'hui, que personne
        n'a approuvée. La reprise fige la méthode que la demande nomme quand c'est la
        même ; sinon elle renvoie la demande en attente, sans rien envoyer."""
        self.politique.destruction_method = "anonymize"

        def sans_methode(demande):
            self.env.flush_all()
            self.env.cr.execute(
                "UPDATE privacy_destruction_request SET approved_method = NULL "
                "WHERE id = %s", (demande.id,))
            demande.invalidate_recordset(["approved_method"])
            self.assertFalse(demande.approved_method)

        def personne(nom):
            return self.env["res.partner"].create({
                "name": "%s loi25d" % nom,
                "email": "%s-loi25d@example.invalid" % nom.lower().replace(" ", "-")})

        # Un effacement en anonymisation, sans évaluation : aujourd'hui, il supprimerait.
        effacement = self._approuvee(
            self._consentement(), request_type="erasure_right", partner_id=self.personne.id)
        sans_methode(effacement)
        self.assertEqual(effacement._privacy_resolve_method(), "delete")
        # Une demande ordinaire : la méthode calculée est celle qu'elle nomme.
        ordinaire = self._approuvee(self._consentement(personne=personne("Ordinaire")))
        sans_methode(ordinaire)
        self.assertEqual(ordinaire._privacy_resolve_method(), "anonymize")
        consignee = self._approuvee(self._consentement(personne=personne("Consignee")))
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_destruction_request SET approved_method = 'archive' "
            "WHERE id = %s", (consignee.id,))
        consignee.invalidate_recordset(["approved_method"])
        en_attente = self._demande(self._consentement(personne=personne("En attente")))
        notes_avant = len(effacement.message_ids)
        avant = self._envois()
        self._reprise().migrate(self.env.cr, "18.0.6.4.0")
        self.assertEqual(ordinaire.approved_method, "anonymize",
                         "la reprise n'a pas figé la méthode nommée")
        self.assertEqual(ordinaire.state, "approved")
        self.assertEqual(effacement.state, "pending",
                         "une méthode que personne n'a approuvée est gardée")
        self.assertFalse(effacement.approved_method)
        self.assertFalse(effacement.approved_by_id)
        self.assertEqual(len(effacement.message_ids), notes_avant + 1,
                         "le renvoi en attente ne se dit pas dans le fil")
        self.assertEqual(consignee.approved_method, "archive",
                         "une méthode consignée est réécrite")
        self.assertFalse(en_attente.approved_method,
                         "une demande en attente reçoit une méthode")
        self.assertEqual(self._envois(), avant, "une montée de version n'envoie rien")
        # Rejouable : rien ne bouge au second passage.
        self._reprise().migrate(self.env.cr, "18.0.6.4.0")
        self.assertEqual(ordinaire.approved_method, "anonymize")
        self.assertEqual(effacement.state, "pending")
        self.assertEqual(len(effacement.message_ids), notes_avant + 1)
        # Approuvée de nouveau, elle fige la méthode qu'on lui voit.
        effacement.with_user(self.gestionnaire).action_approve()
        self.assertEqual(effacement.approved_method, "delete")


# ---------------------------------------------------------------------------
# A16 : une tâche va à quelqu'un qui la lit
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestDestinataireDesTaches(SocleDestruction):

    def _passer(self):
        self.Request.cron_process_scheduled_destructions()
        self.env.flush_all()

    def _designer(self, usager):
        self.env.company.partner_id.sudo().privacy_officer_partner_id = usager.partner_id

    def test_la_tache_d_approbation_va_au_responsable_designe_de_la_societe(self):
        self._designer(self.gestionnaire)
        demande = self._demande(self._consentement())
        self._passer()
        tache = self._taches(demande)
        self.assertEqual(len(tache), 1)
        self.assertEqual(tache.user_id, self.gestionnaire,
                         "le responsable désigné passe avant le groupe")

    def test_sans_designation_elle_va_au_groupe_des_responsables_jamais_au_systeme(self):
        demande = self._demande(self._consentement())
        self._passer()
        tache = self._taches(demande)
        self.assertEqual(len(tache), 1)
        self.assertNotEqual(tache.user_id.id, SUPERUSER_ID, "la tâche va au compte système")
        self.assertEqual(tache.user_id, self.responsable)
        self._passer()
        self.assertEqual(len(self._taches(demande)), 1, "une tâche par passage")

    def test_un_responsable_passe_avant_un_gestionnaire_plus_ancien(self):
        # Le groupe des responsables implique celui des gestionnaires : lus dans le
        # mauvais ordre, le plus ancien compte des deux groupes l'emporterait.
        self.responsable.active = False
        recent = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Responsable récente loi25d", "login": "recente-loi25d@example.invalid",
            "email": "recente-loi25d@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id, self.g_officier.id])]})
        self.assertLess(self.gestionnaire.id, recent.id)
        demande = self._demande(self._consentement())
        self._passer()
        self.assertEqual(self._taches(demande).user_id, recent,
                         "un gestionnaire passe avant la personne responsable")

    def test_jamais_a_un_compte_archive_ni_a_un_compte_du_portail(self):
        portail = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Portail loi25d", "login": "portail-loi25d@example.invalid",
            "email": "portail-loi25d@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})
        self._designer(portail)
        self.responsable.active = False
        demande = self._demande(self._consentement())
        self._passer()
        self.assertEqual(self._taches(demande).user_id, self.gestionnaire)

    def test_un_designe_qui_ne_peut_pas_approuver_ne_la_recoit_pas(self):
        lecteur = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Lectrice loi25d", "login": "lectrice-loi25d@example.invalid",
            "email": "lectrice-loi25d@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id, self.g_usager.id])]})
        self._designer(lecteur)
        demande = self._demande(self._consentement())
        self._passer()
        self.assertEqual(self._taches(demande).user_id, self.responsable,
                         "la tâche d'approuver va à quelqu'un qui ne peut pas approuver")

    def test_un_compte_que_personne_ne_lit_n_est_pas_un_destinataire(self):
        Users = self.env["res.users"].with_context(no_reset_password=True)
        archive = Users.create({
            "name": "Archivé loi25d", "login": "archive-loi25d@example.invalid",
            "email": "archive-loi25d@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        archive.active = False
        portail = Users.create({
            "name": "Portail seul loi25d", "login": "portail-seul-loi25d@example.invalid",
            "email": "portail-seul-loi25d@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})
        systeme = self.env["res.users"].browse(SUPERUSER_ID)
        # Odoo refuse de le réactiver, une requête SQL non : même actif, ce compte n'est
        # pas une personne.
        self.env.flush_all()
        self.env.cr.execute("UPDATE res_users SET active = true WHERE id = %s", (SUPERUSER_ID,))
        systeme.invalidate_recordset(["active"])
        self.assertTrue(systeme.active)
        self.assertEqual(self.Request._privacy_person(self.responsable), self.responsable)
        self.assertFalse(self.Request._privacy_person(archive), "un compte archivé")
        self.assertFalse(self.Request._privacy_person(portail), "un compte du portail")
        self.assertFalse(self.Request._privacy_person(systeme), "le compte système")
        self.assertFalse(self.Request._privacy_person(self.env["res.users"]))

    def test_le_droit_se_juge_sur_les_societes_de_la_personne(self):
        """Un bouton porte les sociétés cochées par la personne qui clique. Juger le droit
        d'un autre compte avec elles le refuse à tort, ou lève."""
        autre_societe = self.env["res.company"].create({"name": "Autre société A16 loi25d"})
        ailleurs = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Responsable ailleurs loi25d",
            "login": "ailleurs-loi25d@example.invalid",
            "email": "ailleurs-loi25d@example.invalid",
            "company_id": autre_societe.id, "company_ids": [(6, 0, [autre_societe.id])],
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id, self.g_officier.id])]})
        demande = self._demande(self._consentement(), company_id=autre_societe.id)
        # La fiche telle qu'un bouton la reçoit : avec les sociétés cochées par la
        # personne qui clique, dont « ailleurs » n'est pas membre.
        cochees = {"allowed_company_ids": [self.env.company.id]}
        self.assertNotIn(self.env.company, ailleurs.company_ids)
        try:
            choisi = self.Request.with_context(**cochees)._privacy_responsible_user(
                demande.with_context(**cochees), operation="write")
        except AccessError as refus:
            self.fail("le droit est jugé sur les sociétés de qui lance : %s" % refus)
        self.assertEqual(choisi, ailleurs)

    def test_la_revue_d_une_campagne_ne_va_pas_a_un_approbateur_archive(self):
        calendrier = self._calendrier("Tloi25DCMP", "manual")
        contact = self.env["res.partner"].create({
            "name": "Ignoré loi25d", "email": "ignore-loi25d@example.invalid"})
        self._classer(contact, calendrier, sujet=contact)
        ancien = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Ancien responsable loi25d", "login": "ancien-loi25d@example.invalid",
            "email": "ancien-loi25d@example.invalid",
            "groups_id": [(6, 0, [
                self.env.ref("base.group_user").id,
                self.env.ref("base.group_partner_manager").id, self.g_officier.id])]})
        campagne = self.env["privacy.destruction.campaign"].create({
            "name": "Campagne A16 loi25d", "retention_calendar_id": calendrier.id,
            "cutoff_date": fields.Date.today() + timedelta(days=1)})
        campagne.action_scan()
        campagne.with_user(ancien).action_approve()
        self.assertEqual(campagne.approved_by_id, ancien)
        ancien.active = False
        # Exécutée sans personne au clavier, comme le ferait un travail planifié.
        campagne.action_execute()
        self.assertTrue(campagne.line_ids.filtered(lambda l: l.state == "skipped"))
        tache = self._taches(campagne)
        self.assertEqual(len(tache), 1)
        self.assertEqual(tache.user_id, self.responsable)

    def test_sans_personne_aucune_tache_et_elle_vient_des_qu_un_responsable_existe(self):
        self.responsable.active = False
        self.gestionnaire.active = False
        demande = self._demande(self._consentement())
        with self.assertLogs(JOURNAL, level="WARNING") as journal:
            self._passer()
        self.assertFalse(self._taches(demande))
        self.assertTrue(any("nobody can be asked" in ligne for ligne in journal.output))
        self.gestionnaire.active = True
        self._passer()
        self.assertEqual(self._taches(demande).user_id, self.gestionnaire)

    def test_le_compte_d_administration_passe_apres_les_autres_membres(self):
        """A18 : chaque montée réinscrit ce compte au groupe des responsables, et chez un
        client c'est celui de l'intégrateur. Son identifiant est le plus petit."""
        admin = self.env.ref("base.user_admin")
        admin.sudo().write({"active": True, "groups_id": [(4, self.g_officier.id)]})
        self.assertLess(admin.id, self.responsable.id)
        demande = self._demande(self._consentement())
        self._passer()
        self.assertEqual(self._taches(demande).user_id, self.responsable)
        # Seul dans le groupe, il la reçoit : mieux vaut lui que personne.
        self.responsable.active = False
        self.gestionnaire.active = False
        autre = self._demande(self._consentement(personne=self.env["res.partner"].create({
            "name": "Autre A18 loi25d", "email": "autre-a18-loi25d@example.invalid"})))
        self._passer()
        self.assertEqual(self._taches(autre).user_id, admin)

    def test_l_echeance_est_le_jour_du_destinataire(self):
        self.responsable.tz = "Pacific/Auckland"
        demande = self._demande(self._consentement(), scheduled_date="2031-03-01")
        with freeze_time("2031-03-10 20:00:00"):
            self._passer()
        self.assertEqual(str(self._taches(demande).date_deadline), "2031-03-11")

    def test_la_revue_manuelle_sous_le_travail_planifie_va_au_responsable(self):
        self.politique.destruction_method = "manual"
        demande = self._approuvee(self._consentement())
        self._passer()
        self.assertEqual(demande.state, "executed")
        taches = self._taches(demande)
        self.assertEqual(len(taches), 1)
        self.assertEqual(taches.user_id, self.responsable)

    def test_la_revue_manuelle_reste_a_la_personne_qui_execute(self):
        self.politique.destruction_method = "manual"
        demande = self._approuvee(self._consentement())
        demande.with_user(self.gestionnaire).sudo().action_execute()
        self.assertEqual(self._taches(demande).user_id, self.gestionnaire)

    def test_le_dossier_nextcloud_d_un_effacement_va_au_responsable(self):
        demande = self._approuvee(
            self._consentement(), request_type="erasure_right", partner_id=self.personne.id)
        self._passer()
        self.assertEqual(demande.state, "executed")
        self.assertEqual(demande.nextcloud_activity_id.user_id, self.responsable)

    def test_sans_personne_le_dossier_nextcloud_n_est_pas_dit_en_attente(self):
        demande = self._approuvee(
            self._consentement(), request_type="erasure_right", partner_id=self.personne.id)
        self.responsable.active = False
        self.gestionnaire.active = False
        self._passer()
        self.assertEqual(demande.state, "executed")
        self.assertFalse(demande.nextcloud_activity_id)
        self.assertFalse(demande.nextcloud_folder_path)
        self.assertNotIn("MANUAL DELETION PENDING", demande.certificate_content)
        self.assertIn("NEXTCLOUD: the client folder was NOT scheduled", demande.execution_log)

    def test_la_reprise_reattribue_les_taches_du_compte_systeme_sans_rien_envoyer(self):
        chemin = os.path.join(os.path.dirname(__file__), "..", "migrations", "18.0.6.5.0",
                              "post-destruction.py")
        spec = importlib.util.spec_from_file_location("reprise_loi25_destruction_a16", chemin)
        reprise = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reprise)
        demande = self._demande(self._consentement())
        annulee = self._demande(self._consentement(personne=self.env["res.partner"].create({
            "name": "Annulée loi25d", "email": "annulee-loi25d@example.invalid"})))
        annulee.action_cancel()

        def orpheline(fiche, usager=SUPERUSER_ID):
            return self.Activity.with_context(mail_activity_quick_update=True).create({
                "res_model_id": self.env["ir.model"]._get(fiche._name).id,
                "res_id": fiche.id, "activity_type_id": self.todo.id,
                "summary": "Tâche orpheline loi25d", "user_id": usager})

        au_systeme = orpheline(demande)
        sur_annulee = orpheline(annulee)
        a_quelqu_un = orpheline(demande, usager=self.gestionnaire.id)
        self.env.flush_all()
        avant = self._envois()
        reprise.migrate(self.env.cr, "18.0.6.4.0")
        self.assertEqual(au_systeme.user_id, self.responsable)
        self.assertEqual(sur_annulee.user_id.id, SUPERUSER_ID)
        self.assertEqual(a_quelqu_un.user_id, self.gestionnaire)
        self.assertEqual(self._envois(), avant, "la reprise a notifié quelqu'un")
        # Rejouable, et sans personne la tâche reste où elle est.
        reprise.migrate(self.env.cr, "18.0.6.4.0")
        self.assertEqual(au_systeme.user_id, self.responsable)
        seconde = orpheline(demande)
        self.responsable.active = False
        self.gestionnaire.active = False
        self.env.ref("base.user_admin").sudo().write(
            {"groups_id": _sans_role_vie_privee(self.env, self.g_officier, self.g_gestion)})
        reprise.migrate(self.env.cr, "18.0.6.4.0")
        self.assertEqual(seconde.user_id.id, SUPERUSER_ID,
                         "une tâche est donnée à un compte qui n'est pas responsable")

    def test_l_alerte_d_integrite_va_au_responsable_une_fois(self):
        demande = self._approuvee(self._consentement())
        demande.with_user(self.responsable).action_execute()
        entree = self.Register.search([("destruction_request_id", "=", demande.id)])
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_destruction_register SET verification_hash = 'faux-loi25d' "
            "WHERE id = %s", (entree.id,))
        self.env.invalidate_all()
        # Le registre ne porte pas de fil : une activité n'y a jamais pu être créée, et le
        # travail quotidien échouait sur la première entrée rompue.
        self.assertGreaterEqual(self.Register.cron_verify_chain_integrity(), 1)
        self.assertGreaterEqual(self.Register.cron_verify_chain_integrity(), 1)
        avis = self.env["mail.message"].sudo().search([
            ("model", "=", "privacy.destruction.register"),
            ("message_type", "=", "user_notification")])
        premiere = self.Register.search([], order="company_id, id").filtered(
            lambda e: e.id in avis.mapped("res_id"))
        self.assertEqual(len(avis), 1, "un avis par entrée rompue, pas un par passage")
        self.assertEqual(avis.partner_ids, self.responsable.partner_id,
                         "l'alerte ne va pas au responsable")
        self.assertEqual(len(premiere), 1)
        self.assertIn(premiere.register_number, avis.body)
        # Sans personne : l'erreur reste au journal, le travail rend son compte.
        avis.unlink()
        # La mémoire de l'alerte est l'empreinte de l'ensemble rompu.
        self.env["ir.config_parameter"].sudo().set_param(
            self.Register._INTEGRITY_ALERT_KEY, False)
        self.responsable.active = False
        self.gestionnaire.active = False
        self.env.ref("base.user_admin").sudo().active = False
        with self.assertLogs(
                "odoo.addons.privacy_consent.models.privacy_destruction_register",
                level="ERROR") as journal:
            self.assertGreaterEqual(self.Register.cron_verify_chain_integrity(), 1)
        self.assertTrue(any("nobody to tell" in ligne for ligne in journal.output))

    def test_la_reevaluation_due_va_a_quelqu_un_qui_la_lit(self):
        liberer_les_modeles(self.env)
        # L'autrice se donne à la création. L'écrire après l'approbation la
        # retire (ce champ est de ceux que l'approbation couvre).
        evaluation = evaluation_valide(
            self.env, M_TITRE, self.responsable, assessed_by_id=SUPERUSER_ID)
        self.assertTrue(evaluation.approved_by_id, "le jeu d'essai n'est plus approuvé")
        parti = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Autrice partie loi25d", "login": "partie-loi25d@example.invalid",
            "email": "partie-loi25d@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        seconde = evaluation_valide(
            self.env, M_SECTEUR, self.responsable, assessed_by_id=parti.id)
        parti.active = False
        tenue = evaluation_valide(
            self.env, M_ETIQUETTE, self.responsable, assessed_by_id=self.gestionnaire.id)
        self.assertTrue(seconde.approved_by_id and tenue.approved_by_id)
        with freeze_time(fields.Datetime.now() + timedelta(days=400)):
            self.Assessment.cron_check_reassessment_due()
        self.assertEqual(evaluation.state, "reassessment_due")
        self.assertEqual(self._taches(evaluation).user_id, self.responsable)
        self.assertEqual(self._taches(seconde).user_id, self.responsable,
                         "la tâche va à un compte archivé")
        self.assertEqual(self._taches(tenue).user_id, self.gestionnaire,
                         "l'autrice de l'évaluation, quand son compte est lu, la reçoit")


# ---------------------------------------------------------------------------
# B3 : pas d'anonymisation sans évaluation
# ---------------------------------------------------------------------------

@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestEvaluationExigee(SocleDestruction):

    def setUp(self):
        super().setUp()
        # Aucune évaluation déjà en base ne doit couvrir les modèles de ces essais.
        liberer_les_modeles(self.env)
        self.calendrier = self._calendrier("Tloi25DANO", "anonymize")

    def _demande_anonymisante(self):
        piece = self._piece()
        classification = self._classer(piece, self.calendrier)
        return piece, self._demande_documentaire(classification, self.calendrier)

    def test_une_anonymisation_sans_evaluation_est_refusee(self):
        piece, demande = self._demande_anonymisante()
        # Rien détruit et un document resté faute d'évaluation, la demande
        # LÈVE et reste approuvée. Elle se fermait « exécutée », certificat à l'appui.
        with self.assertRaises(UserError) as refus, self.env.cr.savepoint():
            demande.with_user(self.responsable).action_execute()
        self.assertIn("no anonymization assessment covers this model", str(refus.exception))
        demande.invalidate_recordset()
        self.assertEqual(demande.state, "approved")
        self.assertTrue(piece.exists())
        self.assertEqual(piece.datas, b"Qm9uam91cg==", "la pièce a été vidée sans évaluation")
        self.assertEqual(piece.name, "piece-loi25d.txt")
        self.assertFalse(demande.certificate_content)
        self.assertFalse(self.Register.search([("destruction_request_id", "=", demande.id)]),
                         "une anonymisation refusée est inscrite au registre")

    def test_une_evaluation_complete_et_approuvee_permet_l_anonymisation(self):
        evaluation_valide(self.env, "ir.attachment", self.responsable)
        piece, demande = self._demande_anonymisante()
        demande.with_user(self.responsable).action_execute()
        self.assertFalse(piece.datas)
        self.assertEqual(demande.destroyed_count, 1)
        entree = self.Register.search([("destruction_request_id", "=", demande.id)])
        self.assertEqual(entree.destruction_method, "anonymize")

    def test_une_evaluation_d_un_autre_modele_ou_d_une_autre_societe_ne_vaut_pas(self):
        evaluation_valide(self.env, "res.partner", self.responsable)
        autre_societe = self.env["res.company"].create({"name": "Autre société loi25d"})
        self.responsable.sudo().write({"company_ids": [(4, autre_societe.id)]})
        evaluation_valide(self.env, "ir.attachment", self.responsable, societe=autre_societe)
        self.assertFalse(self.Assessment._privacy_valid_for("ir.attachment", self.env.company))
        self.assertTrue(self.Assessment._privacy_valid_for("ir.attachment", autre_societe))
        piece, demande = self._demande_anonymisante()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            demande.with_user(self.responsable).action_execute()
        self.assertEqual(piece.datas, b"Qm9uam91cg==")

    def test_chaque_manque_retire_le_droit_d_anonymiser(self):
        manques = {
            "intended_purposes": ("", "purposes"),
            "supervisor_partner_id": (False, "supervises"),
            "direct_identifiers_removed": (False, "direct identifiers"),
            "other_information_analysis": ("  ", "other reasonably available"),
            "techniques_used": ("", "techniques"),
            "protection_measures": ("", "protection and security"),
            "reidentification_means": ("", "means needed"),
            # « Faible » ne suffit plus, l'article 7 demande « très faibles ».
            "inference_risk": ("low", "very low risk"),
            "individualization_risk": ("low", "very low risk"),
            "correlation_risk": ("medium", "very low risk"),
            "applies_to_model": ("", "model covered"),
        }
        for champ, (valeur, mot) in manques.items():
            with self.subTest(champ=champ):
                liberer_les_modeles(self.env)
                complete = evaluation_valide(self.env, M_A, self.responsable)
                self.assertEqual(self.Assessment._privacy_valid_for(M_A), complete)
                self.assertTrue(complete.anonymization_ready)
                amputee = evaluation_valide(
                    self.env, M_B, self.responsable, **{champ: valeur})
                cible = M_B if champ != "applies_to_model" else ""
                self.assertFalse(self.Assessment._privacy_valid_for(cible))
                self.assertTrue(any(mot in manque for manque in
                                    amputee._privacy_anonymization_gaps()),
                                amputee._privacy_anonymization_gaps())
                self.assertFalse(amputee.anonymization_ready)

    def test_non_completee_non_approuvee_ou_echue_elle_ne_vaut_pas(self):
        brouillon = self.Assessment.create({
            "name": "Brouillon loi25d", "dataset_description": "Essai",
            "applies_to_model": M_A})
        self.assertFalse(self.Assessment._privacy_valid_for(M_A))
        self.assertIn("not completed", " ".join(brouillon._privacy_anonymization_gaps()))

        non_approuvee = evaluation_valide(self.env, M_B, self.responsable)
        non_approuvee.sudo().write({"approved_by_id": False, "approval_date": False})
        self.assertFalse(self.Assessment._privacy_valid_for(M_B))
        self.assertIn("has not approved", " ".join(non_approuvee._privacy_anonymization_gaps()))

        a_jour = evaluation_valide(self.env, M_C, self.responsable)
        self.assertTrue(self.Assessment._privacy_valid_for(M_C))
        with freeze_time(fields.Datetime.now() + timedelta(days=366)):
            # Même sans le travail qui la signale : la date se lit elle-même.
            self.assertEqual(a_jour.state, "completed")
            self.assertFalse(self.Assessment._privacy_valid_for(M_C))
            self.assertIn("reassessment is due", " ".join(a_jour._privacy_anonymization_gaps()))

    def test_sans_date_d_analyse_elle_ne_vaut_pas(self):
        evaluation = evaluation_valide(self.env, M_A, self.responsable)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE privacy_anonymization_assessment SET assessment_date = NULL WHERE id = %s",
            (evaluation.id,))
        evaluation.invalidate_recordset()
        self.assertIn("date the analysis was completed",
                      " ".join(evaluation._privacy_anonymization_gaps()))
        self.assertFalse(self.Assessment._privacy_valid_for(M_A))

    def test_la_copie_d_une_evaluation_approuvee_n_est_pas_approuvee(self):
        evaluation = evaluation_valide(self.env, M_A, self.responsable)
        try:
            copie = evaluation.with_user(self.gestionnaire).copy()
        except UserError as refus:
            self.fail("une évaluation approuvée ne se duplique plus : %s" % refus)
        self.assertFalse(copie.approved_by_id)
        self.assertFalse(copie.approval_date)
        self.assertFalse(copie.job_request_date)
        self.assertEqual(self.Assessment._privacy_valid_for(M_A), evaluation)

    def test_l_approbation_ne_s_ecrit_pas_a_la_main(self):
        evaluation = evaluation_valide(self.env, M_A, self.responsable)
        evaluation.sudo().write({"approved_by_id": False, "approval_date": False})
        with self.assertRaises(UserError):
            evaluation.with_user(self.gestionnaire).write(
                {"approved_by_id": self.gestionnaire.id})
        with self.assertRaises(UserError):
            evaluation.with_user(self.gestionnaire).with_context(
                privacy_assessment_approving=True).write(
                    {"approved_by_id": self.gestionnaire.id,
                     "approval_date": fields.Date.today()})
        with self.assertRaises(UserError):
            self.Assessment.with_user(self.gestionnaire).create({
                "name": "Née approuvée loi25d", "dataset_description": "Essai",
                "approved_by_id": self.gestionnaire.id})
        self.assertFalse(evaluation.approved_by_id)
        self.assertFalse(self.Assessment._privacy_valid_for(M_A))
        evaluation.with_user(self.responsable).action_approve()
        self.assertEqual(evaluation.approved_by_id, self.responsable)

    def test_modifier_une_evaluation_approuvee_retire_son_approbation(self):
        evaluation = evaluation_valide(self.env, M_A, self.responsable)
        evaluation.with_user(self.gestionnaire).write({"job_request_date": False})
        self.assertTrue(evaluation.approved_by_id,
                        "un champ que l'approbation ne couvre pas la retire")
        evaluation.with_user(self.gestionnaire).write({"intended_purposes": "Statistiques d'essai"})
        self.assertTrue(evaluation.approved_by_id, "réécrire la même valeur ne change rien")
        evaluation.with_user(self.gestionnaire).write({"applies_to_model": "res.partner"})
        self.assertFalse(evaluation.approved_by_id,
                         "l'approbation couvre maintenant un autre modèle")
        self.assertFalse(evaluation.approval_date)
        self.assertFalse(self.Assessment._privacy_valid_for("res.partner"))
        self.assertEqual(len(self._messages(evaluation, "Approval withdrawn")), 1)

    def test_reanalyser_une_evaluation_due_retire_son_approbation(self):
        evaluation = evaluation_valide(self.env, M_A, self.responsable)
        evaluation.write({"state": "reassessment_due"})
        self.assertTrue(evaluation.approved_by_id)
        evaluation.action_complete()
        self.assertEqual(evaluation.state, "completed")
        self.assertFalse(evaluation.approved_by_id,
                         "une ancienne approbation couvre une nouvelle analyse")
        self.assertFalse(self.Assessment._privacy_valid_for(M_A))

    def test_une_ligne_de_campagne_est_refusee_sans_evaluation(self):
        contact = self.env["res.partner"].create({
            "name": "Cible de campagne loi25d", "email": "cible-loi25d@example.invalid"})
        self._classer(contact, self.calendrier, sujet=contact)
        campagne = self.env["privacy.destruction.campaign"].create({
            "name": "Campagne loi25d", "retention_calendar_id": self.calendrier.id,
            "cutoff_date": fields.Date.today() + timedelta(days=1)})
        campagne.action_scan()
        campagne.with_user(self.responsable).action_approve()
        campagne.with_user(self.responsable).action_execute()
        ligne = campagne.line_ids.filtered(lambda l: l.res_id == contact.id)
        self.assertEqual(len(ligne), 1)
        self.assertEqual(ligne.state, "failed")
        self.assertIn("anonymization assessment", ligne.error_message)
        self.assertEqual(contact.name, "Cible de campagne loi25d")
        self.assertFalse(ligne.register_entry_id)

    def test_le_consentement_garde_son_propre_refus(self):
        """Son anonymiseur refuse toujours : lui réclamer une évaluation enverrait la
        personne l'écrire pour rien."""
        self.politique.destruction_method = "anonymize"
        consentement = self._consentement()
        calendrier = self._calendrier("Tloi25DCST", "delete")
        piece = self._piece("piece-consentement-loi25d.txt")
        # L'évaluation existe AVANT l'approbation. Sans elle, une demande
        # d'effacement supprime, et la méthode est figée à l'approbation.
        evaluation_valide(self.env, "ir.attachment", self.responsable)
        demande = self._demande_documentaire(
            self._classer(piece, calendrier), calendrier, type_demande="erasure_right",
            partner_id=self.personne.id, consent_id=consentement.id,
            policy_id=self.politique.id)
        self.assertEqual(demande.approved_method, "anonymize")
        demande.with_user(self.responsable).action_execute()
        self.assertTrue(consentement.exists())
        self.assertIn("cannot be anonymized", demande.consent_refused_reason)
        self.assertNotIn("anonymization assessment", demande.consent_refused_reason)

    def test_un_travail_planifie_reclame_l_evaluation_puis_la_relance_apres_30_jours(self):
        modele = M_A
        self.assertFalse(self.Assessment.search([("applies_to_model", "=", modele)]))
        premiere = self.Assessment._privacy_ask_for(modele, company=self.env.company)
        self.assertEqual(len(premiere), 1)
        self.assertEqual(premiere.state, "draft")
        self.assertEqual(premiere.applies_to_model, modele)
        self.assertEqual(premiere.company_id, self.env.company)
        self.assertTrue(premiere.job_request_date)
        tache = self._taches(premiere)
        self.assertEqual(len(tache), 1)
        self.assertEqual(tache.user_id, self.responsable)
        # Le lendemain, puis une fois la tâche marquée faite sans que l'évaluation soit écrite.
        self.assertEqual(self.Assessment._privacy_ask_for(modele, company=self.env.company),
                         premiere)
        tache.action_done()
        self.assertEqual(self.Assessment._privacy_ask_for(modele, company=self.env.company),
                         premiere)
        self.assertEqual(self.Assessment.search_count([("applies_to_model", "=", modele)]), 1)
        self.assertFalse(self._taches(premiere), "la tâche revient dès le lendemain")
        # Elle ne revenait JAMAIS. Trente jours plus tard, l'évaluation manque
        # toujours et aucune tâche n'est ouverte : la demande se relance.
        delai = self.Assessment.JOB_REQUEST_REPEAT_DAYS
        self.assertEqual(delai, 30)
        with freeze_time(fields.Datetime.now() + timedelta(days=delai - 1)):
            self.Assessment._privacy_ask_for(modele, company=self.env.company)
            self.assertFalse(self._taches(premiere), "relancée avant les 30 jours")
        with freeze_time(fields.Datetime.now() + timedelta(days=delai + 1)):
            self.assertEqual(
                self.Assessment._privacy_ask_for(modele, company=self.env.company), premiere)
            relance = self._taches(premiere)
            self.assertEqual(len(relance), 1, "la demande ne se relance pas après 30 jours")
            self.assertEqual(relance.user_id, self.responsable)
            self.assertIn("every 30 days", relance.note)
            self.assertEqual(self.Assessment.search_count([("applies_to_model", "=", modele)]), 1)
        # Tant que cette tâche reste ouverte, rien de plus, même 30 jours après.
        with freeze_time(fields.Datetime.now() + timedelta(days=2 * delai + 5)):
            self.Assessment._privacy_ask_for(modele, company=self.env.company)
            self.assertEqual(self._taches(premiere), relance,
                             "une seconde tâche s'ajoute à celle qui est ouverte")

    def test_sans_personne_a_qui_la_reclamer_rien_n_est_cree(self):
        self.responsable.active = False
        self.gestionnaire.active = False
        with self.assertLogs(JOURNAL_EVALUATION, level="WARNING"):
            rien = self.Assessment._privacy_ask_for(M_A, company=self.env.company)
        self.assertFalse(rien)
        self.assertFalse(self.Assessment.search([("applies_to_model", "=", M_A)]))
        self.responsable.active = True
        self.assertEqual(len(self.Assessment._privacy_ask_for(
            M_A, company=self.env.company)), 1)

    def test_une_evaluation_existante_et_incomplete_porte_la_demande(self):
        brouillon = self.Assessment.create({
            "name": "Déjà commencée loi25d", "dataset_description": "Essai",
            "applies_to_model": M_A})
        porte = self.Assessment._privacy_ask_for(M_A, company=self.env.company)
        self.assertEqual(porte, brouillon)
        self.assertEqual(self.Assessment.search_count(
            [("applies_to_model", "=", M_A)]), 1)
        self.assertEqual(len(self._taches(brouillon)), 1)


@tagged("post_install", "-at_install", "privacy_consent", "loi25_destruction")
class TestFrancaisDuTrain(TransactionCase):
    """Le français du train se CHARGE, par les quatre chemins d'Odoo.

    🔴 Mesuré le 2026-12-25 : Odoo fusionne chaque catalogue avec le gabarit
    `i18n/privacy_consent.pot` et tient pour obsolète, sans rien dire, toute entrée que le
    gabarit ne porte pas. Le bloc ajouté à `fr_CA.po` seul ne chargeait RIEN : les libellés
    restaient anglais après la montée, et aucun essai ne le voyait.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # ⚠ Jamais de `lang` posé sur `cls.env` : chaque essai lit avec `with_context`.
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env["ir.module.module"]._load_module_terms(
            ["privacy_consent"], ["fr_CA"], overwrite=True)

    def _champ(self, modele, nom):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", modele), ("name", "=", nom)], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        return champ

    def test_un_libelle_de_champ_neuf_se_lit_en_francais(self):
        champ = self._champ("privacy.destruction.request", "justification_hold")
        self.assertEqual(champ.with_context(lang="en_US").field_description,
                         "Consent still needed for")
        self.assertEqual(champ.with_context(lang="fr_CA").field_description,
                         "Consentement encore requis pour")

    def test_un_libelle_deja_au_catalogue_reprend_sa_traduction(self):
        # « Approved by », « Retention rule » : ces termes étaient déjà au catalogue. Un
        # terme n'a qu'une traduction par module : le champ neuf reprend celle qui existe,
        # par un emplacement ajouté EN PLACE à l'entrée existante.
        champ = self._champ("privacy.destruction.request", "approved_by_id")
        self.assertEqual(champ.with_context(lang="en_US").field_description, "Approved by")
        self.assertEqual(champ.with_context(lang="fr_CA").field_description, "Approuvé par")
        regle = self._champ("privacy.anonymization.assessment", "retention_calendar_id")
        self.assertEqual(regle.with_context(lang="fr_CA").field_description,
                         "Règle de conservation")
        quand = self._champ("privacy.destruction.request", "approved_at")
        self.assertEqual(quand.with_context(lang="fr_CA").field_description, "Approuvé le")

    def test_l_aide_d_un_champ_neuf_ne_reste_pas_anglaise(self):
        champ = self._champ("privacy.anonymization.assessment", "intended_purposes")
        aide = champ.with_context(lang="fr_CA").help or ""
        self.assertIn("Article 3 du Règlement", aide)
        self.assertNotIn("Section 3 of the Regulation", aide)

    def test_un_refus_ecrit_dans_le_code_se_lit_en_francais(self):
        Assessment = self.env["privacy.anonymization.assessment"]
        Assessment.sudo().search([("applies_to_model", "=", "res.partner.title")]).write(
            {"applies_to_model": "x.neutralise.loi25d"})
        refus = Assessment.with_context(lang="fr_CA")._privacy_refusal_for("res.partner.title")
        self.assertIn("est refusée : aucune évaluation d'anonymisation ne couvre ce modèle", refus)
        self.assertIn("Rien n'a été anonymisé.", refus)
        self.assertNotIn("is refused", refus)
        anglais = Assessment.with_context(lang="en_US")._privacy_refusal_for("res.partner.title")
        self.assertIn("is refused: no anonymization assessment covers this model", anglais)

    def test_les_textes_neufs_des_vues_se_lisent_en_francais(self):
        # Vue : (ce que lit un anglophone, ce que lit un francophone). Chaque terme neuf
        # d'une vue y passe : un msgid qui ne colle plus au texte du nœud laisse l'anglais.
        temoins = {
            "privacy_consent.privacy_destruction_request_view_form": [
                ("Consent kept.", "Consentement conservé."),
                ("The consent this request targets is not destroyed",
                 "Le consentement que vise cette demande n'est pas détruit"),
            ],
            "privacy_consent.privacy_consent_form_view_justification": [
                ("Proof kept.", "Preuve conservée."),
                ("This consent is not proposed for destruction",
                 "Ce consentement n'est pas proposé à la destruction"),
            ],
            "privacy_consent.privacy_anonymization_assessment_view_form": [
                ("This assessment allows the anonymization of the model covered",
                 "Cette évaluation permet l'anonymisation du modèle couvert"),
                ("No anonymization may rely on this assessment yet. Missing:",
                 "Aucune anonymisation ne peut encore s'appuyer sur cette évaluation. Il manque :"),
                ("Sections 3 and 4 of Regulation A-2.1, r. 0.1.",
                 "Articles 3 et 4 du Règlement A-2.1, r. 0.1."),
                ("Before the process starts, establish the purposes",
                 "Avant de débuter le processus, établir les fins"),
                ("Sections 5 and 7 of Regulation A-2.1, r. 0.1.",
                 "Articles 5 et 7 du Règlement A-2.1, r. 0.1."),
                ("Purposes and supervision", "Fins et supervision"),
                ("Residual risk", "Risque résiduel"),
                ("What the anonymized information will be used for...",
                 "À quoi serviront les renseignements anonymisés..."),
            ],
        }
        for xmlid, paires in temoins.items():
            vue = self.env.ref(xmlid)
            anglais = vue.with_context(lang="en_US").arch_db
            francais = vue.with_context(lang="fr_CA").arch_db
            for source, traduction in paires:
                with self.subTest(vue=xmlid, terme=source):
                    self.assertIn(source, anglais, "le témoin a disparu : l'essai ne mesure rien")
                    self.assertIn(traduction, francais)
                    self.assertNotIn(source, francais)
