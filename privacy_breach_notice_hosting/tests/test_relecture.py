"""Cas limites du pont hébergement, tenus par des essais.

* UNE entrée du registre par événement : ni par un `create` direct, ni par le bouton
  cliqué depuis une autre société, ni par une écriture qui contournerait l'ORM ;
* une personne refusée à « Résoudre » ne supprime pas l'événement à la place ;
* l'entrée née d'un événement sans date de résolution porte une mesure « prévue », qui
  ne suffit pas à la clore ;
* la personne se reconnaît à SA session : celle d'un autre compte n'en fait pas une.

Chaque refus a son témoin positif. Les essais créent leurs propres fiches (préfixe `zz-`,
adresses en `@example.invalid`), en sévérité basse.
"""
import datetime
from types import SimpleNamespace

import psycopg2

from odoo import http
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_registre_et_cloture import EvenementCase

INDEX = "privacy_incident_security_event_uniq"


class RelecturePontCase(EvenementCase):

    def _refuse(self, geste, *fragments):
        """Refusé par la garde, lisiblement : ni les droits, ni une erreur de la base."""
        try:
            with mute_logger("odoo.sql_db"), self.env.cr.savepoint():
                geste()
        except AccessError as erreur:
            self.fail("refus de droits, pas de la garde : %s" % erreur)
        except UserError as erreur:
            message = str(erreur.args[0])
            for fragment in fragments:
                self.assertIn(fragment, message)
            return message
        except Exception as erreur:  # noqa: BLE001 - toute autre erreur est un échec de l'essai
            self.fail("refus illisible (%s) : %s" % (type(erreur).__name__, erreur))
        self.fail("le geste a passé : aucune garde ne l'a refusé")

    def _permis(self, geste, quoi):
        """Le témoin positif : le geste passe. Un refus fait ÉCHOUER l'essai par une assertion."""
        try:
            return geste()
        except UserError as erreur:
            self.fail("%s : refusé (%s)" % (quoi, erreur.args[0]))

    def _entrees(self, event):
        return self.env["privacy.incident"].sudo().with_context(active_test=False).search(
            [("security_event_id", "=", event.id)])

    def _index_pose(self):
        self.env.cr.execute("SELECT indexdef FROM pg_indexes WHERE indexname = %s", (INDEX,))
        return [row[0] for row in self.env.cr.fetchall()]


