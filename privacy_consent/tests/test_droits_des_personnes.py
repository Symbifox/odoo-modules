"""Les demandes des personnes concernées (manque B1 de l'audit).

Avant ce lot, le module ne suivait aucune demande d'accès, de rectification, de portabilité,
de retrait, de cessation de diffusion, de suppression ni de plainte : pas d'échéance de 30
jours, pas de réponse écrite, pas de refus motivé, pas d'export. Ce fichier éprouve le modèle
`privacy.rights.request` : l'échéance, la personne avertie, le parcours, les gardes, l'export
de la SEULE personne visée, le document de réponse en deux langues, la route d'entrée
éteinte par défaut, et le fait que rien ne part vers la personne.

Les essais créent tout ce qu'ils lisent (comptes, contacts, consentements) et maîtrisent qui
est responsable : la base du banc a ses propres membres du groupe, ils en sont retirés le temps
de l'essai. Les comptes d'essai sont au fuseau UTC, et la société aussi le temps de l'essai :
les essais de fuseau posent le leur, à heure figée, et comparent à une DATE écrite en dur. Les
gardes s'éprouvent sous un compte réel (`with_user`) : l'environnement d'un essai est celui
du superutilisateur. Les documents se rendent sous l'agente ou sous la personne responsable.

Chaque défaut corrigé a ici l'essai qui rougit sans la correction.
"""
import csv
import hashlib
import io
import json
from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import SUPERUSER_ID, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import mute_logger

from ..controllers.rights_intake import TOKEN_HEADER
from ..models.privacy_rights_request import PrivacyRightsRequest as Modele

JOURNAL = "odoo.addons.privacy_consent.models.privacy_rights_request"
COURRIEL_PERSONNE = "personne-loi25@example.invalid"


class DroitsFixture:
    """Comptes, contact et aides partagés par toutes les classes de ce fichier."""

    @classmethod
    def _fixture(cls):
        env = cls.env
        env["res.lang"]._activate_lang("fr_CA")
        env["res.lang"]._activate_lang("en_US")
        cls.Request = env["privacy.rights.request"]
        cls.company = env.company
        cls.g_user = env.ref("privacy_consent.group_privacy_user")
        cls.g_officer = env.ref("privacy_consent.group_privacy_officer")
        cls.type_activite = env.ref("privacy_consent.mail_activity_type_rights_request")
        interne = env.ref("base.group_user")
        cls.officer = cls._compte("Responsable loi25", "rprp", interne | cls.g_officer)
        cls.agent = cls._compte("Agente loi25", "agente", interne | cls.g_user)
        cls.designe = cls._compte("Désignée loi25", "designee", interne | cls.g_user)
        cls.sans_role = cls._compte("Sans rôle loi25", "sans-role", interne)
        cls.portail = cls._compte("Portail loi25", "portail", env.ref("base.group_portal"))
        # Qui est responsable se décide ici, pas dans la base du banc.
        cls.g_officer.sudo().write({"users": [(6, 0, cls.officer.ids)]})
        # Le jour de la société est celui des comptes d'essai : les essais de fuseau posent le leur.
        # Sa langue est celle du journal et des activités : en anglais, pour les lire ici.
        cls.company.partner_id.write(
            {"privacy_officer_partner_id": False, "tz": "UTC", "lang": "en_US"})
        cls.societe_b = env["res.company"].create({"name": "Société B Essai loi25"})
        cls.personne = env["res.partner"].create({
            "name": "Personne Essai loi25", "email": COURRIEL_PERSONNE, "lang": "fr_CA"})
        cls.autre = env["res.partner"].create({
            "name": "Autre Personne loi25", "email": "autre-loi25@example.invalid"})
        cls.jour = fields.Date.today()

    @classmethod
    def _fiche_illisible(cls):
        """Une fiche de la société B, et la règle de société qui la ferme à qui n'en est pas.

        La règle est créée ici : l'essai ne suppose pas celle de la base. La fiche vient
        d'être créée, ses valeurs sont donc au cache de la transaction, comme après une
        lecture en superutilisateur : seul un contrôle d'accès explicite la refuse.
        """
        cls.env["ir.rule"].create({
            "name": "Essai loi25 : les fiches de la société de l'usager",
            "model_id": cls.env.ref("base.model_res_partner").id,
            "domain_force": "['|', ('company_id', '=', False), ('company_id', 'in', company_ids)]"})
        return cls.env["res.partner"].create({
            "name": "Fiche Société B loi25", "email": "fiche-b-loi25@example.invalid",
            "street": "1 rue de la Société B loi25", "company_id": cls.societe_b.id})

    def _consentement(self, sujet, **plus):
        """Un consentement de `sujet`, avec sa finalité et son avis : créés ici, dans l'essai."""
        finalite = self.env["privacy.purpose"].search([("code", "=", "GARDES_loi25")])
        if not finalite:
            finalite = self.env["privacy.purpose"].create({
                "code": "GARDES_loi25", "name": "Finalité des gardes loi25",
                "default_validity_days": 180, "plain_language_summary": "Résumé d'essai."})
            self.env["privacy.notice"].create({
                "name": "Avis des gardes loi25", "purpose_id": finalite.id,
                "body_fr": "<p>Avis</p>"})
        avis = self.env["privacy.notice"].search([("purpose_id", "=", finalite.id)], limit=1)
        valeurs = {"subject_partner_id": sujet.id, "purpose_id": finalite.id,
                   "notice_id": avis.id, "status": "granted",
                   "granted_at": fields.Datetime.now() - timedelta(days=10)}
        valeurs.update(plus)
        return self.env["privacy.consent"].create(valeurs)

    @classmethod
    def _compte(cls, nom, radical, groupes, societes=None):
        login = "%s-loi25@example.invalid" % radical
        valeurs = {"name": nom, "login": login, "email": login, "tz": "UTC",
                   "notification_type": "email", "groups_id": [(6, 0, groupes.ids)]}
        if societes:
            valeurs.update(company_id=societes[0].id, company_ids=[(6, 0, societes.ids)])
        return cls.env["res.users"].with_context(no_reset_password=True).create(valeurs)

    def _ouvre(self, compte=None, **vals):
        valeurs = {"request_type": "access", "requester_name": "Personne Essai loi25",
                   "requester_email": COURRIEL_PERSONNE}
        valeurs.update(vals)
        return self.Request.with_user(compte or self.agent).create(valeurs)

    def _identifie(self, demande):
        demande.write({"identity_method": "callback"})
        demande.action_verify_identity()
        return demande

    def _ferme(self, demande=None):
        demande = demande or self._ouvre()
        demande.write({"cancel_reason": "Doublon d'essai", "state": "cancelled"})
        return demande

    def _activites(self, demande, genre=None):
        """Les activités ouvertes du train sur la demande : toutes, ou celles d'un genre."""
        genres = {"answer": "mail_activity_type_rights_request",
                  "reminder": "mail_activity_type_rights_reminder",
                  "overdue": "mail_activity_type_rights_overdue"}
        types = [self.env.ref("privacy_consent." + nom).id
                 for cle, nom in genres.items() if genre in (None, cle)]
        return self.env["mail.activity"].search([
            ("res_model", "=", "privacy.rights.request"), ("res_id", "=", demande.id),
            ("activity_type_id", "in", types)])

    def _fil(self, demande):
        """Tout ce que la discussion de la demande porte, en un seul texte."""
        self.env.flush_all()
        return " ".join(m.body or "" for m in demande.sudo().message_ids)

    def _suivis(self, demande):
        """Les champs dont un changement est consigné au fil de la demande."""
        self.env.flush_all()
        self.cr.precommit.run()
        return set(self.env["mail.tracking.value"].sudo().search([
            ("mail_message_id.model", "=", "privacy.rights.request"),
            ("mail_message_id.res_id", "=", demande.id)]).mapped("field_id.name"))

    def _passe(self):
        self.Request.cron_rights_deadlines()
        self.env.flush_all()

    def _param(self, cle, valeur):
        self.env["ir.config_parameter"].sudo().set_param(cle, valeur)


