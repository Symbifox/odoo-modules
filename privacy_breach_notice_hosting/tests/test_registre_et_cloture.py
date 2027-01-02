"""Un événement de sécurité se consigne au registre, et ne se ferme pas sans qualification.

Deux familles :

* « Consigner au registre » : UNE entrée du registre des incidents, liée, préremplie des
  faits de l'événement et de rien d'autre ;
* fermer (résoudre, classer faux positif) un événement encore « à évaluer » : refusé à une
  personne à l'écran ; une automatisation passe, et UNE activité demande la qualification.

La détection de la personne se mesure sur le vrai chemin dans `TestFermerParLeNavigateur`
(session de navigateur contre XML-RPC). Ailleurs, elle est posée par l'essai.

Les essais créent leurs propres fiches (préfixe `zz-`, adresses en `@example.invalid`), en
sévérité basse : la création d'un événement de sévérité haute pousse une alerte externe.
"""
import datetime
import json
import xmlrpc.client
from unittest.mock import patch

import psycopg2

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger
from odoo.tools.safe_eval import safe_eval

from odoo.addons.privacy_breach_notice.tests.common import BreachNoticeCase

MOT_DE_PASSE = "Zz-essai-essai-Incidents!42"


class EvenementCase(BreachNoticeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(
            ["privacy_breach_notice_hosting", "privacy_breach_notice", "privacy_incident"], ["fr_CA"],
            overwrite=True)
        cls.manager.write({
            "lang": "fr_CA",
            "groups_id": [(4, cls.env.ref("hosting_management.group_hosting_manager").id)]})
        # La personne que la société désigne : c'est à elle que la qualification se demande.
        # Posé ici pour ne rien devoir aux comptes de la base.
        cls.env.company.partner_id.privacy_officer_partner_id = cls.manager.partner_id
        cls.Event = cls.env["hosting.security.event"].with_user(cls.manager).with_context(lang="fr_CA")
        # `raise_if_not_found=False` : sur le code d'AVANT (la preuve rouge) le type n'existe
        # pas, et chaque essai doit alors échouer sur sa propre assertion.
        cls.type_demande = cls.env.ref(
            "privacy_breach_notice_hosting.mail_activity_type_privacy_assessment", raise_if_not_found=False)
        cls.personne = cls.env["res.partner"].create({
            "name": "zz-particulier essai", "is_company": False, "email": "zz-general@example.invalid",
            "privacy_officer_email": "zz-designee@example.invalid"})

    def _evenement(self, **vals):
        base = {"name": "zz-événement essai", "event_type": "credential_leak", "severity": "low",
                "event_date": "2026-11-03 15:00:00",
                "description": "<p>zz-description de l'essai</p>"}
        base.update(vals)
        return self.Event.create(base)

    def _demandes(self, event):
        if not self.type_demande:
            return self.env["mail.activity"]
        return self.env["mail.activity"].sudo().search([
            ("res_model", "=", "hosting.security.event"), ("res_id", "in", event.ids),
            ("activity_type_id", "=", self.type_demande.id)])

    def _compteurs_d_envoi(self):
        """Ce qui partirait : courriels, notifications ET envois différés (mail_post_defer)."""
        return tuple(self.env[m].sudo().with_context(active_test=False).search_count([])
                     for m in ("mail.mail", "mail.notification", "mail.message.schedule"))

    def _a_l_ecran(self):
        """La suite de l'essai agit comme une personne dans sa session de navigateur."""
        # `create=True` : même raison, la méthode n'existe pas sur le code d'avant.
        poseur = patch.object(type(self.env["hosting.security.event"]), "_privacy_actor_is_a_person",
                              lambda self: True, create=True)
        poseur.start()
        self.addCleanup(poseur.stop)

    def _refus(self, geste):
        erreur = self.assertUserErrorNotAccess(geste)
        message = str(erreur.args[0])
        self.assertIn("À évaluer", message)
        self.assertIn("Vie privée", message)
        return message


@tagged("post_install", "-at_install", "registre_incidents")
class TestConsignerAuRegistre(EvenementCase):

    def test_consigner_cree_une_entree_liee_preremplie_des_faits_seulement(self):
        event = self._evenement(resolution="<p>zz-mot de passe changé</p>")
        action = event.action_log_to_register()
        self.assertEqual(action["res_model"], "privacy.incident")
        entree = self.env["privacy.incident"].browse(action["res_id"])
        self.assertEqual(entree.security_event_id, event, "l'entrée est liée à l'événement")
        self.assertEqual(event.privacy_incident_ids, entree)
        self.assertEqual(event.privacy_incident_count, 1)
        # Les faits que l'événement porte.
        self.assertEqual(entree.title, "zz-événement essai")
        self.assertEqual(entree.awareness_date, datetime.date(2026, 11, 3))
        self.assertIn("zz-description de l'essai", entree.circumstances)
        self.assertEqual(entree.measure_ids.mapped("description"), ["zz-mot de passe changé"])
        self.assertEqual(entree.state, "draft")
        self.assertFalse(entree.partner_id, "le registre de la société elle-même")
        self.assertEqual(entree.company_id, self.env.company)
        # Rien de ce qui est un jugement n'est deviné.
        self.assertFalse(entree.incident_type)
        self.assertFalse(entree.pi_description)
        self.assertFalse(entree.occurrence_date)
        self.assertFalse(entree.subject_count)
        self.assertEqual(entree.serious_harm_risk, "undetermined")
        self.assertFalse(entree.risk_rationale)
        self.assertFalse(entree.register_complete, "l'entrée reste à compléter par une personne")

    def test_cliquer_deux_fois_ne_cree_qu_une_entree(self):
        event = self._evenement()
        premiere = event.action_log_to_register()["res_id"]
        try:
            seconde = event.action_log_to_register()["res_id"]
        except UserError as erreur:  # la garde « une entrée par événement » aurait parlé : une création de plus
            self.fail("le second clic a voulu créer une entrée de plus : %s" % erreur)
        self.assertEqual(premiere, seconde)
        self.assertEqual(self.env["privacy.incident"].with_context(active_test=False).search_count(
            [("security_event_id", "=", event.id)]), 1)

    def test_consigner_passe_par_les_droits_de_la_personne(self):
        """Sans le rôle Vie privée, pas d'entrée au registre : le bouton n'élève aucun droit."""
        hebergeur = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "zz-hébergeur essai", "login": "zz-hebergeur-essai@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("hosting_management.group_hosting_manager").id])]})
        event = self._evenement()
        with self.assertRaises(AccessError):
            event.with_user(hebergeur).action_log_to_register()
        self.assertFalse(self.env["privacy.incident"].with_context(active_test=False).search_count(
            [("security_event_id", "=", event.id)]))

    def test_consigner_n_envoie_rien(self):
        event = self._evenement()
        self.env.flush_all()
        avant = self._compteurs_d_envoi()
        event.action_log_to_register()
        self.env.flush_all()
        self.assertEqual(self._compteurs_d_envoi(), avant)

    def test_supprimer_l_evenement_n_emporte_pas_l_entree_du_registre(self):
        """🔴 Une suppression en cascade passerait sous la garde de conservation du registre."""
        event = self._evenement()
        entree = self.env["privacy.incident"].browse(event.action_log_to_register()["res_id"])
        self.env.flush_all()
        with self.assertRaises(psycopg2.IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            event.sudo().unlink()
            self.env.flush_all()
        self.assertTrue(entree.exists())
        self.assertTrue(event.exists())

    def test_les_clients_proposes_comptent_un_particulier(self):
        domaine = safe_eval(self.env["hosting.security.event"]._fields["privacy_partner_ids"].domain)
        offerts = self.env["res.partner"].search(
            domaine + [("id", "in", (self.org | self.personne | self.rprp).ids)])
        self.assertEqual(offerts, self.org | self.personne, "un client, jamais un contact rattaché")
        gabarit = self.env["hosting.service"].search([], limit=1)
        if not gabarit:
            self.skipTest("aucun service d'hébergement de référence dans cette base")
        service = gabarit.copy({"name": "zz-service essai", "partner_id": self.personne.id})
        event = self._evenement(service_ids=[(6, 0, service.ids)])
        self.assertIn(self.personne, event._privacy_default_partners(),
                      "un particulier hébergé en son propre nom est un client touché comme un autre")

    def test_preparer_l_avis_d_un_particulier(self):
        event = self._evenement()
        event.write({"privacy_assessment": "yes", "privacy_rationale": "zz-motif",
                     "privacy_partner_ids": [(6, 0, self.personne.ids)]})
        event.action_prepare_privacy_notices()
        avis = event.privacy_notice_ids
        self.assertEqual(len(avis), 1)
        self.assertEqual(avis.responsible_id, self.personne)
        self.assertEqual(avis.officer_partner_id, self.personne, "il est son propre destinataire")
        self.assertEqual(avis.officer_email, "zz-designee@example.invalid",
                         "l'adresse désignée, jamais le courriel général")
        self.assertEqual(avis.state, "draft", "rien ne part sans qu'une personne le signe")


@tagged("post_install", "-at_install", "registre_incidents")
class TestFermerSansQualifier(EvenementCase):

    # --- une personne à l'écran ---------------------------------------
    def test_une_personne_ne_resout_pas_un_evenement_a_evaluer(self):
        event = self._evenement()
        self.env.flush_all()
        avant = self._compteurs_d_envoi()
        self._a_l_ecran()
        self._refus(event.action_resolve)
        self.assertEqual(event.state, "open")
        self.assertFalse(self._demandes(event), "un refus ne demande rien à personne")
        self.env.flush_all()
        self.assertEqual(self._compteurs_d_envoi(), avant)

    def test_une_personne_ne_classe_pas_faux_positif_un_evenement_a_evaluer(self):
        event = self._evenement()
        self._a_l_ecran()
        self._refus(event.action_false_positive)
        self.assertEqual(event.state, "open")

    def test_ecrire_l_etat_est_refuse_aussi(self):
        event = self._evenement()
        self._a_l_ecran()
        self._refus(lambda: event.write({"state": "resolved"}))
        self._refus(lambda: event.write({"state": "false_positive", "privacy_assessment": "pending"}))
        self.assertEqual(event.state, "open")

    def test_une_personne_resout_un_evenement_qualifie(self):
        event = self._evenement()
        autre = self._evenement(name="zz-événement essai bis")
        self._a_l_ecran()
        event.write({"privacy_assessment": "no", "privacy_rationale": "zz-ne lit que notre agenda"})
        event.action_resolve()
        self.assertEqual(event.state, "resolved")
        # La même écriture peut qualifier et fermer.
        try:
            autre.write({"state": "false_positive", "privacy_assessment": "no",
                         "privacy_rationale": "zz-fausse alerte"})
        except UserError:
            self.fail("la même écriture qualifie et ferme : elle ne doit pas être refusée")
        self.assertEqual(autre.state, "false_positive")
        self.assertFalse(self._demandes(event | autre))

    def test_une_personne_ne_cree_pas_un_evenement_deja_ferme_sans_qualification(self):
        self._a_l_ecran()
        self._refus(lambda: self._evenement(name="zz-né fermé", state="resolved"))
        self._refus(lambda: self.Event.with_context(default_state="false_positive").create(
            {"name": "zz-né fermé", "event_type": "credential_leak", "severity": "low"}))
        self.assertFalse(self.env["hosting.security.event"].search_count([("name", "=", "zz-né fermé")]))
        qualifie = self._evenement(name="zz-né fermé qualifié", state="resolved",
                                   privacy_assessment="no", privacy_rationale="zz-motif")
        self.assertEqual(qualifie.state, "resolved")

    def test_une_personne_ne_retire_pas_la_qualification_d_un_evenement_ferme(self):
        event = self._evenement()
        event.write({"privacy_assessment": "no", "privacy_rationale": "zz-motif"})
        event.action_resolve()
        self._a_l_ecran()
        self._refus(lambda: event.write({"privacy_assessment": "pending"}))
        self.assertEqual(event.privacy_assessment, "no")

    # --- une automatisation -------------------------------------------
    def test_une_automatisation_passe_et_une_activite_demande_la_qualification(self):
        event = self._evenement()
        self.env.flush_all()
        avant = self._compteurs_d_envoi()
        # Hors requête HTTP et sous un AUTRE compte que la personne désignée (ici le
        # superutilisateur, comme une tâche planifiée) : sans cela, aucune notification
        # d'attribution ne partirait de toute façon et l'essai ne mesurerait rien.
        self.env["hosting.security.event"].browse(event.id).action_resolve()
        event.invalidate_recordset()
        self.assertEqual(event.state, "resolved", "la résolution automatique n'est pas bloquée")
        demande = self._demandes(event)
        self.assertEqual(len(demande), 1)
        self.assertEqual(demande.user_id, self.manager, "à la personne que la société désigne")
        self.assertIn("renseignements d'un client", demande.summary, "dans la langue de cette personne")
        self.env.flush_all()
        self.assertEqual(self._compteurs_d_envoi(), avant,
                         "ni courriel, ni notification, ni envoi différé : l'activité seulement")
        note = self.env["mail.message"].sudo().search(
            [("model", "=", "hosting.security.event"), ("res_id", "=", event.id),
             "|", ("body", "ilike", "À évaluer"), ("body", "ilike", "To assess")])
        self.assertTrue(note, "le fil garde la trace de la fermeture sans qualification")

    def test_une_seule_activite_pas_une_par_passe(self):
        event = self._evenement()
        event.action_resolve()
        event.action_reopen()
        event.action_false_positive()
        event.action_reopen()
        event.write({"state": "resolved"})
        self.assertEqual(len(self._demandes(event)), 1)

    def test_un_evenement_cree_deja_ferme_par_un_script_passe_avec_sa_demande(self):
        """Le geste des scripts de session : `create` avec `state = resolved`."""
        event = self._evenement(state="resolved")
        self.assertEqual(event.state, "resolved")
        self.assertEqual(len(self._demandes(event)), 1)

    def test_sans_personne_pour_qualifier_l_automatisation_passe_quand_meme(self):
        event = self._evenement()
        Model = type(self.env["hosting.security.event"])
        self.patch(Model, "_privacy_assessment_responsible", lambda self: self.env["res.users"])
        event.action_resolve()
        self.assertEqual(event.state, "resolved")
        self.assertFalse(self._demandes(event))
        note = self.env["mail.message"].sudo().search(
            [("model", "=", "hosting.security.event"), ("res_id", "=", event.id),
             "|", ("body", "ilike", "aucune activité"), ("body", "ilike", "no activity")])
        self.assertTrue(note, "le fil dit qu'aucune activité n'a pu être posée")

    def test_une_panne_de_l_activite_ne_fait_pas_echouer_l_automatisation(self):
        event = self._evenement()

        def panne(self, *args, **kwargs):
            raise RuntimeError("zz-panne provoquée par l'essai")

        self.patch(type(self.env["hosting.security.event"]), "activity_schedule", panne)
        with mute_logger("odoo.addons.privacy_breach_notice_hosting.models.hosting_security_event"):
            try:
                event.action_resolve()
            except RuntimeError:
                self.fail("une panne de l'activité a fait échouer la résolution automatique")
        self.assertEqual(event.state, "resolved")

    def test_la_demande_va_a_quelqu_un_qui_peut_qualifier(self):
        """La personne désignée ne peut pas modifier l'événement : la demande va au suivant."""
        # `reader` : rôle Vie privée, aucun rôle d'hébergement.
        self.env.company.partner_id.privacy_officer_partner_id = self.reader.partner_id
        event = self._evenement()
        event.action_resolve()
        demande = self._demandes(event)
        if demande:
            self.assertNotEqual(demande.user_id, self.reader)
            self.assertTrue(event.with_user(demande.user_id).has_access("write"),
                            "une activité sur une fiche qu'on ne peut pas qualifier ne sert à rien")
        else:
            self.fail("le gestionnaire de l'essai tient le rôle Vie privée et l'hébergement : "
                      "la demande devait lui revenir, à lui ou à un autre compte qui peut qualifier")

    def test_la_qualification_retire_la_demande(self):
        event = self._evenement()
        event.action_resolve()
        self.assertEqual(len(self._demandes(event)), 1)
        self.env.flush_all()
        avant = self._compteurs_d_envoi()
        event.write({"privacy_assessment": "no", "privacy_rationale": "zz-ne touche aucun client"})
        self.assertFalse(self._demandes(event), "qualifié : la demande n'a plus d'objet")
        self.env.flush_all()
        self.assertEqual(self._compteurs_d_envoi(), avant)

    def test_l_historique_ferme_sans_qualification_n_est_pas_touche(self):
        """Les événements fermés avant cette garde : y écrire autre chose ne déclenche rien."""
        event = self._evenement(state="resolved")
        self._demandes(event).unlink()  # l'état d'avant : fermé, à évaluer, aucune demande
        self._a_l_ecran()
        try:
            event.write({"name": "zz-événement essai renommé"})
            event.write({"state": "resolved"})  # réécrire le même état n'est pas un passage
        except UserError:
            self.fail("un événement déjà fermé avant la garde a été bloqué")
        self.assertEqual(event.state, "resolved")
        self.assertFalse(self._demandes(event))


@tagged("post_install", "-at_install", "registre_incidents")
class TestFermerParLeNavigateur(HttpCase, EvenementCase):
    """Le vrai chemin : qui est « une personne à l'écran », et qui ne l'est pas."""

    def _bouton(self, event, methode):
        reponse = self.url_open(
            "/web/dataset/call_button/hosting.security.event/" + methode,
            data=json.dumps({"jsonrpc": "2.0", "method": "call", "params": {
                "model": "hosting.security.event", "method": methode, "args": [[event.id]],
                "kwargs": {"context": {"lang": "fr_CA"}}}}),
            headers={"Content-Type": "application/json"})
        event.invalidate_recordset()
        return reponse.json()

    def test_la_session_du_navigateur_est_refusee_et_l_api_passe(self):
        self.manager.sudo().write({"password": MOT_DE_PASSE})
        event = self._evenement()
        # 1. Une personne dans sa session : le bouton « Résoudre » est refusé.
        self.authenticate(self.manager.login, MOT_DE_PASSE)
        reponse = self._bouton(event, "action_resolve")
        self.assertIn("error", reponse, reponse)
        self.assertEqual(reponse["error"]["data"]["name"], "odoo.exceptions.UserError")
        self.assertIn("À évaluer", reponse["error"]["data"]["message"])
        self.assertEqual(event.state, "open")
        self.assertFalse(self._demandes(event))
        reponse = self._bouton(event, "action_false_positive")
        self.assertEqual(reponse["error"]["data"]["name"], "odoo.exceptions.UserError")
        self.assertEqual(event.state, "open")
        # 2. Le même compte par XML-RPC, comme un script : la résolution passe, une activité.
        self.logout()
        try:
            ok = self.xmlrpc_object.execute_kw(
                self.env.cr.dbname, self.manager.id, MOT_DE_PASSE,
                "hosting.security.event", "write", [[event.id], {"state": "resolved"}])
        except xmlrpc.client.Fault as faute:
            self.fail("un script par XML-RPC a été refusé comme une personne : %s" % faute.faultString[-300:])
        self.assertTrue(ok)
        event.invalidate_recordset()
        self.assertEqual(event.state, "resolved")
        self.assertEqual(len(self._demandes(event)), 1)

    def test_une_personne_qualifie_puis_resout_dans_sa_session(self):
        self.manager.sudo().write({"password": MOT_DE_PASSE})
        event = self._evenement()
        event.write({"privacy_assessment": "no", "privacy_rationale": "zz-ne touche aucun client"})
        self.authenticate(self.manager.login, MOT_DE_PASSE)
        reponse = self._bouton(event, "action_resolve")
        self.assertNotIn("error", reponse, reponse)
        self.assertEqual(event.state, "resolved")