@tagged("post_install", "-at_install", "registre_incidents")
class TestUneEntreeParEvenement(RelecturePontCase):

    def test_un_create_direct_ne_fait_pas_une_seconde_entree(self):
        """Un `create` direct ne fait pas une seconde entrée."""
        event = self._evenement()
        event.action_log_to_register()
        Incident = self.env["privacy.incident"].with_user(self.manager).with_context(lang="fr_CA")
        self._refuse(lambda: Incident.create({"title": "zz-seconde entrée", "security_event_id": event.id}),
                     "a déjà son entrée", "une seule fois")
        # Ni en rattachant après coup une entrée qui existe.
        libre = Incident.create({"title": "zz-entrée libre"})
        self._refuse(lambda: libre.write({"security_event_id": event.id}), "a déjà son entrée")
        self.assertEqual(len(self._entrees(event)), 1)
        # Témoin positif : un autre événement, lui, prend cette entrée.
        autre = self._evenement(name="zz-autre événement essai")
        self._permis(lambda: libre.write({"security_event_id": autre.id}), "rattacher à un événement libre")
        self.assertEqual(self._entrees(autre), libre)

    def test_une_entree_archivee_compte_encore(self):
        event = self._evenement()
        entree = self.env["privacy.incident"].browse(event.action_log_to_register()["res_id"])
        # Archivée par SQL : la garde de conservation refuse de l'archiver par l'ORM.
        entree.flush_recordset()
        self.env.cr.execute("UPDATE privacy_incident SET active = false WHERE id = %s", (entree.id,))
        entree.invalidate_recordset()
        ouverte = self._permis(event.action_log_to_register, "ouvrir l'entrée archivée")
        self.assertEqual(ouverte["res_id"], entree.id, "le bouton ouvre l'entrée archivée")
        Incident = self.env["privacy.incident"].with_user(self.manager).with_context(lang="fr_CA")
        self._refuse(lambda: Incident.create({"title": "zz-seconde entrée", "security_event_id": event.id}),
                     "a déjà son entrée")

    def test_le_bouton_clique_depuis_une_autre_societe_ne_cree_pas_une_seconde_entree(self):
        """La règle de société cachait l'entrée existante, et le bouton en créait une autre."""
        autre = self.env["res.company"].create({"name": "zz-autre société essai"})
        event = self._evenement()
        premiere = event.action_log_to_register()["res_id"]
        ailleurs = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "zz-gestionnaire autre société essai", "login": "zz-autre-societe-essai@example.invalid",
            "email": "zz-autre-societe-essai@example.invalid", "lang": "fr_CA",
            "company_id": autre.id, "company_ids": [(6, 0, [autre.id])],
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("privacy_consent.group_privacy_manager").id,
                                  self.env.ref("hosting_management.group_hosting_manager").id])]})
        Event = self.env["hosting.security.event"].with_user(ailleurs).with_context(lang="fr_CA")
        if not Event.browse(event.id).has_access("read"):
            self.skipTest("cet événement n'est pas lisible d'une autre société dans cette base")
        self.assertFalse(self.env["privacy.incident"].with_user(ailleurs).browse(premiere).has_access("read"),
                         "l'entrée de la première société n'est pas lisible de la seconde : c'est le cas mesuré")
        message = self._refuse(Event.browse(event.id).action_log_to_register,
                               "a déjà son entrée", "que vous ne pouvez pas lire", "une seule fois")
        self.assertNotIn(self.env["privacy.incident"].browse(premiere).name, message,
                         "le refus ne montre rien de l'entrée de l'autre société")
        # Sans le bouton non plus : la règle de société ne cache pas l'entrée à la garde.
        self._refuse(lambda: self.env["privacy.incident"].with_user(ailleurs).with_context(lang="fr_CA").create(
            {"title": "zz-seconde entrée d'une autre société", "security_event_id": event.id}), "a déjà son entrée")
        self.assertEqual(self._entrees(event).ids, [premiere])

    def test_la_base_refuse_une_seconde_entree_meme_hors_de_l_orm(self):
        index = self._index_pose()
        self.assertEqual(len(index), 1, "l'index unique partiel est posé")
        self.assertIn("UNIQUE", index[0])
        self.assertIn("security_event_id IS NOT NULL", index[0])
        event = self._evenement()
        entree = self.env["privacy.incident"].browse(event.action_log_to_register()["res_id"])
        libre = self.env["privacy.incident"].with_user(self.manager).create({"title": "zz-entrée libre"})
        (entree | libre).flush_recordset()
        with self.assertRaises(psycopg2.IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            self.env.cr.execute("UPDATE privacy_incident SET security_event_id = %s WHERE id = %s",
                                (event.id, libre.id))
        # Témoin positif : plusieurs entrées SANS événement ne se gênent pas (index partiel).
        encore = self.env["privacy.incident"].with_user(self.manager).create({"title": "zz-autre entrée libre"})
        encore.flush_recordset()
        self.assertFalse((libre | encore).mapped("security_event_id"))

    def test_la_montee_pose_l_index_et_se_rejoue(self):
        Incident = self.env["privacy.incident"]
        self.env.cr.execute("DROP INDEX IF EXISTS %s" % INDEX)
        self.assertFalse(self._index_pose())
        Incident.init()
        index = self._index_pose()
        self.assertEqual(len(index), 1, "`init` pose l'index")
        self.assertIn("UNIQUE", index[0], "un index qui ne serait pas unique ne refuserait rien")
        self.assertIn("security_event_id IS NOT NULL", index[0], "partiel : les entrées sans événement sont libres")
        Incident.init()  # rejouée : sans effet, sans erreur
        self.assertEqual(self._index_pose(), index)

    def test_la_montee_ne_pose_pas_l_index_sur_une_table_qui_porte_un_doublon_et_le_dit(self):
        Incident = self.env["privacy.incident"]
        event = self._evenement()
        entree = Incident.browse(event.action_log_to_register()["res_id"])
        libre = Incident.with_user(self.manager).create({"title": "zz-doublon d'avant"})
        (entree | libre).flush_recordset()
        self.env.cr.execute("DROP INDEX IF EXISTS %s" % INDEX)
        # L'état d'une base d'avant : deux entrées pour le même événement.
        self.env.cr.execute("UPDATE privacy_incident SET security_event_id = %s WHERE id = %s", (event.id, libre.id))
        journal = "odoo.addons.privacy_breach_notice_hosting.models.hosting_security_event"
        with self.assertLogs(journal, level="WARNING") as capture:
            Incident.init()  # ne lève pas
        self.assertFalse(self._index_pose(), "l'index n'est pas posé sur une table qui porte un doublon")
        self.assertTrue(any("PAS" in ligne and str(event.id) in ligne for ligne in capture.output), capture.output)
        # Le refus à la création tient pendant ce temps.
        self._refuse(lambda: Incident.with_user(self.manager).with_context(lang="fr_CA").create(
            {"title": "zz-troisième", "security_event_id": event.id}), "a déjà son entrée")


@tagged("post_install", "-at_install", "registre_incidents")
class TestSupprimerSansQualifier(RelecturePontCase):

    def test_une_personne_ne_supprime_pas_un_evenement_a_evaluer(self):
        """Refusée à « Résoudre », la personne supprimait l'événement à la place."""
        event = self._evenement()
        self._a_l_ecran()
        self._refus(event.action_resolve)
        message = self._refuse(event.unlink, "ne peut pas être supprimé", "À évaluer", "Vie privée")
        self.assertNotIn("cannot be deleted", message)
        self.assertTrue(event.exists())
        # Un lot qui en compte un seul « à évaluer » est refusé en entier.
        qualifie = self._evenement(name="zz-événement qualifié")
        qualifie.write({"privacy_assessment": "no", "privacy_rationale": "zz-aucun renseignement de client"})
        self._refuse((qualifie | event).unlink, "À évaluer")
        self.assertEqual(len((qualifie | event).exists()), 2)
        # Témoin positif : qualifié, l'événement se supprime.
        self._permis(qualifie.unlink, "supprimer un événement qualifié")
        self.assertFalse(qualifie.exists())

    def test_une_automatisation_supprime_encore(self):
        """La garde vise la personne à l'écran, comme à la fermeture."""
        event = self._evenement()
        self.assertFalse(self.env["hosting.security.event"]._privacy_actor_is_a_person())
        self._permis(event.unlink, "une automatisation supprime un événement à évaluer")
        self.assertFalse(event.exists())


@tagged("post_install", "-at_install", "registre_incidents")
class TestLaPersonneASaSession(RelecturePontCase):
    """La personne se reconnaît à SA session (`session_uid == env.uid`) : le VRAI jugement, pas un double."""

    def _juge(self, session_uid, events):
        """Le jugement rendu pendant une requête HTTP dont la session est celle de ce compte.

        La requête n'est posée que le temps de cet appel : rien d'autre ne la lit.
        """
        http._request_stack.push(SimpleNamespace(session=SimpleNamespace(uid=session_uid)))
        try:
            return events._privacy_actor_is_a_person()
        finally:
            http._request_stack.pop()

    def test_la_session_d_un_autre_compte_n_est_pas_la_personne(self):
        Event = self.env["hosting.security.event"]
        gestionnaire, autre = Event.with_user(self.manager), Event.with_user(self.reader)
        en_sudo = gestionnaire.sudo()
        self.assertFalse(gestionnaire._privacy_actor_is_a_person(), "sans requête : personne à l'écran")
        # Témoin positif : sa propre session.
        self.assertTrue(self._juge(self.manager.id, gestionnaire))
        # La session de la gestionnaire, mais un autre compte agit (un traitement lancé pendant
        # sa requête, sous un autre compte) : ce n'est pas elle qui agit.
        self.assertFalse(self._juge(self.manager.id, autre))
        self.assertFalse(self._juge(self.manager.id, Event), "ni le compte système")
        self.assertFalse(self._juge(self.manager.id, en_sudo), "ni le mode sudo")
        self.assertFalse(self._juge(None, gestionnaire), "ni une requête sans session ouverte")


@tagged("post_install", "-at_install", "registre_incidents")
class TestMesurePrevueDuPont(RelecturePontCase):

    def test_l_entree_nee_sans_date_de_resolution_ne_se_clot_pas_sur_sa_mesure_prevue(self):
        """La mesure « prévue » de l'entrée consignée est juste, mais ne suffit pas à clore."""
        event = self._evenement(resolution="<p>zz-mot de passe changé</p>")
        self.assertFalse(event.resolved_date)
        entree = self.env["privacy.incident"].with_user(self.manager).with_context(lang="fr_CA").browse(
            event.action_log_to_register()["res_id"])
        self.assertEqual(entree.measure_ids.mapped("state"), ["planned"])
        entree.write({
            "pi_description": "zz-renseignements visés", "occurrence_date": datetime.date(2026, 11, 2),
            "subject_count": 3, "serious_harm_risk": "no", "risk_rationale": "zz-motifs de la conclusion"})
        self.assertRegex(entree.register_gaps, r"^(mesures prises \(8°\) : aucune des mesures consignées n'est faite"
                                                 r"|measures taken \(8°\): none of the measures recorded is done)$")
        self._refuse(entree.action_close, "mesures prises (8°)", "n'est faite")
        self.assertNotEqual(entree.state, "closed")
        # Témoin positif : la mesure faite, l'entrée se clôt.
        entree.measure_ids.write({"state": "done", "date_done": datetime.date(2026, 11, 4)})
        entree.action_close()
        self.assertEqual(entree.state, "closed")