@tagged("post_install", "-at_install", "privacy_consent")
class TestDroitsEcheance(TransactionCase, DroitsFixture):
    """L'échéance se calcule selon le texte, et quelqu'un en est averti."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._fixture()

    # --- Le délai ----------------------------------------------------------------------

    def test_delai_legal_de_trente_jours(self):
        recu = self.jour - timedelta(days=3)
        for genre in ("access", "rectification", "portability", "dissemination", "erasure"):
            with self.subTest(genre=genre):
                demande = self._ouvre(request_type=genre, received_date=recu)
                self.assertEqual(demande.response_deadline, recu + timedelta(days=30))
                self.assertEqual(demande.deadline_basis, "statutory")

    def test_retrait_et_plainte_suivent_la_cible_interne(self):
        """L'extrait de la loi ne leur donne aucun délai : la cible est un réglage, dit tel."""
        self._param("privacy_consent.rights_internal_target_days", "10")
        recu = self.jour - timedelta(days=3)
        for genre in ("withdrawal", "complaint"):
            with self.subTest(genre=genre):
                demande = self._ouvre(request_type=genre, received_date=recu)
                self.assertEqual(demande.response_deadline, recu + timedelta(days=10))
                self.assertEqual(demande.deadline_basis, "internal")
        acces = self._ouvre(received_date=recu)
        self.assertEqual(acces.response_deadline, recu + timedelta(days=30),
                         "le réglage interne a déplacé le délai de la loi")

    def test_l_echeance_ne_s_ecrit_pas_a_la_main(self):
        demande = self._ouvre()
        with self.assertRaises(UserError):
            demande.write({"response_deadline": self.jour + timedelta(days=90)})
        forgee = self._ouvre(response_deadline=self.jour + timedelta(days=300),
                             deadline_basis="internal")
        self.assertEqual(forgee.response_deadline, self.jour + timedelta(days=30))
        self.assertEqual(forgee.deadline_basis, "statutory")

    def test_corriger_la_date_de_reception_recalcule(self):
        demande = self._ouvre()
        demande.write({"received_date": self.jour - timedelta(days=10)})
        self.assertEqual(demande.response_deadline, self.jour + timedelta(days=20))

    def test_une_reception_future_est_refusee(self):
        with self.assertRaises(ValidationError):
            self._ouvre(received_date=self.jour + timedelta(days=5))

    # --- Qui est averti ----------------------------------------------------------------

    def test_une_activite_au_responsable_des_la_creation(self):
        demande = self._ouvre(received_date=self.jour - timedelta(days=2))
        self.assertEqual(demande.user_id, self.officer)
        activites = self._activites(demande)
        self.assertEqual(len(activites), 1)
        self.assertEqual(activites.user_id, self.officer)
        self.assertEqual(activites.date_deadline, demande.response_deadline)
        self.assertIn(demande.name, activites.summary)

    def test_l_activite_ne_nait_pas_en_retard(self):
        demande = self._ouvre(received_date=self.jour - timedelta(days=45))
        self.assertEqual(self._activites(demande).date_deadline, self.jour)

    def test_le_responsable_designe_passe_avant_le_groupe(self):
        self.company.partner_id.privacy_officer_partner_id = self.designe.partner_id
        self.assertEqual(self._ouvre().user_id, self.designe)

    def test_jamais_odoobot_ni_un_compte_inactif_ni_un_compte_portail(self):
        robot = self.env.ref("base.user_root")
        # Rallumé exprès, et en SQL (Odoo refuse d'activer le superutilisateur) : éteint,
        # c'est le filtre des inactifs qui l'écarterait, et l'essai ne dirait rien de la
        # règle « jamais OdooBot ».
        self.env.cr.execute("UPDATE res_users SET active = TRUE WHERE id = %s", [robot.id])
        robot.invalidate_recordset(["active"])
        self.assertTrue(robot.active and not robot.share, "le témoin n'est pas en place")
        inactif = self._compte("Partie loi25", "partie", self.env.ref("base.group_user") | self.g_officer)
        inactif.active = False
        self.g_officer.sudo().write({"users": [(6, 0, [robot.id, inactif.id, self.officer.id])]})
        self.company.partner_id.privacy_officer_partner_id = self.portail.partner_id
        self.assertEqual(self._ouvre().user_id, self.officer)
        # Sans le compte valable : personne, plutôt que le robot.
        self.g_officer.sudo().write({"users": [(6, 0, [robot.id, inactif.id])]})
        with mute_logger(JOURNAL):
            orpheline = self._ouvre()
        self.assertFalse(orpheline.user_id)
        self.assertFalse(self._activites(orpheline))

    def test_le_compte_admin_ne_passe_qu_en_dernier(self):
        """A18 : la mise à jour réinscrit le compte admin au groupe ; il ne prime personne."""
        admin = self.env.ref("base.user_admin")
        self.assertTrue(admin.active and not admin.share and self.company in admin.company_ids,
                        "le compte témoin n'est pas utilisable : l'essai ne mesure rien")
        self.assertLess(admin.id, self.officer.id, "le témoin doit précéder par l'identifiant")
        self.g_officer.sudo().write({"users": [(6, 0, [admin.id, self.officer.id])]})
        self.assertEqual(self._ouvre().user_id, self.officer)
        self.g_officer.sudo().write({"users": [(6, 0, [admin.id])]})
        self.assertEqual(self._ouvre().user_id, admin, "faute de mieux, quelqu'un plutôt que personne")

    def test_sans_personne_a_avertir_la_demande_nait_quand_meme(self):
        self.g_officer.sudo().write({"users": [(5,)]})
        with self.assertLogs(JOURNAL, level="WARNING"):
            demande = self._ouvre()
        self.assertTrue(demande.exists())
        self.assertFalse(demande.user_id)
        self.assertFalse(self._activites(demande), "une activité est allée à quelqu'un d'autre")
        # Quelqu'un est nommé : le passage quotidien rattrape.
        self.g_officer.sudo().write({"users": [(4, self.officer.id)]})
        self._passe()
        self.assertEqual(demande.user_id, self.officer)
        self.assertEqual(self._activites(demande).user_id, self.officer)

    def test_le_responsable_doit_pouvoir_ouvrir_la_demande(self):
        demande = self._ouvre()
        for compte in (self.sans_role, self.portail):
            with self.subTest(compte=compte.login), self.assertRaises(ValidationError):
                demande.sudo().write({"user_id": compte.id})

    def test_reaffecter_deplace_l_activite(self):
        demande = self._ouvre()
        demande.write({"user_id": self.designe.id})
        self.assertEqual(self._activites(demande).user_id, self.designe)

    # --- Le passage quotidien ----------------------------------------------------------

    def test_le_rappel_se_donne_une_fois_par_echeance(self):
        demande = self._ouvre(received_date=self.jour - timedelta(days=25))
        self._passe()
        self.assertEqual(len(self._activites(demande)), 2, "le passage n'a pas rappelé")
        self.assertEqual(demande.reminder_for, demande.response_deadline)
        self._passe()
        self.assertEqual(len(self._activites(demande)), 2, "le rappel est doublé")
        self._activites(demande).action_feedback(feedback="vu")
        self._passe()
        self.assertFalse(self._activites(demande), "le rappel fait est revenu")

    def test_pas_de_rappel_avant_la_fenetre(self):
        demande = self._ouvre(received_date=self.jour - timedelta(days=2))
        self._passe()
        self.assertEqual(len(self._activites(demande)), 1)
        self.assertFalse(demande.reminder_for)
        self._param("privacy_consent.rights_reminder_days", "30")
        self._passe()
        self.assertEqual(len(self._activites(demande)), 2, "le réglage de la fenêtre est ignoré")

    def test_une_echeance_corrigee_deplace_les_activites_sans_en_ajouter(self):
        """Création, rappel, correction, retard donnaient 1, 2, 3 puis 4 activités."""
        demande = self._ouvre(received_date=self.jour - timedelta(days=25))
        compte = [len(self._activites(demande))]
        self._passe()
        compte.append(len(self._activites(demande)))
        # Avancer la réception raccourcit le délai : l'agente le peut.
        demande.write({"received_date": self.jour - timedelta(days=27)})
        echeance = demande.response_deadline
        self.assertEqual(echeance, self.jour + timedelta(days=3))
        activites = self._activites(demande)
        compte.append(len(activites))
        self.assertEqual(set(activites.mapped("date_deadline")), {echeance},
                         "une activité garde l'ancienne échéance")
        for activite in activites:
            self.assertIn(str(echeance), activite.summary, "un titre garde l'ancienne échéance")
        self.assertEqual(demande.reminder_for, echeance)
        self._passe()
        compte.append(len(self._activites(demande)))
        # L'échéance passe derrière aujourd'hui : le rappel n'est plus vrai, il est retiré.
        demande.write({"received_date": self.jour - timedelta(days=45)})
        compte.append(len(self._activites(demande)))
        self.assertFalse(demande.reminder_for)
        self.assertFalse(self._activites(demande, "reminder"))
        self.assertIn(str(demande.response_deadline), self._activites(demande, "answer").summary)
        self._passe()
        compte.append(len(self._activites(demande)))
        self.assertEqual(len(self._activites(demande, "overdue")), 1)
        self.assertEqual(compte, [1, 2, 2, 2, 1, 2])

    def test_le_retard_se_signale_une_fois_et_se_voit(self):
        demande = self._ouvre(received_date=self.jour - timedelta(days=40))
        self.assertTrue(demande.is_overdue)
        self.assertTrue(demande.deemed_refused, "le délai de la loi est passé (art. 32)")
        self._passe()
        self.assertEqual(len(self._activites(demande)), 2, "le retard n'est pas signalé")
        self.assertEqual(demande.overdue_notified_for, demande.response_deadline)
        self.assertFalse(demande.reminder_for, "un rappel « avant l'échéance » est parti après")
        self._passe()
        self.assertEqual(len(self._activites(demande)), 2, "le retard est signalé deux fois")
        self.assertTrue(all(a.date_deadline >= self.jour for a in self._activites(demande)))
        plainte = self._ouvre(request_type="complaint", received_date=self.jour - timedelta(days=40))
        self.assertTrue(plainte.is_overdue)
        self.assertFalse(plainte.deemed_refused,
                         "une cible interne dépassée n'est pas un refus réputé par la loi")

    def test_le_filtre_en_retard(self):
        retard = self._ouvre(received_date=self.jour - timedelta(days=40))
        a_temps = self._ouvre(received_date=self.jour - timedelta(days=2))
        fermee = self._ferme(self._ouvre(received_date=self.jour - timedelta(days=40)))
        toutes = (retard | a_temps | fermee).ids
        oui = self.Request.search([("is_overdue", "=", True), ("id", "in", toutes)])
        non = self.Request.search([("is_overdue", "=", False), ("id", "in", toutes)])
        self.assertEqual(oui.ids, retard.ids)
        self.assertEqual(sorted(non.ids), sorted((a_temps | fermee).ids))
        self.assertFalse(fermee.is_overdue)

    def test_fermer_retire_les_activites(self):
        demande = self._ouvre(received_date=self.jour - timedelta(days=25))
        self._passe()
        self.assertEqual(len(self._activites(demande)), 2)
        self._ferme(demande)
        self.assertFalse(self._activites(demande))
        self._passe()
        self.assertFalse(self._activites(demande), "une demande fermée est encore relancée")
        # Fermée AVANT tout rappel : le passage ne doit pas lui en donner un.
        jamais_rappelee = self._ferme(self._ouvre(received_date=self.jour - timedelta(days=25)))
        self._passe()
        self.assertFalse(self._activites(jamais_rappelee), "le passage relance une demande fermée")
        self.assertFalse(jamais_rappelee.reminder_for)

    def test_un_rappel_que_personne_ne_recoit_n_est_pas_note_comme_donne(self):
        demande = self._ouvre(received_date=self.jour - timedelta(days=25))
        self.officer.active = False
        with mute_logger(JOURNAL):
            self._passe()
        self.assertFalse(demande.reminder_for)
        self.officer.active = True
        self._passe()
        self.assertEqual(demande.reminder_for, demande.response_deadline)


    # --- Cas 4 : le jour de la réception ---------------------------------------------

    def _systeme(self):
        """Le compte du système, sans fuseau : celui de la route, d'un pont, d'un cron."""
        return self.env(user=SUPERUSER_ID, context={})["privacy.rights.request"]

    def test_le_compte_du_systeme_date_la_reception_au_jour_de_la_societe(self):
        """À 22 h 30 à Montréal le 25, le serveur (UTC) est au 26 : l'échéance sortait le 25
        janvier au lieu du 24."""
        self.company.partner_id.tz = "America/Toronto"
        # Le fuseau du robot ne compte pas : il n'est celui de personne.
        robot = self.env.ref("base.user_root")
        for fuseau in (False, "Pacific/Auckland"):
            robot.tz = fuseau
            with self.subTest(fuseau_du_robot=fuseau), freeze_time("2026-12-26 03:30:00"):
                demande = self._systeme().register_request(
                    {"request_type": "access", "requester_name": "Personne Essai loi25"},
                    origin="intake")
                self.assertEqual(str(demande.received_date), "2026-12-25")
                self.assertEqual(str(demande.response_deadline), "2027-01-24")

    def test_sans_fuseau_de_societe_le_jour_retenu_est_le_plus_tot(self):
        """Repli explicite : UTC-12. Une échéance peut sortir un jour tôt, jamais un jour tard."""
        self.env.ref("base.user_root").tz = False
        self.company.partner_id.tz = False
        self.assertEqual(self.Request._company_timezone(self.company), ("Etc/GMT+12", "fallback"))
        # 8 h UTC le 26 : déjà le 26 à Montréal comme à UTC, encore le 25 à UTC-12.
        with freeze_time("2026-12-26 08:00:00"), self.assertLogs(JOURNAL, level="WARNING") as journal:
            demande = self._systeme().register_request(
                {"request_type": "access", "requester_name": "Personne Essai loi25"},
                origin="intake")
            self.assertEqual(str(demande.received_date), "2026-12-25")
            self.assertEqual(str(demande.response_deadline), "2027-01-24")
        self.assertTrue(any("no timezone" in ligne for ligne in journal.output),
                        "le repli ne se dit pas au journal")
        self.company.partner_id.tz = "America/Toronto"
        self.assertEqual(self.Request._company_timezone(self.company),
                         ("America/Toronto", "company"))

    def test_une_reception_au_lendemain_de_l_usager_est_refusee(self):
        """La garde comparait à UTC + 1 : le soir, le surlendemain du serveur passait."""
        self.agent.tz = "America/Toronto"
        self.company.partner_id.tz = "America/Toronto"
        with freeze_time("2026-12-26 03:30:00"):
            sans_date = self._ouvre()
            self.assertEqual(str(sans_date.received_date), "2026-12-25")
            self.assertEqual(str(sans_date.response_deadline), "2027-01-24")
            with self.assertRaises(ValidationError):
                self._ouvre(received_date="2026-12-26")

    # --- Gagner du temps -----------------------------------------------------------

    def test_repousser_la_reception_est_reserve_au_responsable_avec_motif(self):
        """Une agente réécrivait la réception au jour 29 : trente jours de plus, sans rien dire."""
        demande = self._ouvre(received_date=self.jour - timedelta(days=29))
        with self.assertRaises(UserError):
            demande.write({"received_date": self.jour - timedelta(days=10)})
        self.assertEqual(demande.received_date, self.jour - timedelta(days=29))
        responsable = demande.with_user(self.officer)
        with self.assertRaises(UserError):
            responsable.write({"received_date": self.jour - timedelta(days=10)})
        with self.assertRaises(UserError):
            responsable.write({"received_date": self.jour - timedelta(days=10),
                               "correction_reason": "  \n "})
        responsable.write({"received_date": self.jour - timedelta(days=10),
                           "correction_reason": "MOTIF-DE-CORRECTION-loi25 <b>gras</b>"})
        self.assertEqual(demande.response_deadline, self.jour + timedelta(days=20))
        self.assertFalse(responsable.correction_reason,
                         "le motif reste : il couvrirait la correction suivante")
        fil = self._fil(demande)
        self.assertIn("Correction made by the privacy officer", fil)
        self.assertIn("date of receipt moved from", fil)
        self.assertIn("MOTIF-DE-CORRECTION-loi25", fil)
        self.assertNotIn("<b>gras</b>", fil, "le motif entre au fil sans être échappé")
        self.assertLessEqual({"received_date", "response_deadline"}, self._suivis(demande))
        # Chaque correction porte son motif : celui d'hier ne couvre pas celle d'aujourd'hui.
        with self.assertRaises(UserError):
            responsable.write({"received_date": self.jour - timedelta(days=5)})
        # Avancer la réception raccourcit le délai : libre.
        demande.write({"received_date": self.jour - timedelta(days=20)})
        self.assertEqual(demande.response_deadline, self.jour + timedelta(days=10))

    def test_le_motif_d_une_correction_s_ecrit_par_le_responsable(self):
        demande = self._ouvre(received_date=self.jour - timedelta(days=8))
        with self.assertRaises(AccessError):
            demande.write({"correction_reason": "Motif préparé par l'agente"})
        # Un motif laissé en attente par le responsable ne passe pas au nom d'une agente.
        demande.with_user(self.officer).write({"correction_reason": "Motif en attente"})
        with self.assertRaises(UserError):
            demande.write({"received_date": self.jour - timedelta(days=2)})
        self.assertEqual(demande.received_date, self.jour - timedelta(days=8))
        self.assertEqual(demande.with_user(self.officer).correction_reason, "Motif en attente",
                         "le témoin n'est pas en place")
        # Resté sans emploi, il ne reste pas sur une demande fermée (il y serait figé).
        self._ferme(demande)
        self.assertFalse(demande.with_user(self.officer).correction_reason)

    def test_changer_le_type_pour_gagner_du_temps_est_reserve(self):
        """En retard, passer en plainte effaçait le refus réputé ; à temps, une cible interne
        plus longue repoussait l'échéance."""
        self._param("privacy_consent.rights_internal_target_days", "365")
        retard = self._ouvre(received_date=self.jour - timedelta(days=40))
        self.assertTrue(retard.deemed_refused, "le témoin n'est pas en place")
        with self.assertRaises(UserError):
            retard.write({"request_type": "complaint"})
        # Échéance dépassée : même un type au même délai ne se change plus sans le responsable.
        with self.assertRaises(UserError):
            retard.write({"request_type": "rectification"})
        self.assertEqual(retard.request_type, "access")
        a_temps = self._ouvre(received_date=self.jour - timedelta(days=5))
        with self.assertRaises(UserError):
            a_temps.write({"request_type": "complaint"})
        # Avant l'échéance, un type qui ne repousse rien reste libre.
        a_temps.write({"request_type": "rectification"})
        self.assertEqual(a_temps.request_type, "rectification")
        retard.with_user(self.officer).write({
            "request_type": "complaint", "correction_reason": "REQUALIFIEE-EN-PLAINTE-loi25"})
        self.assertEqual(retard.deadline_basis, "internal")
        self.assertIn("REQUALIFIEE-EN-PLAINTE-loi25", self._fil(retard))
        self.assertIn("type changed from", self._fil(retard))
        a_temps.with_user(self.officer).write({
            "request_type": "complaint", "correction_reason": "PLAINTE-AVANT-L-ECHEANCE-loi25"})
        self.assertIn("type changed from", self._fil(a_temps))
        self.assertNotIn("deadline moved from", self._fil(a_temps))

    def test_une_cible_interne_relevee_ne_donne_pas_de_temps_en_douce(self):
        """La cible interne relevée après coup ne déplace pas une échéance que personne ne
        touche ; à la première correction de date, elle l'aurait repoussée de 335 jours."""
        plainte = self._ouvre(request_type="complaint", received_date=self.jour - timedelta(days=40))
        temoin = self._ouvre(request_type="complaint", received_date=self.jour - timedelta(days=40))
        echeance = plainte.response_deadline
        self.assertEqual(echeance, self.jour - timedelta(days=10), "le témoin n'est pas en place")
        self._param("privacy_consent.rights_internal_target_days", "365")
        # Avancer la réception d'un jour : rien de gagné en apparence, l'échéance recalculée oui.
        with self.assertRaises(UserError):
            plainte.write({"received_date": self.jour - timedelta(days=41)})
        self.assertEqual(plainte.response_deadline, echeance)
        temoin.with_user(self.officer).write({
            "received_date": self.jour - timedelta(days=41),
            "correction_reason": "CIBLE-RELEVEE-loi25"})
        self.assertEqual(temoin.response_deadline, self.jour + timedelta(days=324))
        self.assertIn("deadline moved from", self._fil(temoin))
        # Fermée telle quelle : jugée sur l'échéance qu'elle portait, pas sur la cible du jour.
        self._ferme(plainte)
        self.assertTrue(plainte.closed_late, "le retard est jugé sur la cible du jour")

    def test_fermer_apres_l_echeance_garde_le_fait(self):
        """Fermer sans réponse une demande réputée refusée effaçait le retard des compteurs."""
        tableau = self.env["privacy.dashboard"].with_user(self.officer)
        retard = self._ouvre(received_date=self.jour - timedelta(days=40))
        a_temps = self._ouvre(received_date=self.jour - timedelta(days=4))
        self.assertTrue(retard.deemed_refused, "le témoin n'est pas en place")
        avant = tableau._get_rights_stats()
        self._ferme(retard)
        self._ferme(a_temps)
        apres = tableau._get_rights_stats()
        self.assertTrue(retard.closed_late)
        self.assertFalse(retard.answered_late, "aucune réponse n'a été donnée")
        self.assertFalse(retard.is_overdue)
        self.assertFalse(a_temps.closed_late)
        self.assertEqual(apres["rights_overdue"] - avant["rights_overdue"], -1)
        self.assertEqual(apres["rights_closed_late"] - avant["rights_closed_late"], 1)
        self.assertEqual(self.Request.search(
            [("closed_late", "=", True), ("id", "in", (retard | a_temps).ids)]), retard)
        self.assertEqual(tableau.create({}).action_view_rights_closed_late()["res_model"],
                         "privacy.rights.request")
        # Le compteur regarde douze mois en arrière.
        retard.sudo().write({"closed_on": self.jour - timedelta(days=400)})
        self.assertEqual(tableau._get_rights_stats()["rights_closed_late"],
                         avant["rights_closed_late"])

    def test_le_refus_repute_vaut_aussi_pour_une_demande_verbale(self):
        """Sens strict gardé (l'art. 30 ne vise que l'écrit), et l'aide le dit."""
        verbale = self._ouvre(channel="verbal", received_date=self.jour - timedelta(days=40))
        self.assertTrue(verbale.deemed_refused)
        aide = self.Request.with_context(lang="en_US").fields_get(["deemed_refused"], ["help"])
        self.assertIn("verbal request too", aide["deemed_refused"]["help"])

    # --- Le passage quotidien -----------------------------------------------------

    def test_le_retard_remplace_le_rappel(self):
        demande = self._ouvre(received_date=self.jour - timedelta(days=25))
        self._passe()
        self.assertEqual(len(self._activites(demande, "reminder")), 1, "le témoin n'est pas en place")
        with freeze_time(self.jour + timedelta(days=10)):
            self._passe()
            self.assertFalse(self._activites(demande, "reminder"), "le rappel reste sous le retard")
            self.assertEqual(len(self._activites(demande, "overdue")), 1)
            self.assertEqual(len(self._activites(demande)), 2)

    def test_une_cible_interne_ne_se_dit_jamais_delai_de_la_loi(self):
        """La note de retard d'une plainte disait « réputée refusée (art. 32) »."""
        plainte = self._ouvre(request_type="complaint", received_date=self.jour - timedelta(days=40))
        acces = self._ouvre(received_date=self.jour - timedelta(days=40))
        self._passe()
        self.assertIn("deemed refused (s. 32)", self._activites(acces, "overdue").note,
                      "le témoin ne dit pas l'article : l'essai ne mesure rien")
        note = self._activites(plainte, "overdue").note
        self.assertNotIn("32", note)
        self.assertIn("not a time limit set by the Act", note)
        self.assertIn("OVERDUE", self._activites(acces, "overdue").summary)
        self.assertNotIn("OVERDUE", self._activites(plainte, "overdue").summary)
        self.assertIn("(internal target)", self._activites(plainte, "answer").summary)
        self.assertNotIn("internal target", self._activites(acces, "answer").summary)
        bientot = self._ouvre(request_type="withdrawal", received_date=self.jour - timedelta(days=25))
        self._passe()
        self.assertIn("internal target", self._activites(bientot, "reminder").summary)
        self.assertIn("not a time limit set by the Act", self._activites(bientot, "reminder").note)
        aide = self.Request.with_context(lang="en_US").fields_get(["received_date"], ["help"])
        self.assertIn("the internal target of the organization does", aide["received_date"]["help"])

    def test_une_demande_qui_leve_n_arrete_pas_le_passage(self):
        lot = self.Request
        for rang in range(3):
            lot |= self._ouvre(received_date=self.jour - timedelta(days=40),
                               requester_name="Isolement loi25 %s" % rang)
        premiere, suivantes = lot.sorted("id")[0], lot.sorted("id")[1:]
        origine = Modele._schedule_for_responsible

        def piege(self, kind, deadline):
            # L'activité est déjà créée quand la demande lève : le travail à moitié fait.
            fait = origine(self, kind, deadline)
            if self.id == premiere.id:
                raise ValueError("demande empoisonnée (artificielle)")
            return fait

        leve = None
        with patch.object(Modele, "_schedule_for_responsible", piege), \
                self.assertLogs(JOURNAL, level="ERROR") as journal:
            try:
                self._passe()
            except ValueError as exc:
                leve = exc
        self.assertIsNone(leve, "une seule demande a arrêté tout le passage")
        self.assertTrue(any(str(premiere.id) in ligne for ligne in journal.output))
        self.assertFalse(premiere.overdue_notified_for)
        self.assertFalse(self._activites(premiere, "overdue"),
                         "le travail à moitié fait de la demande qui a levé reste en place")
        self.assertEqual([bool(d.overdue_notified_for) for d in suivantes], [True, True])
        self.assertEqual([len(self._activites(d, "overdue")) for d in suivantes], [1, 1])

    def test_la_reprise_par_le_passage_n_ajoute_pas_d_activite(self):
        demande = self._ouvre()
        self.assertEqual(len(self._activites(demande)), 1, "le témoin n'est pas en place")
        self.officer.active = False
        self.g_officer.sudo().write({"users": [(4, self.designe.id)]})
        self._passe()
        self.assertEqual(demande.user_id, self.designe)
        activites = self._activites(demande)
        self.assertEqual(len(activites), 1, "la reprise ajoute une activité à celle qui existait")
        self.assertEqual(activites.user_id, self.designe)


