"""Une tâche bloquée par une autre, des deux côtés de la fédération.

« En attente » d'Odoo n'est pas un état qu'on choisit : Odoo le pose quand une
tâche dont celle-ci dépend est ouverte, et le retire quand elle se ferme, sans
écrire la tâche bloquée. L'essai reprend le montage de `test_federation` :
`peer_b` partage, `peer_a` reçoit.
"""
import importlib.util
import json
import pathlib

from odoo.tests import tagged

from . import test_federation as base

ATTENTE = "04_waiting_normal"


@tagged("post_install", "-at_install", "federation")
class TestFederationBlocage(base.TestFederation):

    def setUp(self):
        super().setUp()
        self.project.allow_task_dependencies = True
        self.Task = self.env["project.task"]
        self.attente_emetteur = self.Task._federation_available_state("06_waiting_external")
        self.attente_client = self.Task._federation_available_state("05_waiting_client")

    def _bloqueur(self, task, nom="Tâche qui bloque", projet=None):
        bloqueur = self.Task.create({"name": nom, "project_id": (projet or self.project).id})
        task.write({"depend_on_ids": [(4, bloqueur.id)]})
        return bloqueur

    def _share_en_cours(self, **vals):
        """`_share` laisse la tâche « En attente » sans dépendance : on la remet « En cours »."""
        task = self._share(**vals)
        task.write({"state": "01_in_progress"})
        self._flush()
        return task

    def _etats_envoyes(self, link):
        envois = self.Outbox.search([("link_id", "=", link.id), ("kind", "=", "task.state")], order="id")
        return [json.loads(e.payload)["state"] for e in envois]

    # --- Chez l'émetteur ------------------------------------------------------------
    def test_50_bloquee_chez_l_emetteur_le_receveur_attend_l_emetteur(self):
        task = self._share_en_cours()
        mirror = self._mirror_of(task)
        self._bloqueur(task)
        self.assertEqual(task.state, ATTENTE, "le témoin manque : la tâche n'est pas bloquée")
        self.assertEqual(task._federation_link().last_state_sent, ATTENTE,
                         "ajouter une dépendance bloque la tâche sans que l'état parte")
        self._flush()
        self.assertEqual(mirror.state, self.attente_emetteur,
                         "« En attente » chez l'émetteur n'a pas de sens chez le receveur")
        self.assertNotEqual(mirror.state, ATTENTE)

    def test_51_fermer_la_tache_qui_bloque_renvoie_l_etat_recalcule(self):
        task = self._share_en_cours()
        mirror = self._mirror_of(task)
        link = task._federation_link()
        bloqueur = self._bloqueur(task)
        self._flush()
        self.assertEqual(task.state, ATTENTE)
        self.assertEqual(link.last_state_sent, ATTENTE)
        # Le receveur rend sa part pendant ce temps : son miroir passe « En cours ».
        mirror.write({"state": "01_in_progress"})
        self._flush()
        # La tâche qui bloque se ferme : Odoo débloque la tâche partagée sans l'écrire.
        bloqueur.write({"state": "1_done"})
        self.assertEqual(task.state, "01_in_progress", "le témoin manque : Odoo n'a pas débloqué")
        self.assertEqual(link.last_state_sent, "01_in_progress",
                         "un état recalculé sans écriture n'est pas parti chez le pair")
        self.assertEqual(self._etats_envoyes(link)[-1], "01_in_progress")
        self._flush()
        self.assertEqual(mirror.state, self.attente_emetteur)

    def test_52_rouvrir_puis_retirer_la_tache_qui_bloque(self):
        task = self._share_en_cours()
        link = task._federation_link()
        bloqueur = self._bloqueur(task)
        bloqueur.write({"state": "1_done"})
        self._flush()
        self.assertEqual(link.last_state_sent, "01_in_progress")
        bloqueur.write({"state": "01_in_progress"})
        self.assertEqual(task.state, ATTENTE)
        self.assertEqual(link.last_state_sent, ATTENTE, "rouvrir la tâche qui bloque n'est pas parti")
        self._flush()
        bloqueur.unlink()
        self.assertEqual(task.state, "01_in_progress")
        self.assertEqual(link.last_state_sent, "01_in_progress", "supprimer la tâche qui bloque n'est pas parti")
        self._flush()

    def test_53_bloquer_depuis_la_tache_qui_bloque(self):
        """La dépendance s'écrit aussi de l'autre bout : « bloque » sur la tâche qui bloque."""
        task = self._share_en_cours()
        link = task._federation_link()
        bloqueur = self.Task.create({"name": "Bloque de son côté", "project_id": self.project.id})
        bloqueur.write({"dependent_ids": [(4, task.id)]})
        self.assertEqual(task.state, ATTENTE)
        self.assertEqual(link.last_state_sent, ATTENTE)
        self._flush()
        bloqueur.write({"dependent_ids": [(3, task.id)]})
        self.assertEqual(task.state, "01_in_progress")
        self.assertEqual(link.last_state_sent, "01_in_progress")
        self._flush()

    def test_54_une_tache_sans_pair_ne_part_pas(self):
        task = self.Task.create({"name": "Locale", "project_id": self.project.id})
        bloqueur = self._bloqueur(task)
        avant = self.Outbox.search_count([])
        bloqueur.write({"state": "1_done"})
        self.assertEqual(task.state, "01_in_progress")
        self.assertEqual(self.Outbox.search_count([]), avant)

    def test_54b_creer_une_tache_qui_bloque_deja(self):
        """Un import ou une copie crée la tâche qui bloque avec sa dépendance."""
        task = self._share_en_cours()
        link = task._federation_link()
        self.Task.create({"name": "Créée bloquante", "project_id": self.project.id,
                          "dependent_ids": [(4, task.id)]})
        self.assertEqual(task.state, ATTENTE)
        self.assertEqual(link.last_state_sent, ATTENTE, "la création d'une tâche qui bloque n'est pas partie")
        self._flush()

    def test_54c_supprimer_la_tache_mere_d_une_sous_tache_qui_bloque(self):
        """Odoo supprime les sous-tâches avec la tâche : la sous-tâche qui bloquait compte."""
        task = self._share_en_cours()
        link = task._federation_link()
        mere = self.Task.create({"name": "Tâche mère", "project_id": self.project.id})
        sous_tache = self.Task.create({"name": "Sous-tâche qui bloque", "project_id": self.project.id,
                                       "parent_id": mere.id})
        task.write({"depend_on_ids": [(4, sous_tache.id)]})
        self.assertEqual(task.state, ATTENTE)
        self._flush()
        mere.unlink()
        self.assertFalse(sous_tache.exists(), "le témoin manque : Odoo n'a pas supprimé la sous-tâche")
        self.assertEqual(task.state, "01_in_progress")
        self.assertEqual(link.last_state_sent, "01_in_progress")
        self._flush()

    def test_54d_supprimer_la_mere_previent_le_pair_pour_la_sous_tache_partagee(self):
        mere = self.Task.create({"name": "Mère locale", "project_id": self.project.id})
        sous_tache = self._share(name="Sous-tâche partagée", parent_id=mere.id)
        mirror = self._mirror_of(sous_tache)
        self.assertTrue(mirror.active)
        mere.unlink()
        self.assertFalse(sous_tache.exists(), "le témoin manque : Odoo n'a pas supprimé la sous-tâche")
        self._flush()
        self.assertFalse(mirror.active, "le miroir d'une sous-tâche supprimée avec sa mère reste vivant")

    # --- Chez le receveur -----------------------------------------------------------
    def test_55a_ranger_une_tache_federee_ailleurs_garde_son_etat(self):
        """Odoo remet « En cours » une tâche ouverte changée de projet. Pour une tâche
        fédérée, ce serait passer la main à l'autre côté sans que personne le décide."""
        if self.attente_emetteur == "01_in_progress":
            self.skipTest("sans états d'attente client et externe, rien à garder")
        task = self._share_en_cours()
        mirror = self._mirror_of(task)
        self.assertEqual(mirror.state, self.attente_emetteur)
        ailleurs = self.env["project.project"].create({"name": "Rangement du receveur",
                                                       "federation_peer_ids": [(4, self.peer_a.id)]})
        mirror.write({"project_id": ailleurs.id})
        self.assertEqual(mirror.project_id, ailleurs)
        self.assertEqual(mirror.state, self.attente_emetteur, "le miroir rangé ailleurs a changé d'état")
        self.assertFalse(self._etats_envoyes(mirror._federation_link()))
        # Chez l'émetteur, pareil.
        task.write({"state": self.attente_client})
        self._flush()
        envoyes = len(self._etats_envoyes(task._federation_link()))
        rangement = self.env["project.project"].create({"name": "Rangement de l'émetteur",
                                                        "federation_peer_ids": [(4, self.peer_b.id)]})
        task.write({"project_id": rangement.id})
        self.assertEqual(task.state, self.attente_client)
        self.assertEqual(len(self._etats_envoyes(task._federation_link())), envoyes)
        self._flush()
        self.assertEqual(mirror.state, "01_in_progress")
        # Témoin : une tâche qui n'est pas fédérée suit Odoo.
        locale = self.Task.create({"name": "Locale", "project_id": self.project.id})
        locale.write({"state": self.attente_client})
        locale.write({"project_id": rangement.id})
        self.assertEqual(locale.state, "01_in_progress", "le témoin manque : Odoo ne remet plus l'état")

    def test_55b_une_dependance_neuve_sur_un_miroir_termine_ne_part_pas(self):
        """Ajouter une dépendance ne fait que bloquer : un miroir terminé reste muet."""
        task = self._share_en_cours()
        mirror = self._mirror_of(task)
        task.write({"state": "1_done"})
        self._flush()
        self.assertEqual(mirror.state, "1_done")
        mirror.project_id.allow_task_dependencies = True
        bloqueur = self.Task.create({"name": "Copie d'une tâche qui bloque", "project_id": mirror.project_id.id})
        bloqueur.write({"dependent_ids": [(4, mirror.id)]})
        self.Task.create({"name": "Créée", "project_id": mirror.project_id.id, "dependent_ids": [(4, mirror.id)]})
        self.assertFalse(self._etats_envoyes(mirror._federation_link()),
                         "un miroir terminé a renvoyé son état : la tâche se rouvrirait chez l'émetteur")
        self._flush()
        self.assertEqual(task.state, "1_done")

    def test_55_miroir_bloque_chez_le_receveur_l_emetteur_attend_son_client(self):
        task = self._share()
        mirror = self._mirror_of(task)
        lien_miroir = mirror._federation_link()
        mirror.project_id.allow_task_dependencies = True
        locale = self._bloqueur(mirror, nom="Tâche du receveur", projet=mirror.project_id)
        self.assertEqual(mirror.state, ATTENTE)
        self.assertEqual(self._etats_envoyes(lien_miroir), [ATTENTE])
        self._flush()
        self.assertEqual(task.state, self.attente_client)
        self.assertNotEqual(task.state, ATTENTE)
        locale.write({"state": "1_done"})
        self.assertEqual(mirror.state, "01_in_progress")
        self.assertEqual(self._etats_envoyes(lien_miroir), [ATTENTE, "01_in_progress"],
                         "le déblocage du miroir n'est pas parti chez l'émetteur")
        self._flush()
        # Miroir « En cours » : c'est à lui de jouer, l'émetteur attend son client.
        self.assertEqual(task.state, self.attente_client)

    def test_56_les_deux_cotes_bloques_de_la_meme_facon_restent_d_accord(self):
        """Chez l'émetteur T2 dépend de T1 ; chez le receveur, M2 de M1. Fermer T1 débloque
        T2 ici et M2 là-bas : le receveur ne doit pas renvoyer derrière la carte de T2 un
        état figé qui mettrait chaque côté en attente de l'autre."""
        t1 = self._share_en_cours(name="T1")
        t2 = self._share_en_cours(name="T2")
        m1, m2 = self._mirror_of(t1), self._mirror_of(t2)
        m1.project_id.allow_task_dependencies = True
        t2.write({"depend_on_ids": [(4, t1.id)]})
        m2.write({"depend_on_ids": [(4, m1.id)]})
        self._flush()
        self.assertEqual((t2.state, m2.state), (ATTENTE, ATTENTE))
        lien_m2 = m2._federation_link()
        envoyes_m2 = len(self._etats_envoyes(lien_m2))
        t1.write({"state": "1_done"})
        self._flush()
        self._flush()
        self.assertEqual(len(self._etats_envoyes(lien_m2)), envoyes_m2,
                         "le receveur a renvoyé l'état d'un miroir débloqué par une écriture entrante")
        self.assertEqual(t2.state, "01_in_progress")
        self.assertEqual(m2.state, self.attente_emetteur, "les deux côtés ne sont plus d'accord")

    def test_56b_un_etat_recu_ne_repart_pas_en_echo(self):
        task = self._share()
        mirror = self._mirror_of(task)
        lien_miroir = mirror._federation_link()
        for etat in ("05_waiting_client", "1_done", "01_in_progress"):
            task.write({"state": self.Task._federation_available_state(etat)})
            self._flush()
            self.assertFalse(self._etats_envoyes(lien_miroir), "l'état reçu (%s) est reparti" % etat)
        self.assertEqual(mirror.state, self.attente_emetteur)

    # --- La fiche du pair -----------------------------------------------------------
    def test_57_un_envoi_reussi_efface_l_erreur_du_pair(self):
        self.peer_b.sudo().last_error = "502 : panne d'avant"
        self._share()
        self.assertFalse(self.peer_b.last_error, "la fiche du pair garde une panne finie")

    def test_57c_une_perte_purgee_ne_garde_pas_l_erreur(self):
        """Le ménage réécrit les vieux envois abandonnés : ce n'est pas une perte récente."""
        from ..models.federation_outbox import PAYLOAD_RETIREE
        self.Outbox.create({"peer_id": self.peer_b.id, "kind": "ping", "payload": PAYLOAD_RETIREE, "state": "failed"})
        self.peer_b.sudo().last_error = "502 : panne d'avant"
        self._share()
        self.assertFalse(self.peer_b.last_error)

    def test_57b_un_envoi_abandonne_recent_garde_l_erreur(self):
        self.Outbox.create({"peer_id": self.peer_b.id, "kind": "ping", "payload": "{}", "state": "failed"})
        self.peer_b.sudo().last_error = "422 : refusé"
        self._share()
        self.assertEqual(self.peer_b.last_error, "422 : refusé",
                         "un envoi perdu n'a plus aucun signal sur la fiche du pair")

    # --- La migration ---------------------------------------------------------------
    def _migrer(self):
        chemin = pathlib.Path(__file__).parent.parent / "migrations" / "18.0.1.6.1" / "end-migrate.py"
        spec = importlib.util.spec_from_file_location("bf_federation_migration_1_6_1", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.env.flush_all()
        module.migrate(self.env.cr, "18.0.1.6.0")
        self.env.invalidate_all()

    def _poser(self, tache, etat):
        """L'état d'avant la version, posé sans crochet ni recalcul."""
        self.env.flush_all()
        self.env.cr.execute("UPDATE project_task SET state = %s WHERE id = %s", [etat, tache.id])
        self.env.invalidate_all()

    def test_58_chez_l_emetteur_l_attente_sans_dependance_se_corrige_sans_envoi(self):
        bloquee = self._share_en_cours(name="Bloquée")
        self._bloqueur(bloquee)
        sans_dependance = self._share_en_cours(name="En attente sans dépendance")
        ordinaire = self._share_en_cours(name="Ordinaire")
        self._flush()
        self._poser(sans_dependance, ATTENTE)   # posé par un miroir bloqué, ancienne table
        liens = {t: t._federation_link() for t in (bloquee, sans_dependance, ordinaire)}
        avant = {t: len(self._etats_envoyes(lien)) for t, lien in liens.items()}
        self._migrer()
        self.assertEqual(sans_dependance.state, self.attente_client)
        self.assertEqual(bloquee.state, ATTENTE, "une tâche vraiment bloquée a été touchée")
        self.assertEqual(ordinaire.state, "01_in_progress")
        for tache, lien in liens.items():
            self.assertEqual(len(self._etats_envoyes(lien)), avant[tache], "la migration a envoyé « %s »" % tache.name)

    def test_58b_chez_le_receveur_le_miroir_en_attente_sans_dependance_se_corrige(self):
        """L'émetteur a pu monter le premier, ou débloquer sans envoi : le miroir resté
        « En attente » se corrige ici, sans rien renvoyer."""
        task = self._share_en_cours()
        mirror = self._mirror_of(task)
        lien_miroir = mirror._federation_link()
        self._poser(mirror, ATTENTE)
        self._migrer()
        self.assertEqual(mirror.state, self.attente_emetteur)
        self.assertFalse(self._etats_envoyes(lien_miroir), "la correction du miroir est repartie")
        nom = dict(self.peer_a._stage_names())["waiting"]
        if self.attente_emetteur != "01_in_progress":
            self.assertEqual(mirror.stage_id.name, nom)
        self._flush()
        self.assertEqual(task.state, "01_in_progress", "l'émetteur a été touché")

    def test_58c_un_miroir_vraiment_bloque_chez_le_receveur_garde_sa_colonne(self):
        """Odoo remettrait l'état « En attente » d'un miroir bloqué, mais la colonne, elle,
        partirait vers celle de l'attente de l'émetteur : la migration ne le touche pas."""
        if self.attente_emetteur == "01_in_progress":
            self.skipTest("sans état d'attente externe, rien à mesurer")
        task = self._share_en_cours()
        mirror = self._mirror_of(task)
        # Le miroir arrive dans la colonne d'attente : le receveur le range dans la sienne.
        colonne = self.env["project.task.type"].create({"name": "Colonne du receveur",
                                                        "project_ids": [(4, mirror.project_id.id)]})
        mirror.write({"stage_id": colonne.id})
        mirror.project_id.allow_task_dependencies = True
        self._bloqueur(mirror, nom="Tâche du receveur", projet=mirror.project_id)
        self._flush()
        self.assertEqual(mirror.state, ATTENTE, "le témoin manque : le miroir n'est pas bloqué")
        self.assertEqual(mirror.stage_id, colonne)
        cible = self.peer_a._stage_for(self.attente_emetteur, project=mirror.project_id, current=colonne)
        self.assertTrue(cible and cible != colonne, "le témoin manque : aucune colonne d'attente distincte")
        self._migrer()
        self.assertEqual(mirror.state, ATTENTE)
        self.assertEqual(mirror.stage_id, colonne, "la migration a déplacé un miroir vraiment bloqué")

    def test_59_une_tache_qui_bloque_archivee_ne_bloque_pas(self):
        """Comme Odoo : la migration ne compte pas une tâche qui bloque et qui est archivée."""
        task = self._share_en_cours()
        bloqueur = self._bloqueur(task)
        self.env.flush_all()
        self.env.cr.execute("UPDATE project_task SET active = false WHERE id = %s", [bloqueur.id])
        self.env.invalidate_all()
        self._poser(task, ATTENTE)
        self._migrer()
        self.assertEqual(task.state, self.attente_client)