@tagged("post_install", "-at_install", "privacy_consent")
class TestDroitsParcours(TransactionCase, DroitsFixture):
    """Reçue, identité vérifiée, en traitement, répondue ou refusée : ce que chaque pas exige."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._fixture()

    REFUS = {"refusal_reason": "Motif d'essai", "refusal_legal_provision": "Disposition d'essai",
             "refusal_recourse": "Recours et délai d'essai"}

    def test_parcours_complet(self):
        demande = self._ouvre(partner_id=self.personne.id)
        demande.write({"identity_method": "callback", "identity_note": "Rappel au numéro au dossier"})
        demande.action_verify_identity()
        self.assertEqual(demande.state, "identity_verified")
        self.assertEqual(demande.identity_verified_by_id, self.agent)
        self.assertTrue(demande.identity_verified_on)
        demande.action_start()
        self.assertEqual(demande.state, "in_progress")
        demande.write({"response_form": "email", "response_note": "Copie remise."})
        demande.action_answer()
        self.assertEqual(demande.state, "answered")
        self.assertEqual(demande.response_date, self.jour)
        self.assertEqual(demande.closed_on, self.jour)
        self.assertFalse(demande.answered_late)
        self.assertFalse(self._activites(demande))

    def test_l_identite_se_verifie_avant_de_traiter(self):
        demande = self._ouvre()
        with self.assertRaises(UserError) as refus:
            demande.with_context(lang="en_US").action_start()
        # Refusé à la transition, avec le motif qui dit quoi faire : la contrainte jugée après
        # l'écriture refuserait aussi, d'une autre phrase.
        self.assertIn("tick the box and say how it was established", str(refus.exception))
        self.assertEqual(demande.state, "received")
        # Une plainte n'est pas une demande d'accès : elle se traite sans cette preuve.
        plainte = self._ouvre(request_type="complaint")
        try:
            plainte.action_start()
        except UserError:
            self.fail("une plainte se traite sans preuve d'identité")
        self.assertEqual(plainte.state, "in_progress")

    def test_identite_cochee_sans_methode_refusee(self):
        demande = self._ouvre()
        with self.assertRaises(ValidationError):
            demande.action_verify_identity()
        with self.assertRaises(ValidationError):
            self._ouvre(identity_verified=True)

    def test_la_verification_ne_se_retire_pas_en_cours_de_route(self):
        demande = self._identifie(self._ouvre())
        with self.assertRaises(UserError) as refus:
            demande.with_context(lang="en_US").write({"identity_verified": False})
        # Le motif de CETTE garde : la contrainte d'identité refuserait aussi, autrement.
        self.assertIn("cannot be withdrawn once the request has moved on", str(refus.exception))
        self.assertTrue(demande.identity_verified)
        # Une plainte en traitement n'exige pas l'identité : seule cette garde tient le retrait.
        plainte = self._ouvre(request_type="complaint")
        plainte.write({"identity_verified": True, "identity_method": "callback"})
        plainte.action_start()
        with self.assertRaises(UserError):
            plainte.write({"identity_verified": False})
        self.assertTrue(plainte.identity_verified)

    def test_un_refus_exige_motifs_disposition_et_recours(self):
        """Art. 34 : les trois mentions, sans exception."""
        for manquant in self.REFUS:
            with self.subTest(manquant=manquant):
                demande = self._ouvre()
                demande.write(dict({k: v for k, v in self.REFUS.items() if k != manquant},
                                   response_form="mail"))
                with self.assertRaises(UserError):
                    demande.action_refuse()
                self.assertEqual(demande.state, "received")
        demande = self._ouvre()
        demande.write(dict(self.REFUS, response_form="mail"))
        demande.action_refuse()
        self.assertEqual(demande.state, "refused")
        self.assertEqual(demande.closed_on, self.jour)

    def test_un_refus_sans_forme_de_reponse_est_refuse(self):
        demande = self._ouvre()
        demande.write(self.REFUS)
        with self.assertRaises(UserError):
            demande.action_refuse()

    def test_un_refus_partiel_exige_les_memes_mentions(self):
        demande = self._identifie(self._ouvre())
        demande.write({"response_form": "email", "partial_refusal": True})
        with self.assertRaises(UserError):
            demande.action_answer()
        demande.write(self.REFUS)
        demande.action_answer()
        self.assertEqual(demande.state, "answered")

    def test_la_cessation_de_diffusion_atteste_ce_qui_a_ete_fait(self):
        """Art. 28.1 : la réponse écrite atteste la cessation, la désindexation ou la réindexation."""
        demande = self._identifie(self._ouvre(request_type="dissemination"))
        demande.write({"response_form": "email"})
        with self.assertRaises(UserError):
            demande.action_answer()
        demande.write({"dissemination_action": "deindexed"})
        demande.action_answer()
        self.assertEqual(demande.state, "answered")

    def test_des_frais_exigent_d_avoir_ete_annonces(self):
        """Art. 33 : le montant approximatif est annoncé avant de procéder."""
        demande = self._identifie(self._ouvre())
        demande.write({"response_form": "email", "fee_amount": 25.0})
        with self.assertRaises(UserError):
            demande.action_answer()
        demande.write({"fee_notified_on": self.jour})
        demande.action_answer()
        self.assertEqual(demande.state, "answered")

    def test_fermer_sans_reponse_exige_un_motif(self):
        demande = self._ouvre()
        with self.assertRaises(UserError):
            demande.action_cancel()
        demande.write({"cancel_reason": "Retirée par la personne"})
        demande.action_cancel()
        self.assertEqual(demande.state, "cancelled")
        self.assertEqual(demande.closed_on, self.jour)

    def test_une_demande_fermee_ne_se_rouvre_pas(self):
        demande = self._ferme()
        for etat in ("received", "identity_verified", "in_progress", "answered", "refused"):
            # Sous le superutilisateur aussi : rien dans le système n'a de raison de rouvrir.
            with self.subTest(etat=etat), self.assertRaises(UserError):
                demande.sudo().write(dict(self.REFUS, state=etat, response_form="mail",
                                          response_date=self.jour))

    def test_pas_de_saut_de_recue_a_repondue(self):
        demande = self._ouvre(identity_verified=True, identity_method="in_person")
        with self.assertRaises(UserError):
            demande.write({"state": "answered", "response_form": "mail", "response_date": self.jour})

    def test_une_demande_fermee_est_figee(self):
        """TOUS les champs du gel, un par un, et le motif du refus est le gel."""
        sien = self._consentement(self.personne)
        destruction = self.env["privacy.destruction.request"].create_partner_destruction_request(
            self.personne.id, reason="Essai loi25")
        cadre = self.env["privacy.framework"].create({
            "code": "ESSAIloi25", "name": "Cadre d'essai loi25",
            "law_citation_en": "LOI-D-UN-AUTRE-CADRE", "law_citation_fr": "LOI-D-UN-AUTRE-CADRE"})
        demande = self._ferme(self._ouvre(description="Ce qui a été demandé",
                                          partner_id=self.personne.id))
        autres = {
            "request_type": "complaint", "partner_id": self.autre.id, "requester_name": "Autre nom",
            "requester_email": "autre-nom@example.invalid", "requester_capacity": "heir",
            "channel": "mail", "description": "Autre chose",
            "received_date": self.jour - timedelta(days=9), "company_id": self.societe_b.id,
            "identity_verified": True, "identity_method": "other", "identity_note": "Ajout",
            "response_date": self.jour - timedelta(days=1), "response_form": "mail",
            "response_lang": "en_US", "response_note": "Ajout", "partial_refusal": True,
            "dissemination_action": "ceased", "refusal_reason": "Ajout",
            "refusal_legal_provision": "Ajout", "refusal_recourse": "Ajout", "fee_amount": 12.0,
            "fee_notified_on": self.jour, "cancel_reason": "Autre motif", "state": "received",
            "consent_ids": [(6, 0, sien.ids)], "destruction_request_ids": [(4, destruction.id)],
            "framework_id": cadre.id, "correction_reason": "Ajout",
        }
        self.assertEqual(set(autres), set(Modele._FROZEN_WHEN_CLOSED),
                         "l'essai ne parcourt pas exactement les champs du gel")
        anglais = demande.with_context(lang="en_US")
        for champ, valeur in autres.items():
            with self.subTest(champ=champ):
                with self.assertRaises(UserError) as refus:
                    anglais.write({champ: valeur})
                self.assertIn("is closed", str(refus.exception), "refusé par une autre garde")
        # Réécrire la même valeur ne change rien (une relation aussi), et la discussion reste ouverte.
        demande.write({"description": "Ce qui a été demandé", "consent_ids": [(6, 0, [])]})
        demande.message_post(body="Précision après la fermeture")
        demande.sudo().write({"description": "Corrigé par le système"})
        self.assertEqual(demande.description, "Corrigé par le système")
        # La seule exception nommée : la personne qui en avait la charge peut partir.
        demande.write({"user_id": self.designe.id})
        self.assertEqual(demande.user_id, self.designe)

    def test_tout_champ_stocke_est_gele_reserve_ou_nomme(self):
        """Un champ stocké ajouté demain et oublié des trois listes fait échouer ici."""
        listes = (Modele._SYSTEM_FIELDS, Modele._FROZEN_WHEN_CLOSED, Modele._WRITABLE_WHEN_CLOSED)
        connus = [nom for liste in listes for nom in liste]
        self.assertEqual(len(connus), len(set(connus)), "un champ est dans deux listes")
        herites = set(self.env["mail.thread"]._fields) | set(self.env["mail.activity.mixin"]._fields)
        oublies = sorted(
            nom for nom, champ in self.Request._fields.items()
            if champ.store and nom not in herites and nom not in models.MAGIC_COLUMNS
            and nom not in connus)
        self.assertEqual(oublies, [], "champ(s) stocké(s) ni gelé(s), ni réservé(s), ni nommé(s)")
        self.assertEqual(Modele._WRITABLE_WHEN_CLOSED, ("user_id",))
        self.assertEqual(sorted(set(connus) - set(self.Request._fields)), [])

    def test_une_reponse_apres_l_echeance_est_marquee_tardive(self):
        demande = self._identifie(self._ouvre(received_date=self.jour - timedelta(days=40)))
        demande.write({"response_form": "email"})
        demande.action_answer()
        self.assertTrue(demande.answered_late)
        self.assertTrue(demande.closed_late)

    def test_une_reponse_datee_d_avant_la_reception_est_refusee(self):
        demande = self._identifie(self._ouvre(received_date=self.jour - timedelta(days=4)))
        with self.assertRaises(UserError):
            demande.write({"state": "answered", "response_form": "email",
                           "response_date": self.jour - timedelta(days=6)})

    def test_ouvrir_la_demande_de_destruction_de_la_famille(self):
        demande = self._ouvre(request_type="erasure", partner_id=self.personne.id)
        with self.assertRaises(UserError):
            demande.with_user(self.officer).action_create_destruction_request()
        self._identifie(demande)
        action = demande.with_user(self.officer).action_create_destruction_request()
        self.assertEqual(action["res_model"], "privacy.destruction.request")
        self.assertEqual(demande.destruction_request_ids.ids, [action["res_id"]])
        self.assertEqual(demande.destruction_request_ids.partner_id, self.personne)
        self.assertEqual(demande.destruction_request_ids.state, "pending",
                         "la demande de destruction ne s'exécute pas toute seule")


    # --- Cas 1 : la date de fermeture et la garde de conservation ----

    def test_la_fermeture_se_date_du_jour_reel(self):
        """Par le chemin d'une agente : une date de réponse de 2019 datait la fermeture de
        2019, et la demande se supprimait le jour même."""
        demande = self._ouvre()
        demande.write({"state": "cancelled", "cancel_reason": "Doublon d'essai",
                       "response_date": "2019-01-01"})
        self.assertEqual(demande.closed_on, self.jour)
        self.assertFalse(demande.response_date, "une fermeture sans réponse garde une date de réponse")
        with self.assertRaises(UserError):
            demande.with_user(self.officer).unlink()
        self.assertTrue(demande.exists())
        # En deux temps : la date tapée d'abord, la fermeture ensuite.
        seconde = self._ouvre()
        seconde.write({"response_date": "2019-01-01", "cancel_reason": "Doublon d'essai"})
        seconde.action_cancel()
        self.assertEqual((seconde.closed_on, seconde.response_date), (self.jour, False))

    def test_reception_reculee_puis_reponse_antidatee(self):
        demande = self._identifie(self._ouvre())
        demande.write({"received_date": self.jour - timedelta(days=1500)})
        demande.write({"state": "answered", "response_form": "email",
                       "response_date": self.jour - timedelta(days=1400)})
        self.assertEqual(demande.closed_on, self.jour)
        self.assertTrue(demande.answered_late)
        self.assertTrue(demande.closed_late)
        with self.assertRaises(UserError):
            demande.with_user(self.officer).unlink()
        self.assertTrue(demande.exists())

    def test_une_reponse_ne_se_date_pas_dans_le_futur(self):
        demande = self._identifie(self._ouvre())
        with self.assertRaises(ValidationError):
            demande.write({"response_date": self.jour + timedelta(days=1)})
        with self.assertRaises(ValidationError):
            demande.write({"state": "answered", "response_form": "email",
                           "response_date": self.jour + timedelta(days=400)})
        self.assertEqual(demande.state, "identity_verified")

    def test_antidater_une_reponse_tardive_est_reserve_au_responsable(self):
        """Répondre aujourd'hui en datant d'avant l'échéance faisait passer la demande pour
        répondue à temps."""
        demande = self._identifie(self._ouvre(received_date=self.jour - timedelta(days=40)))
        self.assertTrue(demande.deemed_refused, "le témoin n'est pas en place")
        avant_l_echeance = self.jour - timedelta(days=12)
        with self.assertRaises(UserError):
            demande.write({"state": "answered", "response_form": "email",
                           "response_date": avant_l_echeance})
        # En deux temps : la date d'abord, le bouton ensuite.
        demande.write({"response_date": avant_l_echeance, "response_form": "email"})
        with self.assertRaises(UserError):
            demande.action_answer()
        self.assertEqual(demande.state, "identity_verified")
        responsable = demande.with_user(self.officer)
        with self.assertRaises(UserError):
            responsable.action_answer()
        responsable.write({"correction_reason": "REPONSE-POSTEE-AVANT-loi25"})
        responsable.action_answer()
        self.assertEqual((demande.state, demande.response_date), ("answered", avant_l_echeance))
        self.assertFalse(demande.answered_late)
        self.assertTrue(demande.closed_late, "fermée après l'échéance : le fait reste")
        self.assertEqual(demande.closed_on, self.jour)
        self.assertIn("REPONSE-POSTEE-AVANT-loi25", self._fil(demande))
        self.assertFalse(responsable.correction_reason)

    def test_une_reponse_d_il_y_a_trois_jours_reste_permise(self):
        il_y_a_trois_jours = self.jour - timedelta(days=3)
        demande = self._identifie(self._ouvre(received_date=self.jour - timedelta(days=10)))
        demande.write({"state": "answered", "response_form": "mail",
                       "response_date": il_y_a_trois_jours})
        self.assertEqual((demande.response_date, demande.closed_on), (il_y_a_trois_jours, self.jour))
        self.assertFalse(demande.closed_late)
        # En retard, datée d'après l'échéance : rien n'est gagné, l'agente le peut.
        tardive = self._identifie(self._ouvre(received_date=self.jour - timedelta(days=40)))
        tardive.write({"state": "answered", "response_form": "mail",
                       "response_date": il_y_a_trois_jours})
        self.assertTrue(tardive.answered_late)

    # --- Des blancs ne sont pas une mention ---------------------------------------

    def test_des_mentions_blanches_ne_sont_pas_des_mentions(self):
        for blanche in self.REFUS:
            with self.subTest(blanche=blanche):
                demande = self._ouvre()
                demande.write(dict(self.REFUS, response_form="mail", **{blanche: " \n\t "}))
                with self.assertRaises(UserError):
                    demande.action_refuse()
                self.assertEqual(demande.state, "received")
        demande = self._ouvre()
        with self.assertRaises(UserError):
            demande.write({"state": "cancelled", "cancel_reason": "   "})
        with self.assertRaises(ValidationError):
            self._ouvre(requester_name="   ")

    # --- L'identité, jugée à chaque écriture --------------------------------------

    def test_revenir_a_un_type_legal_sans_identite_est_refuse(self):
        """Plainte, mise en traitement sans identité, puis retour au type « accès »."""
        plainte = self._ouvre(request_type="complaint")
        plainte.action_start()
        with self.assertRaises(ValidationError):
            plainte.write({"request_type": "access"})
        self.assertEqual((plainte.state, plainte.request_type), ("in_progress", "complaint"))

    # --- La personne ne change pas sous une identité vérifiée ---------------------

    def test_la_personne_ne_change_pas_sous_une_identite_verifiee(self):
        demande = self._ouvre(request_type="portability", partner_id=self.personne.id)
        demande.write({"identity_verified": True, "identity_method": "callback"})
        # Sans aucun fichier d'export : l'identité vérifiée suffit à fixer la personne.
        self.assertFalse(demande.export_attachment_ids, "le témoin n'est pas en place")
        with self.assertRaises(UserError) as refus:
            demande.with_context(lang="en_US").write({"partner_id": self.autre.id})
        self.assertIn("The identity was verified for the person", str(refus.exception))
        demande.action_generate_export()
        self.assertEqual(len(demande.export_attachment_ids), 2, "le témoin n'est pas en place")
        for autre in (self.autre.id, False):
            with self.subTest(vers=autre), self.assertRaises(UserError):
                demande.write({"partner_id": autre})
        self.assertEqual(demande.partner_id, self.personne)
        empreintes = demande.export_digest
        # Décocher l'identité retire les fichiers, et le dit.
        demande.write({"identity_verified": False})
        self.assertFalse(demande.export_attachment_ids, "les fichiers de l'ancienne vérification restent")
        self.assertFalse(self.env["ir.attachment"].sudo().search(
            [("res_model", "=", "privacy.rights.request"), ("res_id", "=", demande.id)]))
        self.assertFalse(demande.identity_verified_by_id)
        self.assertFalse(demande.identity_verified_on)
        self.assertEqual(demande.export_digest, empreintes)
        self.assertIn("Identity check withdrawn: the export files were removed", self._fil(demande))
        demande.write({"partner_id": self.autre.id})
        self.assertEqual(demande.partner_id, self.autre)
        with self.assertRaises(UserError):
            demande.action_generate_export()

    def test_des_fichiers_d_export_fixent_la_personne_et_la_societe(self):
        """Seconde moitié de la garde : des fichiers présents sans identité cochée (état que
        seul le système peut produire)."""
        demande = self._ouvre(partner_id=self.personne.id)
        piece = self.env["ir.attachment"].create({
            "name": "export-loi25.json", "raw": b"{}",
            "res_model": "privacy.rights.request", "res_id": demande.id})
        demande.sudo().write({"export_attachment_ids": [(4, piece.id)]})
        deux = self._compte("Deux sociétés loi25", "deux", self.env.ref("base.group_user") | self.g_user,
                            societes=self.company | self.societe_b)
        with self.assertRaises(UserError):
            demande.write({"partner_id": self.autre.id})
        with self.assertRaises(UserError):
            demande.with_user(deux).write({"company_id": self.societe_b.id, "user_id": False})
        demande.action_remove_export_files()
        demande.write({"partner_id": self.autre.id})
        self.assertEqual(demande.partner_id, self.autre)

    # --- Ce qui est lié est à la personne ------------------------------------------

    def test_seuls_les_consentements_de_la_personne_se_lient(self):
        sien = self._consentement(self.personne)
        d_un_autre = self._consentement(self.autre)
        demande = self._ouvre(partner_id=self.personne.id)
        with self.assertRaises(ValidationError):
            demande.write({"consent_ids": [(6, 0, d_un_autre.ids)]})
        with self.assertRaises(ValidationError):
            demande.write({"consent_ids": [(6, 0, (sien | d_un_autre).ids)]})
        demande.write({"consent_ids": [(6, 0, sien.ids)]})
        self.assertEqual(demande.consent_ids, sien)
        sans_fiche = self._ouvre()
        with self.assertRaises(ValidationError):
            sans_fiche.write({"consent_ids": [(6, 0, sien.ids)]})
        # Changer de personne laisserait le consentement de l'ancienne sur la demande.
        with self.assertRaises(ValidationError):
            demande.write({"partner_id": self.autre.id})
        destruction = self.env["privacy.destruction.request"].create_partner_destruction_request(
            self.autre.id, reason="Essai loi25")
        with self.assertRaises(ValidationError):
            demande.write({"destruction_request_ids": [(4, destruction.id)]})

    # --- La société --------------------------------------------------------------

    def test_la_societe_ne_change_que_vers_une_societe_de_l_usager(self):
        demande = self._ouvre()
        with self.assertRaises(AccessError):
            demande.write({"company_id": self.societe_b.id, "user_id": False})
        self.assertEqual(demande.company_id, self.company)
        deux = self._compte("Deux sociétés loi25", "deux", self.env.ref("base.group_user") | self.g_user,
                            societes=self.company | self.societe_b)
        # Le responsable doit pouvoir ouvrir la demande là où elle va.
        with self.assertRaises(ValidationError):
            demande.with_user(deux).write({"company_id": self.societe_b.id})
        demande.with_user(deux).write({"company_id": self.societe_b.id, "user_id": False})
        self.assertEqual(demande.sudo().company_id, self.societe_b)
        self.assertIn("company_id", self._suivis(demande))


@tagged("post_install", "-at_install", "privacy_consent")
class TestDroitsGardes(TransactionCase, DroitsFixture):
    """Ce qu'un appel direct ne peut pas faire : forcer un état, réécrire une trace, supprimer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._fixture()

    def _saine(self, demande):
        self.assertEqual(demande.state, "received")
        self.assertEqual(demande.origin, "backoffice")
        for champ in ("external_reference", "closed_on", "answered_late", "export_digest",
                      "export_generated_on", "reminder_for", "overdue_notified_for",
                      "identity_verified_by_id", "identity_verified_on", "holdings_inventory",
                      "closed_late", "export_generated_by_id", "export_summary",
                      "export_with_response", "correction_reason"):
            self.assertFalse(demande[champ], "%s est passé à la création" % champ)
        self.assertTrue(demande.name.startswith("DP-"), demande.name)

    def test_une_creation_directe_ne_force_ni_etat_ni_trace(self):
        # « refused » : l'état fermé qu'aucune autre garde n'arrêterait (une demande forgée
        # « answered » sans identité vérifiée tomberait aussi sur la contrainte d'identité).
        self._saine(self._ouvre(
            state="refused", origin="intake", external_reference="FORGE-1", closed_on=self.jour,
            answered_late=True, export_digest="faux", export_generated_on=fields.Datetime.now(),
            reminder_for=self.jour, overdue_notified_for=self.jour, name="FAUX-1",
            identity_verified_by_id=self.officer.id, identity_verified_on=fields.Datetime.now(),
            holdings_inventory="faux", closed_late=True, export_generated_by_id=self.officer.id,
            export_summary="faux", export_with_response=True, correction_reason="faux"))

    def test_les_defauts_du_contexte_ne_forcent_rien(self):
        """L'ORM applique `default_*` aux clés ABSENTES : chaque champ réservé a sa valeur sûre."""
        contexte = {
            "default_state": "refused", "default_origin": "intake",
            "default_external_reference": "FORGE-2", "default_closed_on": str(self.jour),
            "default_answered_late": True, "default_export_digest": "faux",
            "default_reminder_for": str(self.jour), "default_overdue_notified_for": str(self.jour),
            "default_identity_verified_by_id": self.officer.id, "default_holdings_inventory": "faux",
            "default_closed_late": True, "default_export_summary": "faux",
            "default_export_with_response": True, "default_correction_reason": "faux",
            "default_export_generated_by_id": self.officer.id,
        }
        self._saine(self.Request.with_user(self.agent).with_context(**contexte).create(
            {"request_type": "access", "requester_name": "Personne Essai loi25"}))

    def test_les_champs_du_systeme_ne_s_ecrivent_pas(self):
        demande = self._ouvre()
        maintenant = fields.Datetime.now()
        essais = (("name", "FAUX"), ("origin", "intake"), ("external_reference", "X"),
                  ("closed_on", self.jour), ("answered_late", True), ("export_digest", "x"),
                  ("export_generated_on", maintenant), ("reminder_for", self.jour),
                  ("overdue_notified_for", self.jour), ("identity_verified_by_id", self.officer.id),
                  ("identity_verified_on", maintenant), ("holdings_inventory", "x"),
                  ("deadline_basis", "internal"), ("closed_late", True), ("export_summary", "x"),
                  ("export_generated_by_id", self.officer.id), ("export_with_response", True))
        self.assertEqual({champ for champ, _valeur in essais} | {"response_deadline",
                                                                "export_attachment_ids"},
                         set(Modele._SYSTEM_FIELDS), "un champ réservé n'est pas éprouvé")
        for champ, valeur in essais:
            with self.subTest(champ=champ), self.assertRaises(UserError):
                demande.write({champ: valeur})
        piece = self.env["ir.attachment"].create({"name": "piece-loi25.txt", "raw": b"x"})
        with self.assertRaises(UserError):
            demande.write({"export_attachment_ids": [(4, piece.id)]})
        # Réécrire une relation à l'identique n'est pas un changement.
        demande.write({"export_attachment_ids": [(6, 0, [])]})

    def test_la_verification_d_identite_est_signee_par_qui_la_fait(self):
        demande = self._ouvre(identity_verified=True, identity_method="in_person",
                              identity_verified_by_id=self.officer.id)
        self.assertEqual(demande.identity_verified_by_id, self.agent)

    # --- Suppression : la demande est une pièce de preuve --------------------------------

    def test_une_demande_ouverte_ne_se_supprime_pas(self):
        demande = self._ouvre()
        with self.assertRaises(UserError) as refus:
            demande.with_user(self.officer).with_context(lang="en_US").unlink()
        # Le bon motif : « encore ouverte », pas « gardée N jours après sa fermeture ».
        self.assertIn("still open", str(refus.exception))
        with self.assertRaises(UserError):
            demande.sudo().unlink()

    def test_une_demande_fermee_se_garde_le_temps_de_la_preuve(self):
        demande = self._ferme()
        with self.assertRaises(UserError):
            demande.with_user(self.officer).unlink()
        with self.assertRaises(UserError):
            demande.sudo().unlink()
        demande.sudo().write({"closed_on": self.jour - timedelta(days=1094)})
        with self.assertRaises(UserError):
            demande.with_user(self.officer).unlink()
        demande.sudo().write({"closed_on": self.jour - timedelta(days=1096)})
        demande.with_user(self.officer).unlink()
        self.assertFalse(demande.exists())

    def test_le_delai_de_garde_a_un_plancher(self):
        """Un réglage trop court ne descend pas sous un an."""
        self._param("privacy_consent.rights_request_retention_days", "1")
        demande = self._ferme()
        demande.sudo().write({"closed_on": self.jour - timedelta(days=364)})
        with self.assertRaises(UserError):
            demande.with_user(self.officer).unlink()
        demande.sudo().write({"closed_on": self.jour - timedelta(days=366)})
        demande.with_user(self.officer).unlink()
        self.assertFalse(demande.exists())

    def test_seul_le_responsable_supprime(self):
        demande = self._ferme()
        demande.sudo().write({"closed_on": self.jour - timedelta(days=2000)})
        with self.assertRaises(AccessError):
            demande.with_user(self.agent).unlink()

    # --- Accès ---------------------------------------------------------------------------

    def test_ni_portail_ni_public_ni_interne_sans_role(self):
        demande = self.Request.register_request(
            {"request_type": "access", "requester_name": "Personne Essai loi25",
             "external_reference": "REF-SONDE-loi25"}, origin="intake")
        self.assertEqual(demande.external_reference, "REF-SONDE-loi25", "le témoin n'est pas en place")
        public = self.env.ref("base.public_user")
        for compte in (self.portail, public, self.sans_role):
            with self.subTest(compte=compte.login):
                vue = self.Request.with_user(compte)
                with self.assertRaises(AccessError):
                    vue.search([])
                with self.assertRaises(AccessError):
                    vue.browse(demande.id).read(["name"])
                with self.assertRaises(AccessError):
                    vue.create({"request_type": "access", "requester_name": "Intruse"})
                with self.assertRaises(AccessError):
                    vue.register_request({"request_type": "access", "requester_name": "Intruse"})
                # Ni sonder si une référence existe : hors superutilisateur l'entrée unique ne
                # cherche plus, et sans droit elle refuse d'emblée.
                with self.assertRaises(AccessError):
                    vue.register_request({"request_type": "access", "requester_name": "Intruse",
                                          "external_reference": "REF-SONDE-loi25"})
                # Le compte d'abord : sans droit, l'entrée ne dit rien, pas même si l'origine
                # donnée est connue.
                with self.assertRaises(UserError) as refus:
                    vue.register_request({"request_type": "access", "requester_name": "Intruse"},
                                         origin="ailleurs")
                self.assertIsInstance(refus.exception, AccessError,
                                      "l'entrée examine la demande avant le compte")
                with self.assertRaises(AccessError):
                    vue.browse(demande.id).action_generate_export()
                with self.assertRaises(AccessError):
                    vue.browse(demande.id).action_print_response()

    def test_une_autre_societe_ne_voit_rien(self):
        autre = self.env["res.company"].create({"name": "Société B loi25"})
        with mute_logger(JOURNAL):
            ailleurs = self.Request.create({
                "request_type": "access", "requester_name": "Personne de B", "company_id": autre.id})
        self.assertFalse(ailleurs.user_id, "le responsable d'une société ne lit pas l'autre")
        self.assertFalse(self.Request.with_user(self.agent).search([("id", "=", ailleurs.id)]))
        with self.assertRaises(AccessError):
            ailleurs.with_user(self.agent).read(["name"])

    # --- L'entrée unique -------------------------------------------------------------------

    def test_l_entree_unique_ne_pose_que_ce_qui_decrit_la_demande(self):
        valeurs = {"request_type": "rectification", "requester_name": "Formulaire loi25",
                   "external_reference": "REF-loi25-1", "state": "answered",
                   "identity_verified": True, "identity_method": "other",
                   "user_id": self.sans_role.id, "closed_on": self.jour}
        # Sous le compte du système, le seul que l'entrée croit sur l'origine et la référence.
        entree = self.Request
        demande = entree.register_request(valeurs, origin="intake")
        self.assertEqual((demande.state, demande.origin, demande.external_reference),
                         ("received", "intake", "REF-loi25-1"))
        self.assertFalse(demande.identity_verified)
        self.assertFalse(demande.closed_on)
        self.assertEqual(demande.user_id, self.officer)
        self.assertEqual(len(self._activites(demande)), 1)
        # Une seconde livraison du même envoi n'ouvre rien.
        self.assertEqual(entree.register_request(valeurs, origin="intake"), demande)
        self.assertEqual(self.Request.search_count([("external_reference", "=", "REF-loi25-1")]), 1)
        with self.assertRaises(UserError):
            entree.register_request(valeurs, origin="ailleurs")

    def test_nouvelle_demande_depuis_la_fiche_d_un_contact(self):
        action = self.env.ref("privacy_consent.action_new_rights_request_from_partner").with_user(
            self.agent).with_context(active_model="res.partner", active_id=self.personne.id,
                                     active_ids=self.personne.ids).run()
        self.assertEqual(action["res_model"], "privacy.rights.request")
        demande = self.Request.with_user(self.agent).with_context(**action["context"]).create(
            {"request_type": "access"})
        self.assertEqual(demande.partner_id, self.personne)
        self.assertEqual(demande.requester_name, self.personne.name)
        self.assertEqual(demande.requester_email, COURRIEL_PERSONNE)

    def test_les_compteurs_du_tableau_de_bord(self):
        tableau = self.env["privacy.dashboard"].with_user(self.officer)
        avant = tableau._get_rights_stats()
        self._ouvre(received_date=self.jour - timedelta(days=2))
        self._ouvre(received_date=self.jour - timedelta(days=27))
        self._ouvre(received_date=self.jour - timedelta(days=40))
        self._ferme(self._ouvre(received_date=self.jour - timedelta(days=40)))
        apres = tableau._get_rights_stats()
        ecart = {cle: apres[cle] - avant[cle] for cle in avant}
        self.assertEqual(ecart, {"rights_open": 3, "rights_due_soon": 1, "rights_overdue": 1,
                                 "rights_closed_late": 1})
        fiche = tableau.create({})
        self.assertEqual(fiche.rights_overdue, apres["rights_overdue"])
        self.assertEqual(tableau.default_get(["rights_open"])["rights_open"], apres["rights_open"])
        vue = tableau.get_view(self.env.ref("privacy_consent.privacy_dashboard_view_form").id, "form")
        self.assertIn('name="rights_overdue"', vue["arch"])
        self.assertEqual(fiche.action_view_rights_overdue()["res_model"], "privacy.rights.request")


    # --- Cas 8 : l'entrée unique est publique --------------------------

    def test_l_entree_unique_ne_croit_pas_une_agente(self):
        """Une agente forgeait l'origine et la référence : la vraie livraison était avalée."""
        existante = self.Request.register_request(
            {"request_type": "access", "requester_name": "Formulaire loi25",
             "external_reference": "REF-loi25-A"}, origin="intake")
        entree = self.Request.with_user(self.agent)
        nouvelle = entree.register_request(
            {"request_type": "access", "requester_name": "Agente loi25",
             "external_reference": "REF-loi25-A"}, origin="intake")
        self.assertNotEqual(nouvelle, existante,
                            "l'entrée rend à une agente la demande trouvée par sa référence")
        self.assertEqual((nouvelle.origin, nouvelle.external_reference), ("backoffice", False))
        with mute_logger(JOURNAL):
            ailleurs = self.Request.create({
                "request_type": "access", "requester_name": "Personne de B",
                "company_id": self.societe_b.id, "external_reference": "REF-loi25-B"})
        rendue = entree.register_request(
            {"request_type": "access", "requester_name": "Sonde loi25",
             "external_reference": "REF-loi25-B"})
        self.assertNotEqual(rendue, ailleurs)
        self.assertEqual(rendue.company_id, self.company)

    def test_le_doublon_se_cherche_dans_la_societe_de_la_demande(self):
        valeurs = {"request_type": "access", "requester_name": "Formulaire loi25",
                   "external_reference": "REF-loi25-C"}
        with mute_logger(JOURNAL):
            ailleurs = self.Request.register_request(
                dict(valeurs, company_id=self.societe_b.id), origin="intake")
        ici = self.Request.register_request(dict(valeurs, company_id=self.company.id), origin="intake")
        self.assertNotEqual(ici, ailleurs, "la référence d'une autre société a avalé la demande")
        self.assertEqual(ici.company_id, self.company)
        self.assertEqual(self.Request.register_request(
            dict(valeurs, company_id=self.company.id), origin="intake"), ici)

    # --- Lier une fiche qu'on ne peut pas lire ------------------------------------

    def test_lier_une_fiche_illisible_est_refuse(self):
        fiche = self._fiche_illisible()
        self.assertFalse(fiche.with_user(self.agent).has_access("read"), "le témoin n'est pas en place")
        with self.assertRaises(AccessError):
            self._ouvre(partner_id=fiche.id)
        # Glissée par un défaut du contexte, la fiche n'est pas dans les valeurs écrites.
        with self.assertRaises(AccessError):
            self.Request.with_user(self.agent).with_context(default_partner_id=fiche.id).create({
                "request_type": "access", "requester_name": "Requérante loi25",
                "requester_email": "requerante-loi25@example.invalid"})
        demande = self._ouvre()
        with self.assertRaises(AccessError):
            demande.write({"partner_id": fiche.id})
        self.assertFalse(demande.partner_id)
        demande.write({"partner_id": self.personne.id})
        self.assertEqual(demande.partner_id, self.personne)

    # --- Mutant X3 du relecteur : les compteurs sous le compte qui regarde ---------------------

    def test_les_compteurs_se_lisent_sous_le_compte_qui_regarde(self):
        tableau = self.env["privacy.dashboard"].with_user(self.agent)
        avant = tableau._get_rights_stats()
        with mute_logger(JOURNAL):
            self.Request.create({
                "request_type": "access", "requester_name": "Personne de B",
                "company_id": self.societe_b.id, "received_date": self.jour - timedelta(days=40)})
        self.env.flush_all()
        self.assertEqual(tableau._get_rights_stats(), avant,
                         "le tableau de bord compte la demande d'une autre société")
        self._ouvre()
        self.assertEqual(tableau._get_rights_stats()["rights_open"], avant["rights_open"] + 1,
                         "le témoin ne bouge pas : l'essai ne mesure rien")
        with self.assertRaises(AccessError):
            self.env["privacy.dashboard"].with_user(self.sans_role)._get_rights_stats()

    # --- Le filtre « fermées après l'échéance » ----------------------------------

    def test_le_filtre_des_fermees_en_retard_s_ajoute_aux_ouvertes(self):
        """Dans un autre groupe que « Ouvertes » (cochée par défaut), les deux filtres se
        combinent en ET et la liste est vide."""
        from lxml import etree
        arch = etree.fromstring(self.Request.with_user(self.agent).get_view(
            self.env.ref("privacy_consent.privacy_rights_request_view_search").id, "search")["arch"])
        groupe, groupes = [], []
        for noeud in arch:
            if noeud.tag == "separator":
                groupes.append(groupe)
                groupe = []
            elif noeud.tag == "filter":
                groupe.append(noeud.get("name"))
        groupes.append(groupe)
        du_filtre = [g for g in groupes if "late" in g]
        self.assertEqual(len(du_filtre), 1)
        self.assertIn("open", du_filtre[0])
        filtre = arch.xpath("//filter[@name='late']")[0]
        self.assertIn("closed_late", filtre.get("domain"))
        action = self.env.ref("privacy_consent.action_privacy_rights_request")
        self.assertIn("search_default_open", action.context, "le témoin n'est pas en place")


@tagged("post_install", "-at_install", "privacy_consent")
class TestDroitsExport(TransactionCase, DroitsFixture):
    """L'export de portabilité : ce que le registre tient sur UNE personne, et sur elle seule."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._fixture()
        env = cls.env
        Partner = env["res.partner"]
        # Même nom, même adresse, autre fiche : ce qu'une recherche par nom ramènerait.
        cls.homonyme = Partner.create({
            "name": cls.personne.name, "email": COURRIEL_PERSONNE, "city": "Ville-Homonyme-loi25"})
        cls.enfant = Partner.create({
            "name": "Enfant Essai loi25", "is_minor_child": True,
            "legal_guardian_ids": [(6, 0, cls.personne.ids)]})
        cls.representante = Partner.create({"name": "Représentante Essai loi25"})
        cls.autre_societe = env["res.company"].create({"name": "Société B loi25"})
        cls.purpose = env["privacy.purpose"].create({
            "code": "DROITS_loi25", "name": "Finalité d'essai loi25",
            "default_validity_days": 180, "plain_language_summary": "Résumé d'essai."})
        cls.notice = env["privacy.notice"].create({
            "name": "Avis d'essai loi25", "purpose_id": cls.purpose.id, "body_fr": "<p>Avis</p>"})
        cls.c_sien = cls._consent(cls.personne, notes="NOTE-LIBRE-loi25",
                                  withdrawal_reason="MOTIF-LIBRE-loi25")
        cls.c_archive = cls._consent(cls.personne, active=False)
        cls.c_represente = cls._consent(
            cls.personne, given_by_partner_ids=[(6, 0, cls.representante.ids)])
        cls.c_ailleurs = cls._consent(cls.personne, company_id=cls.autre_societe.id)
        cls.c_enfant = cls._consent(cls.enfant)
        cls.c_homonyme = cls._consent(cls.homonyme)
        cls.e_sienne = cls._preuve(cls.c_sien, "portal_public", "203.0.113.7", "UA-DE-LA-PERSONNE")
        cls.e_saisie = cls._preuve(cls.c_sien, "manual", "203.0.113.8", "UA-DU-PERSONNEL")
        cls.e_representee = cls._preuve(cls.c_represente, "portal_public", "203.0.113.9", "UA-REPRESENTANTE")
        cls.e_homonyme = cls._preuve(cls.c_homonyme, "portal_public", "203.0.113.10", "UA-HOMONYME")
        Preference = env["privacy.contact.preference"]
        cls.pref = Preference.create({
            "partner_id": cls.personne.id, "allow_sms": True, "notes": "NOTE-PREF-loi25"})
        Preference.create({"partner_id": cls.homonyme.id, "do_not_contact": True})

    @classmethod
    def _consent(cls, sujet, **plus):
        valeurs = {"subject_partner_id": sujet.id, "purpose_id": cls.purpose.id,
                   "notice_id": cls.notice.id, "status": "granted",
                   "granted_at": fields.Datetime.now() - timedelta(days=10)}
        valeurs.update(plus)
        return cls.env["privacy.consent"].create(valeurs)

    @classmethod
    def _preuve(cls, consent, acces, ip, agent):
        return cls.env["privacy.consent.evidence"].create({
            "consent_id": consent.id, "evidence_type": "consent_granted", "consent_action": "grant",
            "access_type": acces, "ip_address": ip, "user_agent": agent,
            "session_id": "SESSION-%s" % agent, "note": "NOTE-PREUVE-loi25",
            "referer_url": "https://exemple.invalid/consent/1?token=JETON-REFERENT-%s" % agent})

    def _demande(self, **vals):
        demande = self._ouvre(request_type="portability", partner_id=self.personne.id, **vals)
        return self._identifie(demande)

    def test_l_export_exige_une_fiche_et_une_identite_verifiee(self):
        sans_fiche = self._identifie(self._ouvre(request_type="portability"))
        with self.assertRaises(UserError):
            sans_fiche.action_generate_export()
        non_verifiee = self._ouvre(request_type="portability", partner_id=self.personne.id)
        with self.assertRaises(UserError):
            non_verifiee.action_generate_export()
        self.assertFalse(non_verifiee.export_attachment_ids)
        fermee = self._ferme(self._demande())
        with self.assertRaises(UserError):
            fermee.action_generate_export()

    def test_l_export_ne_porte_que_la_personne_visee(self):
        contenu = self._demande()._export_payload()
        attendus = self.c_sien | self.c_archive | self.c_represente
        self.assertEqual(sorted(r["reference"] for r in contenu["consents"]), sorted(attendus.ids),
                         "homonyme, enfant ou autre société dans l'export, ou archive oubliée")
        self.assertEqual(sorted(r["reference"] for r in contenu["evidence"]),
                         sorted((self.e_sienne | self.e_saisie | self.e_representee).ids))
        self.assertEqual(len(contenu["preferences"]), 1)
        self.assertTrue(contenu["preferences"][0]["allow_sms"])
        self.assertFalse(contenu["preferences"][0]["do_not_contact"])
        self.assertEqual(contenu["person"]["email"], COURRIEL_PERSONNE)
        texte = json.dumps(contenu, ensure_ascii=False)
        for etranger in ("Ville-Homonyme-loi25", "Enfant Essai loi25", "Représentante Essai loi25",
                         "UA-HOMONYME", "203.0.113.10", "Société B loi25"):
            self.assertNotIn(etranger, texte)

    def test_l_export_ne_porte_ni_secret_ni_texte_libre(self):
        texte = json.dumps(self._demande()._export_payload(), ensure_ascii=False)
        self.assertTrue(self.c_sien.access_token and self.e_sienne.evidence_hash,
                        "les témoins sont vides : l'essai ne mesure rien")
        for secret in (self.c_sien.access_token, self.e_sienne.evidence_hash, "SESSION-UA",
                       "JETON-REFERENT", "NOTE-LIBRE-loi25", "MOTIF-LIBRE-loi25",
                       "NOTE-PREUVE-loi25", "NOTE-PREF-loi25"):
            self.assertNotIn(secret, texte)

    def test_l_adresse_ip_ne_sort_que_si_la_session_etait_celle_de_la_personne(self):
        preuves = {r["reference"]: r for r in self._demande()._export_payload()["evidence"]}
        self.assertEqual(preuves[self.e_sienne.id]["ip_address"], "203.0.113.7")
        self.assertEqual(preuves[self.e_sienne.id]["user_agent"], "UA-DE-LA-PERSONNE")
        for autre in (self.e_saisie, self.e_representee):
            with self.subTest(preuve=autre.access_type):
                self.assertIsNone(preuves[autre.id]["ip_address"])
                self.assertIsNone(preuves[autre.id]["user_agent"])

    def test_le_crochet_des_ponts_est_controle_au_retour(self):
        demande = self._demande()
        mauvais = (
            {"person": [{"a": 1}]},                       # nom réservé
            {"pont": {"a": 1}},                           # pas une liste
            {"pont": ({"a": 1},)},                        # pas une liste non plus
            {"pont": ["ligne"]},                          # pas des lignes
            {"pont": [{"a": {"imbrique": 1}}]},           # pas un scalaire
            {"pont": [{"a": self.homonyme}]},             # un enregistrement entier
        )
        for retour in mauvais:
            with self.subTest(retour=str(retour)[:30]), \
                    patch.object(Modele, "_rights_export_sections", lambda self, partner, r=retour: r), \
                    self.assertRaises(ValidationError):
                demande._export_payload()
        vus = []

        def pont(self, partner):
            vus.append(partner)
            return {"pont_essai": [{"cle": "VALEUR-DU-PONT", "quand": fields.Date.today()}]}

        with patch.object(Modele, "_rights_export_sections", pont):
            demande.action_generate_export()
        self.assertEqual(vus, [self.personne], "le pont reçoit la fiche visée, et elle seule")
        fichiers = {a.name.rsplit(".", 1)[-1]: a.raw.decode("utf-8-sig")
                    for a in demande.export_attachment_ids}
        self.assertIn("VALEUR-DU-PONT", fichiers["json"])
        self.assertIn("VALEUR-DU-PONT", fichiers["csv"])

    def test_le_csv_ne_s_execute_pas_dans_un_tableur(self):
        self.personne.write({"name": "=cmd|' /C calc'!A0", "city": "@SUM(1+1)"})
        demande = self._demande()
        demande.action_generate_export()
        brut = demande.export_attachment_ids.filtered(lambda a: a.name.endswith(".csv")).raw
        lignes = list(csv.reader(io.StringIO(brut.decode("utf-8-sig"))))
        self.assertEqual(lignes[0], ["section", "record", "field", "value"])
        valeurs = {(l[0], l[2]): l[3] for l in lignes[1:]}
        self.assertEqual(valeurs[("person", "name")], "'=cmd|' /C calc'!A0")
        self.assertEqual(valeurs[("person", "city")], "'@SUM(1+1)")

    def test_les_fichiers_les_empreintes_et_le_retrait(self):
        demande = self._demande()
        self.assertTrue(demande.action_generate_export())
        pieces = demande.export_attachment_ids
        self.assertEqual(sorted(a.name.rsplit(".", 1)[-1] for a in pieces), ["csv", "json"])
        self.assertEqual(set(pieces.mapped("res_model")), {"privacy.rights.request"})
        self.assertEqual(set(pieces.mapped("res_id")), {demande.id})
        for piece in pieces:
            self.assertIn("%s  %s" % (hashlib.sha256(piece.raw).hexdigest(), piece.name),
                          demande.export_digest)
        contenu = json.loads(pieces.filtered(lambda a: a.name.endswith(".json")).raw)
        self.assertEqual(contenu["request"]["reference"], demande.name)
        self.assertEqual(len(contenu["consents"]), 3)
        # Refaire l'export remplace les fichiers, il ne les empile pas.
        demande.action_generate_export()
        self.assertEqual(len(demande.export_attachment_ids), 2)
        self.assertFalse(pieces.exists())
        empreintes = demande.export_digest
        self.assertEqual(demande.export_generated_by_id, self.agent)
        self.assertTrue(demande.export_summary, "le relevé de l'export n'est pas gardé")
        self.assertEqual(demande.export_summary.splitlines()[1:],
                         ["consents: 3", "evidence: 3", "preferences: 1"])
        self.assertRegex(demande.export_summary.splitlines()[0], r"^person: 1 \(\d+ fields\)$")
        self.assertNotIn(COURRIEL_PERSONNE, demande.export_summary, "le relevé porte du contenu")
        demande.action_remove_export_files()
        self.assertFalse(demande.export_attachment_ids)
        self.assertEqual(demande.export_digest, empreintes, "les empreintes partent avec les fichiers")

    def test_le_retrait_ne_supprime_que_les_fichiers_de_la_demande(self):
        """La relation ne sert pas à faire supprimer la pièce d'un autre dossier."""
        demande = self._demande()
        etrangere = self.env["ir.attachment"].create({
            "name": "piece-d-un-autre-dossier.txt", "raw": b"x",
            "res_model": "res.partner", "res_id": self.homonyme.id})
        demande.sudo().write({"export_attachment_ids": [(4, etrangere.id)]})
        # Sous le superutilisateur : aucun droit d'accès ne retient la suppression à la place
        # du filtre que l'essai mesure.
        demande.sudo().action_remove_export_files()
        self.assertTrue(etrangere.exists())
        self.assertFalse(demande.export_attachment_ids - etrangere)

    def test_l_inventaire_suit_la_fiche_pas_le_nom(self):
        demande = self._demande()
        with self.assertRaises(AccessError) as refus:
            demande.with_context(lang="en_US").action_holdings_inventory()
        # Refusé d'emblée, avant tout décompte : le champ réservé refuserait aussi, mais après.
        self.assertIn("requires the Privacy Manager role", str(refus.exception))
        responsable = demande.with_user(self.officer)
        responsable.action_holdings_inventory()
        inventaire = dict(ligne.rsplit(" : ", 1) for ligne in responsable.holdings_inventory.splitlines())
        ligne = [v for k, v in inventaire.items() if "(privacy.consent)" in k]
        # Quatre consentements pointent vers la fiche comme sujet (l'autre société comprise,
        # c'est un décompte du système entier) ; celui de l'homonyme n'en est pas.
        self.assertEqual(ligne, ["4"])
        self.assertNotIn("Ville-Homonyme-loi25", responsable.holdings_inventory)
        # Constats 16 et v08 : ce décompte de tout le système ne se lit que par qui peut le produire.
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            demande.read(["holdings_inventory"])
        self.assertNotIn("holdings_inventory", self.Request.with_user(self.agent).fields_get())
        # Fermée, la demande ne refait plus son inventaire.
        self._ferme(demande)
        with self.assertRaises(UserError):
            responsable.action_holdings_inventory()

    def test_produire_l_export_n_envoie_rien(self):
        demande = self._demande()
        self.env.flush_all()
        avant = self._compte_sortants()
        demande.action_generate_export()
        demande.action_remove_export_files()
        self.env.flush_all()
        self.assertEqual(self._compte_sortants(), avant)

    def _compte_sortants(self):
        return tuple(self.env[modele].sudo().search_count([])
                     for modele in ("mail.mail", "mail.notification", "mail.message.schedule"))


    # --- Cas 2 : l'export d'une fiche illisible -------------------------

    def test_l_export_refuse_une_fiche_que_l_usager_ne_lit_pas(self):
        """L'export lisait la fiche en superutilisateur : l'agente y lisait nom et adresse."""
        fiche = self._fiche_illisible()
        # Liée par le système : à l'agente, le lien lui-même est refusé (essai des gardes).
        demande = self.Request.create({
            "request_type": "portability", "partner_id": fiche.id,
            "requester_name": "Requérante loi25", "identity_verified": True,
            "identity_method": "other"})
        vue = demande.with_user(self.agent)
        self.assertTrue(vue.has_access("write"), "le témoin n'est pas en place")
        self.assertFalse(fiche.with_user(self.agent).has_access("read"), "le témoin n'est pas en place")
        with self.assertRaises(AccessError):
            vue.action_generate_export()
        self.assertFalse(demande.export_attachment_ids)
        self.assertFalse(demande.export_digest)

    # --- Les fichiers ne survivent pas à la fermeture ------------------------------

    def test_fermer_retire_les_fichiers_et_garde_leur_trace(self):
        Piece = self.env["ir.attachment"].sudo()

        def avec_export():
            demande = self._demande()
            demande.action_generate_export()
            return demande

        def pieces(demande):
            return Piece.search([("res_model", "=", "privacy.rights.request"),
                                 ("res_id", "=", demande.id)])

        repondue = avec_export()
        empreintes, quand = repondue.export_digest, repondue.export_generated_on
        self.assertEqual(len(pieces(repondue)), 2, "le témoin n'est pas en place")
        repondue.write({"response_form": "email"})
        repondue.action_answer()
        self.assertFalse(pieces(repondue), "la copie complète reste sur une demande fermée")
        self.assertFalse(repondue.export_attachment_ids)
        self.assertEqual((repondue.export_digest, repondue.export_generated_on,
                          repondue.export_generated_by_id), (empreintes, quand, self.agent))
        self.assertIn("consents: 3", repondue.export_summary)
        self.assertTrue(repondue.export_with_response)
        self.assertIn("Export files removed at closing", self._fil(repondue))
        refusee = avec_export()
        refusee.write({"refusal_reason": "Motif", "refusal_legal_provision": "Disposition",
                       "refusal_recourse": "Recours", "response_form": "mail"})
        refusee.action_refuse()
        fermee = self._ferme(avec_export())
        for demande in (refusee, fermee):
            with self.subTest(etat=demande.state):
                self.assertFalse(pieces(demande))
                self.assertTrue(demande.export_digest)
                self.assertFalse(demande.export_with_response)

    # --- Mutants X1 et X2 du relecteur, cas 11 ---------------------------------------------

    def test_les_preferences_d_une_autre_societe_restent_dehors(self):
        self.env["privacy.contact.preference"].create({
            "partner_id": self.personne.id, "company_id": self.autre_societe.id,
            "do_not_contact": True})
        preferences = self._demande()._export_payload()["preferences"]
        self.assertEqual(len(preferences), 1)
        self.assertFalse(preferences[0]["do_not_contact"])

    def test_le_csv_neutralise_toutes_les_colonnes_et_garde_un_telephone_lisible(self):
        cellule = self.Request._csv_cell
        for dangereuse in ("=1+1", "@SUM(1)", "+1+1", "-2+3", "+cmd|' /C calc'!A0",
                           "-12 rue Essai", "\tx", "\rx", "  =1+1", " +1+cmd|x",
                           "+1 514 555 0100 =HYPERLINK(1)"):
            with self.subTest(cellule=dangereuse):
                self.assertEqual(cellule(dangereuse), "'" + dangereuse)
        for lisible in ("+1 514 555 0100", "+1 (514) 555-0100", "-12", "514 555-0100", "Texte",
                        "", "a=b", "1+1"):
            with self.subTest(cellule=lisible):
                self.assertEqual(cellule(lisible), lisible)
        self.assertEqual(cellule(None), "")
        self.personne.write({"phone": "+1 514 555 0100", "street": "-12 rue Essai"})
        self.assertTrue(self.personne.phone.startswith("+"), "le témoin n'est pas en place")
        demande = self._demande()

        def pont(self, partner):
            return {"=pont": [{"reference": "=1+1", "+champ": "valeur", "@x": "=2+2"}]}

        with patch.object(Modele, "_rights_export_sections", pont):
            fichiers = demande._export_files(demande._export_payload())
        lignes = list(csv.reader(io.StringIO(fichiers[1][2].decode("utf-8-sig"))))
        self.assertEqual([ligne for ligne in lignes if "pont" in ligne[0]], [
            ["'=pont", "'=1+1", "reference", "'=1+1"],
            ["'=pont", "'=1+1", "'+champ", "valeur"],
            ["'=pont", "'=1+1", "'@x", "'=2+2"]])
        personne = {ligne[2]: ligne[3] for ligne in lignes if ligne[0] == "person"}
        self.assertEqual(personne["phone"], self.personne.phone, "le téléphone sort abîmé")
        self.assertEqual(personne["street"], "'-12 rue Essai")

    def test_la_session_d_une_personne_mineure_ne_lui_est_pas_attribuee(self):
        """Sans tuteur inscrit, l'adresse IP et le navigateur du parent sortaient comme ceux
        de l'enfant."""
        mineure = self.env["res.partner"].create({"name": "Mineure Essai loi25", "is_minor_child": True})
        consent = self._consent(mineure)
        self.assertTrue(consent.is_minor and not consent.given_by_partner_ids,
                        "le témoin n'est pas en place")
        preuve = self._preuve(consent, "email_link", "203.0.113.77", "UA-DU-PARENT")
        demande = self._identifie(self._ouvre(
            request_type="access", partner_id=mineure.id, requester_name="Parent Essai loi25",
            requester_capacity="parental_authority"))
        lignes = {ligne["reference"]: ligne for ligne in demande._export_payload()["evidence"]}
        self.assertIsNone(lignes[preuve.id]["ip_address"])
        self.assertIsNone(lignes[preuve.id]["user_agent"])

    def test_l_organisation_n_est_nommee_que_si_c_est_une_societe(self):
        Fiche = self.env["res.partner"]
        parent = Fiche.create({"name": "Parent Particulier loi25", "is_company": False})
        proche = Fiche.create({"name": "Proche loi25", "parent_id": parent.id, "type": "contact"})
        employeur = Fiche.create({"name": "Employeur loi25", "is_company": True})
        employee = Fiche.create({"name": "Employée loi25", "parent_id": employeur.id, "type": "contact"})

        def organisation(fiche):
            demande = self._identifie(self._ouvre(request_type="access", partner_id=fiche.id))
            return demande._export_payload()["person"]["organization"]

        self.assertIsNone(organisation(proche), "une fiche parente qui n'est pas une société est nommée")
        self.assertEqual(organisation(employee), "Employeur loi25")


@tagged("post_install", "-at_install", "privacy_consent")
class TestDroitsDocument(TransactionCase, DroitsFixture):
    """La réponse écrite et le refus motivé : un document, deux langues, aucun envoi."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._fixture()
        cls.env["ir.module.module"]._load_module_terms(["privacy_consent"], ["fr_CA"], overwrite=True)

    def _rendu(self, demande, compte=None):
        """Le document rendu sous l'agente (ou le compte donné), jamais en superutilisateur."""
        html, _genre = self.env["ir.actions.report"].with_user(
            compte or self.agent)._render_qweb_html(
                "privacy_consent.report_rights_response", demande.ids)
        return html.decode()

    def _repondue(self, **vals):
        demande = self._identifie(self._ouvre(partner_id=self.personne.id, **vals))
        demande.write({"response_form": "email", "response_note": "CE-QUI-A-ETE-FAIT-loi25"})
        demande.action_answer()
        return demande

    def test_la_reponse_se_lit_dans_les_deux_langues(self):
        francais = self._rendu(self._repondue(response_lang="fr_CA"))
        anglais = self._rendu(self._repondue(response_lang="en_US"))
        self.assertIn("Nous accueillons votre demande.", francais)
        self.assertIn("comme l'exige l'article 32 de la Loi", francais.replace("&#39;", "'"))
        self.assertIn("We grant your request.", anglais)
        self.assertIn("as section 32 of the Act requires", anglais)
        # Le témoin qui compte : un catalogue vide laisserait l'anglais au lecteur français.
        self.assertNotIn("We grant your request.", francais)
        self.assertNotIn("Response to your request", francais)
        for rendu in (francais, anglais):
            self.assertIn("CE-QUI-A-ETE-FAIT-loi25", rendu)

    def test_le_document_sort_en_pdf(self):
        from odoo.addons.base.models.ir_actions_report import wkhtmltopdf_state
        if wkhtmltopdf_state != "ok":
            self.skipTest("wkhtmltopdf absent : la conversion en PDF n'est pas mesurable ici")
        demande = self._repondue(response_lang="fr_CA")
        # Les feuilles de style se chargeraient à l'adresse publique de la base : on pointe
        # le convertisseur vers une adresse locale fermée, rien ne sort de la machine.
        self._param("report.url", "http://127.0.0.1:9")
        with mute_logger("odoo.addons.base.models.ir_actions_report"):
            pdf, genre = self.env["ir.actions.report"].with_user(self.officer).with_context(
                force_report_rendering=True)._render_qweb_pdf(
                    "privacy_consent.report_rights_response", demande.ids)
        self.assertEqual(genre, "pdf")
        self.assertTrue(pdf.startswith(b"%PDF"), "le document ne sort pas en PDF")
        self.assertGreater(len(pdf), 3000)

    def test_sans_langue_choisie_la_langue_de_la_personne(self):
        demande = self._repondue()
        self.assertEqual(demande._response_language(), "fr_CA")
        self.personne.lang = "en_US"
        self.assertEqual(demande._response_language(), "en_US")

    def test_le_refus_porte_motifs_disposition_et_recours(self):
        demande = self._ouvre(partner_id=self.personne.id, response_lang="fr_CA")
        demande.write({"refusal_reason": "MOTIF-loi25", "refusal_legal_provision": "DISPOSITION-loi25",
                       "refusal_recourse": "RECOURS-ET-DELAI-loi25", "response_form": "mail"})
        demande.action_refuse()
        rendu = self._rendu(demande).replace("&#39;", "'")
        for mention in ("MOTIF-loi25", "DISPOSITION-loi25", "RECOURS-ET-DELAI-loi25",
                        "Nous ne pouvons pas accueillir votre demande.",
                        "Sur demande, nous vous aiderons à comprendre ce refus."):
            self.assertIn(mention, rendu)
        self.assertNotIn("Nous accueillons votre demande.", rendu)

    def test_une_reponse_accordee_ne_montre_pas_un_refus_laisse_en_brouillon(self):
        demande = self._identifie(self._ouvre(partner_id=self.personne.id, response_lang="fr_CA"))
        demande.write({"refusal_reason": "MOTIF-ABANDONNE-loi25", "response_form": "email"})
        demande.action_answer()
        self.assertNotIn("MOTIF-ABANDONNE-loi25", self._rendu(demande))

    def test_le_libelle_est_un_projet_tant_qu_il_n_est_pas_valide(self):
        demande = self._repondue(response_lang="en_US")
        self.assertIn("has not been validated", self._rendu(demande))
        self._param("privacy_consent.rights_response_wording_validated", "1")
        self.assertNotIn("has not been validated", self._rendu(demande))

    def test_une_demande_encore_ouverte_s_imprime_en_brouillon(self):
        demande = self._ouvre(response_lang="en_US")
        self.assertIn("this request is not closed yet", self._rendu(demande))
        self.assertNotIn("this request is not closed yet",
                         self._rendu(self._repondue(response_lang="en_US")))

    def test_les_libelles_du_formulaire_sont_en_francais(self):
        vue = self.Request.with_context(lang="fr_CA")
        etats = dict(vue._fields["state"]._description_selection(vue.env))
        genres = dict(vue._fields["request_type"]._description_selection(vue.env))
        self.assertEqual(etats["identity_verified"], "Identité vérifiée")
        self.assertEqual(genres["dissemination"], "Cessation de diffusion ou désindexation")
        self.assertEqual(vue._fields["response_deadline"]._description_string(vue.env),
                         "Échéance de réponse")
        anglais = self.Request.with_context(lang="en_US")
        self.assertEqual(dict(anglais._fields["state"]._description_selection(anglais.env))[
            "identity_verified"], "Identity verified")

    def test_une_erreur_se_lit_dans_la_langue_de_la_personne_qui_agit(self):
        demande = self._ouvre()
        with self.assertRaises(UserError) as francais:
            demande.with_context(lang="fr_CA").action_start()
        with self.assertRaises(UserError) as anglais:
            demande.with_context(lang="en_US").action_start()
        self.assertIn("L'identité", str(francais.exception))
        self.assertIn("The identity", str(anglais.exception))

    def test_rien_ne_part_vers_la_personne_du_debut_a_la_fin(self):
        """Ni courriel, ni notification, ni envoi différé, ni abonnement : des activités internes."""
        Mail = self.env["mail.mail"].sudo()
        Notif = self.env["mail.notification"].sudo()
        Differe = self.env["mail.message.schedule"].sudo()
        self.env.flush_all()
        avant = (Mail.search([]).ids, Notif.search([]).ids, Differe.search([]).ids)
        demande = self._ouvre(partner_id=self.personne.id, received_date=self.jour - timedelta(days=25))
        self._passe()
        self._identifie(demande)
        demande.action_start()
        demande.action_generate_export()
        demande.write({"response_form": "email", "response_note": "Copie remise."})
        action = demande.action_print_response()
        self._rendu(demande)
        demande.action_answer()
        retard = self._ouvre(partner_id=self.personne.id, received_date=self.jour - timedelta(days=40))
        self._passe()
        # Une base avec mail_post_defer diffère les notifications : on joue ce qui attend, et
        # seulement ce que l'essai a fait naître (la base du banc a ses propres envois en file).
        Differe.search([("id", "not in", avant[2])])._send_notifications()
        self.env.flush_all()
        courriels = Mail.search([("id", "not in", avant[0])])
        notifications = Notif.search([("id", "not in", avant[1])])
        # Témoin : la mesure est vivante, le responsable a bien été avisé de son activité.
        self.assertIn(self.officer.partner_id, notifications.res_partner_id,
                      "aucune notification interne : l'essai ne mesure rien")
        internes = (self.officer | self.agent).partner_id
        self.assertFalse(notifications.res_partner_id - internes)
        self.assertFalse(courriels.recipient_ids - internes)
        for courriel in courriels:
            self.assertNotIn(COURRIEL_PERSONNE, (courriel.email_to or "") + (courriel.email_cc or ""))
        self.assertNotIn(self.personne, (demande | retard).sudo().message_partner_ids)
        self.assertEqual(action["type"], "ir.actions.report")


    # --- Le document sous de vrais comptes ---------------------------------

    def test_le_document_se_rend_sous_la_personne_responsable(self):
        demande = self._repondue(response_lang="en_US")
        self.assertIn("CE-QUI-A-ETE-FAIT-loi25", self._rendu(demande, self.officer))
        self.assertEqual(demande.with_user(self.officer).action_print_response()["type"],
                         "ir.actions.report")

    def test_le_document_refuse_une_fiche_que_le_compte_ne_lit_pas(self):
        """La fiche est au cache de la transaction, comme après un export."""
        from odoo.addons.base.models.ir_qweb import QWebException
        fiche = self._fiche_illisible()
        demande = self.Request.create({
            "request_type": "access", "partner_id": fiche.id,
            "requester_name": "Requérante loi25", "response_lang": "en_US"})
        self.assertTrue(demande.with_user(self.agent).has_access("read"), "le témoin n'est pas en place")
        with self.assertRaises(AccessError):
            demande.with_user(self.agent).action_print_response()
        # À froid, l'ORM refuse de lui-même la lecture de la fiche. Le contrôle du gabarit est la
        # seule barrière quand la fiche est déjà au cache de la transaction : un rendu au nom du
        # système l'y met, comme le ferait un calcul fait plus tôt dans la même requête.
        self.assertIn("Requérante loi25", self._rendu(demande, compte=self.env.ref("base.user_root")))
        with mute_logger("odoo.addons.base.models.ir_qweb"), self.assertRaises(QWebException) as refus:
            self._rendu(demande)
        self.assertIsInstance(refus.exception.__cause__ or refus.exception.__context__, AccessError)

    # --- Cas 10 ----------------------------------------------------------------------------

    def test_la_phrase_de_l_export_ne_sort_que_pour_une_reponse_avec_ses_fichiers(self):
        phrase = "communicated with this response"

        def ouverte(export):
            demande = self._identifie(self._ouvre(
                request_type="portability", partner_id=self.personne.id, response_lang="en_US"))
            if export:
                demande.action_generate_export()
            return demande

        avec = ouverte(True)
        self.assertNotIn(phrase, self._rendu(avec), "le brouillon d'une demande ouverte l'annonce")
        avec.write({"response_form": "email"})
        avec.action_answer()
        self.assertIn(phrase, self._rendu(avec), "le témoin ne sort pas : l'essai ne mesure rien")
        sans = ouverte(False)
        sans.write({"response_form": "email"})
        sans.action_answer()
        self.assertNotIn(phrase, self._rendu(sans))
        retires = ouverte(True)
        retires.action_remove_export_files()
        retires.write({"response_form": "email"})
        retires.action_answer()
        self.assertNotIn(phrase, self._rendu(retires), "fichiers retirés avant de répondre")
        fermee = self._ferme(ouverte(True))
        rendu = self._rendu(fermee)
        self.assertIn("closed without a response", rendu)
        self.assertNotIn(phrase, rendu, "une fermeture sans réponse dit communiquer des fichiers")
        refusee = ouverte(True)
        refusee.write({"refusal_reason": "Motif", "refusal_legal_provision": "Disposition",
                       "refusal_recourse": "Recours", "response_form": "mail"})
        refusee.action_refuse()
        self.assertNotIn(phrase, self._rendu(refusee))

    def test_une_plainte_repondue_ne_dit_pas_accueillir_la_demande(self):
        plainte = self._ouvre(request_type="complaint", partner_id=self.personne.id,
                              response_lang="en_US")
        plainte.action_start()
        plainte.write({"response_form": "email"})
        plainte.action_answer()
        rendu = self._rendu(plainte)
        self.assertNotIn("We grant your request.", rendu)
        self.assertIn("We have examined your complaint.", rendu)
        self.assertNotIn("section 32", rendu)

    # --- B. Textes : une lecture se dit lecture ------------------------------------------------

    def test_la_suppression_est_dite_lecture_de_l_organisation(self):
        suppression = self._rendu(self._repondue(request_type="erasure", response_lang="en_US"))
        acces = self._rendu(self._repondue(response_lang="en_US"))
        self.assertIn("This is how we read the Act.", suppression)
        self.assertNotIn("as section 32 of the Act requires", suppression)
        self.assertNotIn("This is how we read the Act.", acces)
        anglais = self.Request.with_user(self.agent).with_context(lang="en_US")
        aide = anglais.fields_get(["request_type"], ["help"])["request_type"]["help"]
        self.assertIn("a reading chosen by the organization, not the wording of the Act", aide)
        formulaire = anglais.get_view(
            self.env.ref("privacy_consent.privacy_rights_request_view_form").id, "form")["arch"]
        self.assertIn("a reading chosen by the organization, not the wording of the Act", formulaire)
        # Le piège du cas 3 se lit avant d'y tomber.
        self.assertIn("select the person concerned before verifying the identity", formulaire)

    # --- C. Un texte neuf se lit en français ---------------------------------------------------

    def test_un_texte_neuf_de_la_relecture_se_lit_en_francais(self):
        """La classe active fr_CA et charge le catalogue du module : sauté seulement si la
        langue ne peut pas l'être."""
        if not self.env["res.lang"]._lang_get("fr_CA"):
            self.skipTest("fr_CA inactif : aucun texte français à lire")
        vue = self.Request.with_context(lang="fr_CA")
        self.assertEqual(vue._fields["closed_late"]._description_string(vue.env),
                         "Fermée après l'échéance")
        plainte = self._ouvre(request_type="complaint", partner_id=self.personne.id,
                              response_lang="fr_CA")
        plainte.action_start()
        plainte.write({"response_form": "email"})
        plainte.action_answer()
        self.assertIn("Nous avons examiné votre plainte.", self._rendu(plainte))
        demande = self._ouvre(received_date=self.jour - timedelta(days=9))
        with self.assertRaises(UserError) as refus:
            demande.with_context(lang="fr_CA").write({"received_date": self.jour})
        self.assertIn("avec un motif, parce qu'elle donne plus de temps", str(refus.exception))


@tagged("post_install", "-at_install", "privacy_consent")
class TestDroitsEntree(HttpCase, DroitsFixture):
    """La route d'entrée des formulaires : éteinte par défaut, bornée une fois allumée."""

    JETON = "jeton-d-essai-loi25-" + "x" * 24
    URL = "/privacy/rights/intake"
    MUETS = ("odoo.http", "odoo.sql_db", "werkzeug", "odoo.models", "odoo.service.model",
             "odoo.addons.privacy_consent.controllers.rights_intake",
             "odoo.addons.base.models.ir_http", "odoo.addons.http_routing.models.ir_http",
             "odoo.addons.website.models.ir_http")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._fixture()

    def _poste(self, charge, jeton=None, brut=None):
        entetes = {"Content-Type": "application/json"}
        if jeton:
            entetes[TOKEN_HEADER] = jeton
        return self.url_open(self.URL, data=brut if brut is not None else json.dumps(charge),
                             headers=entetes)

    def _allume(self):
        self._param("privacy_consent.rights_intake_enabled", "1")
        self._param("privacy_consent.rights_intake_token", self.JETON)

    def _recues(self):
        self.env.invalidate_all()
        return self.Request.search([("origin", "=", "intake")])

    CHARGE = {"request_type": "access", "requester_name": "Personne Essai loi25",
              "requester_email": COURRIEL_PERSONNE, "description": "Je veux une copie.",
              "external_reference": "ENVOI-loi25-1"}

    def test_la_route_est_eteinte_par_defaut(self):
        self.assertFalse(self.env["ir.config_parameter"].sudo().get_param(
            "privacy_consent.rights_intake_enabled"), "le module allume la route à l'installation")
        self.assertEqual(self._poste(self.CHARGE, self.JETON).status_code, 404)
        self.assertFalse(self._recues())

    def test_allumee_sans_vrai_secret_elle_reste_fermee(self):
        self._param("privacy_consent.rights_intake_enabled", "1")
        self.assertEqual(self._poste(self.CHARGE, "").status_code, 404)
        self._param("privacy_consent.rights_intake_token", "court")
        self.assertEqual(self._poste(self.CHARGE, "court").status_code, 404)
        self.assertFalse(self._recues())

    def test_un_secret_seul_n_allume_pas_la_route(self):
        self._param("privacy_consent.rights_intake_token", self.JETON)
        self.assertEqual(self._poste(self.CHARGE, self.JETON).status_code, 404)
        self.assertFalse(self._recues())

    def test_sans_le_bon_jeton_rien_n_entre(self):
        self._allume()
        with mute_logger("odoo.addons.privacy_consent.controllers.rights_intake"):
            self.assertEqual(self._poste(self.CHARGE).status_code, 403)
            self.assertEqual(self._poste(self.CHARGE, self.JETON[:-1] + "y").status_code, 403)
        self.assertFalse(self._recues())

    def test_avec_le_bon_jeton_la_demande_entre_sans_etre_liee_a_une_fiche(self):
        self._allume()
        charge = dict(self.CHARGE, partner_id=self.personne.id, state="answered",
                      identity_verified=True, user_id=self.sans_role.id, company_id=999999)
        reponse = self._poste(charge, self.JETON)
        self.assertEqual(reponse.status_code, 201)
        demande = self._recues()
        self.assertEqual(len(demande), 1)
        self.assertEqual(reponse.json(), {"status": "ok", "reference": demande.name})
        self.assertFalse(demande.partner_id, "une adresse tapée dans un formulaire ne prouve rien")
        self.assertEqual((demande.state, demande.channel, demande.origin),
                         ("received", "form", "intake"))
        self.assertFalse(demande.identity_verified)
        self.assertEqual(demande.requester_email, COURRIEL_PERSONNE)
        self.assertEqual(demande.response_deadline, demande.received_date + timedelta(days=30))
        self.assertEqual(demande.user_id, self.officer)
        self.assertEqual(self._activites(demande).user_id, self.officer)

    def test_une_seconde_livraison_n_ouvre_rien(self):
        self._allume()
        premiere = self._poste(self.CHARGE, self.JETON)
        seconde = self._poste(self.CHARGE, self.JETON)
        self.assertEqual((premiere.status_code, seconde.status_code), (201, 200))
        self.assertEqual(premiere.json()["reference"], seconde.json()["reference"])
        self.assertEqual(len(self._recues()), 1)

    def test_le_plafond_horaire(self):
        self._allume()
        self._param("privacy_consent.rights_intake_hourly_cap", "2")
        codes = []
        with mute_logger("odoo.addons.privacy_consent.controllers.rights_intake"):
            for rang in range(4):
                codes.append(self._poste(
                    dict(self.CHARGE, external_reference="ENVOI-loi25-P%s" % rang), self.JETON).status_code)
        self.assertEqual(codes, [201, 201, 429, 429])
        self.assertEqual(len(self._recues()), 2)

    def test_ce_qui_est_mal_forme_est_refuse(self):
        self._allume()
        refus = (
            (dict(self.CHARGE, request_type="tout"), None, 400),
            (dict(self.CHARGE, requester_name=""), None, 400),
            (dict(self.CHARGE, requester_name="x" * 201), None, 400),
            (dict(self.CHARGE, description={"imbrique": 1}), None, 400),
            (None, "pas du JSON", 400),
            (None, json.dumps(["liste"]), 400),
            (None, json.dumps(dict(self.CHARGE, description="x" * 20000)), 413),
        )
        for charge, brut, attendu in refus:
            with self.subTest(attendu=attendu, brut=(brut or "")[:12], charge=str(charge)[:40]):
                self.assertEqual(self._poste(charge, self.JETON, brut=brut).status_code, attendu)
        self.assertFalse(self._recues())

    # --- Cas 4 : le jour de la réception par la route ------------------

    def test_la_route_date_la_reception_au_fuseau_de_la_societe(self):
        """À 22 h 30 à Montréal le 25 (le 26 pour le serveur), l'échéance est le 24 janvier."""
        self._allume()
        self.company.partner_id.tz = "America/Toronto"
        # Le fuseau du robot, sous lequel la route écrit, n'est celui de personne.
        self.env.ref("base.user_root").tz = "Pacific/Auckland"
        with freeze_time("2026-12-26 03:30:00"):
            reponse = self._poste(self.CHARGE, self.JETON)
        self.assertEqual(reponse.status_code, 201)
        demande = self._recues()
        self.assertEqual(demande.company_id, self.company, "le témoin n'est pas en place")
        self.assertEqual(str(demande.received_date), "2026-12-25")
        self.assertEqual(str(demande.response_deadline), "2027-01-24")

    # --- Cas 12 ----------------------------------------------------------------------------

    def test_un_type_inattendu_rend_400_jamais_500(self):
        self._allume()
        base = {"request_type": "access", "requester_name": "Personne Essai loi25"}
        cas = (
            ("type en liste", dict(base, request_type=["access"]), None),
            ("type en objet", dict(base, request_type={"a": 1}), None),
            ("qualité en liste", dict(base, requester_capacity=["self"]), None),
            ("courriel entier", dict(base, requester_email=12), None),
            ("octet nul", dict(base, requester_name="a\u0000b"), None),
            ("octet nul dans la description", dict(base, description="a\u0000b"), None),
            ("substitut isolé", None, '{"request_type": "access", "requester_name": "a\\ud800b"}'),
            ("saut de ligne dans un nom", dict(base, requester_name="a\nb"), None),
        )
        with mute_logger(*self.MUETS):
            for nom, charge, brut in cas:
                with self.subTest(cas=nom):
                    self.assertEqual(self._poste(charge, self.JETON, brut=brut).status_code, 400)
        self.assertFalse(self._recues())
        # Témoin : une description sur deux lignes est une demande bien formée.
        self.assertEqual(self._poste(dict(base, description="ligne 1\nligne 2"),
                                     self.JETON).status_code, 201)

    def test_un_corps_trop_gros_est_refuse_avant_d_etre_lu(self):
        """Route ÉTEINTE et sans jeton : le corps était lu et découpé avant le 404. Avec la
        borne posée sur la route, le serveur le refuse avant toute lecture."""
        with mute_logger(*self.MUETS):
            reponse = self.opener.post(self.base_url() + self.URL, timeout=30,
                                       data={"champ": "y" * 20000})
        self.assertEqual(reponse.status_code, 413)
        self.assertFalse(self._recues())

    def test_un_corps_sans_longueur_annoncee_est_refuse(self):
        self._allume()

        def morceaux():
            yield b'{"request_type": "access", "requester_name": "'
            yield b"x" * 100
            yield b'"}'

        with mute_logger(*self.MUETS):
            reponse = self.opener.post(
                self.base_url() + self.URL, timeout=30, data=morceaux(),
                headers={"Content-Type": "application/json", TOKEN_HEADER: self.JETON})
        self.assertEqual(reponse.status_code, 413)
        self.assertFalse(self._recues())

    def test_un_plafond_a_zero_ne_laisse_rien_entrer(self):
        """Décision : 0 veut dire zéro. Avant, 0 retombait sur le défaut de 20 à l'heure."""
        self._allume()
        self._param("privacy_consent.rights_intake_hourly_cap", "0")
        with mute_logger(*self.MUETS):
            self.assertEqual(self._poste(self.CHARGE, self.JETON).status_code, 429)
        self.assertFalse(self._recues())
        # Une valeur qui n'est pas un plafond retombe sur le défaut.
        self._param("privacy_consent.rights_intake_hourly_cap", "-3")
        self.assertEqual(self._poste(self.CHARGE, self.JETON).status_code, 201)

    # --- Cas 8 -----------------------------------------------------------------------------

    def test_une_agente_ne_reserve_pas_la_reference_d_un_envoi(self):
        reservee = self.Request.with_user(self.agent).register_request(
            {"request_type": "complaint", "requester_name": "Réservation loi25",
             "external_reference": self.CHARGE["external_reference"]}, origin="intake")
        self.assertEqual((reservee.origin, reservee.external_reference), ("backoffice", False))
        self._allume()
        reponse = self._poste(self.CHARGE, self.JETON)
        self.assertEqual(reponse.status_code, 201, "la vraie livraison est avalée comme un doublon")
        vraie = self._recues()
        self.assertEqual(len(vraie), 1)
        self.assertNotEqual(vraie, reservee)
        self.assertEqual(vraie.requester_email, COURRIEL_PERSONNE)

    def test_la_reference_d_une_autre_societe_n_avale_pas_l_envoi(self):
        with mute_logger(JOURNAL):
            ailleurs = self.Request.create({
                "request_type": "access", "requester_name": "Personne de B",
                "company_id": self.societe_b.id, "origin": "intake",
                "external_reference": self.CHARGE["external_reference"]})
        self._allume()
        reponse = self._poste(self.CHARGE, self.JETON)
        self.assertEqual(reponse.status_code, 201, "la référence d'une autre société a servi de doublon")
        self.assertNotEqual(reponse.json()["reference"], ailleurs.name)
        ici = self._recues().filtered(lambda d: d.company_id == self.company)
        self.assertEqual(len(ici), 1)
        self.assertEqual(ici.requester_email, COURRIEL_PERSONNE)

    def test_ce_que_le_registre_refuse_rend_400(self):
        self._allume()

        def refus(self, values, origin="backoffice"):
            raise ValidationError("refus du registre (artificiel)")

        with patch.object(Modele, "register_request", refus), mute_logger(*self.MUETS):
            reponse = self._poste(self.CHARGE, self.JETON)
        self.assertEqual(reponse.status_code, 400)
        # La réponse de la route, pas la page d'erreur d'Odoo : celle-ci rendrait aussi 400,
        # avec le texte du registre dedans.
        self.assertNotIn("artificiel", reponse.text)
        self.assertEqual(reponse.json(), {"status": "error", "message": "Invalid request"})
        self.assertFalse(self._recues())
