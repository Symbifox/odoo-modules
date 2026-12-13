"""Plusieurs projets fédérés, dans les deux sens.

L'essai reprend le montage de `test_federation` : deux pairs qui pointent sur
l'instance elle-même. `peer_b` partage, `peer_a` reçoit ; pour le retour, c'est
l'inverse. Ce qui s'éprouve ici : la carte dit d'où vient la tâche, et le
receveur, seul, décide où elle naît.
"""
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

# Le module, pas la classe, comme dans les essais du destinataire.
from . import test_federation as base
from ..models import federation_peer_project


@tagged("post_install", "-at_install", "federation")
class TestFederationProjects(base.TestFederation):

    def setUp(self):
        super().setUp()
        # Chez le receveur, un projet aux colonnes à lui : aucune ne porte un nom du module.
        self.compta = self.env["project.project"].create({"name": "Comptabilité ici"})
        Stage = self.env["project.task.type"]
        self.col_attente = Stage.create({"name": "Arriéré", "sequence": 1, "project_ids": [(4, self.compta.id)]})
        self.col_travail = Stage.create({"name": "Sur la table", "sequence": 2, "project_ids": [(4, self.compta.id)]})
        self.col_fini = Stage.create({"name": "Classé", "sequence": 3, "fold": True,
                                      "project_ids": [(4, self.compta.id)]})

    def _ligne(self, peer, projet_distant):
        return self.env["federation.peer.project"].search(
            [("peer_id", "=", peer.id), ("remote_ref", "=", str(projet_distant.id))])

    def _apparier(self, projet_ici, projet_distant=None, peer=None):
        peer = peer or self.peer_a
        projet_distant = projet_distant or self.project
        ligne = self._ligne(peer, projet_distant)
        if ligne:
            ligne.local_project_id = projet_ici
            return ligne
        return self.env["federation.peer.project"].create({
            "peer_id": peer.id, "remote_ref": str(projet_distant.id),
            "remote_name": projet_distant.name, "local_project_id": projet_ici.id})

    def _mirror_on(self, peer, task):
        link = self.env["federation.link"].with_context(active_test=False).search(
            [("peer_id", "=", peer.id), ("remote_ref", "=", str(task.id)),
             ("origin", "=", "remote"), ("res_model", "=", "project.task")], limit=1)
        self.assertTrue(link, "aucun miroir pour %s" % task.name)
        return link._record().with_context(active_test=False)

    # --- La carte ------------------------------------------------------------------
    def test_40_la_carte_nomme_son_projet_sans_changer_son_empreinte(self):
        task = self.env["project.task"].create({"name": "Carte", "project_id": self.project.id})
        card = task._federation_card()
        self.assertEqual(card["project"], {"ref": str(self.project.id), "name": "Projet local"})
        Link = self.env["federation.link"]
        sans = {k: v for k, v in card.items() if k != "project"}
        self.assertEqual(Link._card_fingerprint(card), Link._card_fingerprint(sans),
                         "le projet ferait repartir la carte de chaque lien vivant après la montée")

    # --- Sans appariement : comme avant, et la ligne s'apprend ---------------------------
    def test_41_sans_appariement_le_miroir_nait_dans_le_projet_des_taches_recues(self):
        task = self._share()
        mirror = self._mirror_of(task)
        self.assertEqual(mirror.project_id, self.peer_a.mirror_project_id)
        ligne = self._ligne(self.peer_a, self.project)
        self.assertEqual(len(ligne), 1, "le projet du pair s'apprend par sa première carte")
        self.assertEqual(ligne.remote_name, "Projet local")
        self.assertFalse(ligne.local_project_id)
        # Une seconde tâche du même projet n'ajoute pas de ligne ; un renommage la rafraîchit.
        self.project.name = "Projet local renommé"
        self._share(name="Deuxième")
        self.assertEqual(len(self._ligne(self.peer_a, self.project)), 1)
        self.assertEqual(ligne.remote_name, "Projet local renommé")

    # --- Apparié : la tâche naît dans le projet du receveur, à ses colonnes ---------------
    def test_42_apparie_le_miroir_nait_dans_le_projet_choisi(self):
        ligne = self._apparier(self.compta)
        self.assertIn(self.peer_a, self.compta.federation_peer_ids,
                      "apparier un projet le fédère avec le pair : c'est bilatéral")
        task = self._share()
        mirror = self._mirror_of(task)
        self.assertEqual(mirror.project_id, self.compta)
        self.assertEqual(mirror.user_ids, self.receveur)
        # « En attente » chez l'émetteur : le receveur attend l'émetteur.
        self.assertEqual(mirror.state, self.env["project.task"]._federation_available_state("06_waiting_external"))
        self.assertEqual(mirror.stage_id, self.col_attente, "une tâche ouverte va dans la première colonne dépliée")
        self.assertEqual(ligne.local_project_id, self.compta)
        # Le receveur range le miroir où il veut ; une carte rafraîchie ne le déplace pas.
        mirror.write({"stage_id": self.col_travail.id})
        task.write({"name": "Renommée"})
        self._flush()
        self.assertEqual(mirror.name, "Renommée")
        self.assertEqual(mirror.stage_id, self.col_travail, "une tâche déjà dans une colonne dépliée y reste")
        # Terminée chez l'émetteur : colonne repliée chez le receveur.
        task.write({"state": "1_done"})
        self._flush()
        self.assertEqual(mirror.state, "1_done")
        self.assertEqual(mirror.stage_id, self.col_fini)
        # Rouverte : elle ressort dans une colonne dépliée.
        task.write({"state": "04_waiting_normal"})
        self._flush()
        self.assertEqual(mirror.stage_id, self.col_attente)
        self.assertFalse(self.peer_a.mirror_project_id.task_ids.filtered(lambda t: t.name == "Renommée"))

    def test_43_glisser_dans_une_colonne_repliee_termine_la_part_du_receveur(self):
        self._apparier(self.compta)
        task = self._share()
        mirror = self._mirror_of(task)
        mirror.write({"stage_id": self.col_fini.id})
        self.assertEqual(mirror.state, "1_done")
        self._flush()
        self.assertEqual(task.state, "01_in_progress", "la tâche revient chez l'émetteur")

    def test_44_l_etape_du_meme_nom_sert_si_le_projet_apparie_la_porte(self):
        """Un projet qui partage les étapes du projet miroir (un projet de
        comptabilité, par exemple) garde le comportement d'avant."""
        mirror_project = self.peer_a._ensure_mirror_project()
        for etape in mirror_project.type_ids:
            etape.project_ids = [(4, self.compta.id)]
        self._apparier(self.compta)
        task = self._share()
        mirror = self._mirror_of(task)
        self.assertEqual(mirror.project_id, self.compta)
        nom = dict(self.peer_a._stage_names())["waiting"]
        attendu = mirror_project.type_ids.filtered(lambda s: s.name == nom)
        self.assertEqual(len(attendu), 1, "l'étape témoin manque : l'essai ne mesure rien")
        self.assertEqual(mirror.stage_id, attendu)

    def test_44b_la_colonne_du_receveur_passe_avant_l_etape_du_meme_nom(self):
        """Dans un projet aux colonnes usuelles, une carte
        rafraîchie ramenait dans « À faire » un miroir que le receveur avait glissé
        dans « En cours », parce que le nom passait avant la colonne courante."""
        noms = dict(self.peer_a._stage_names())
        Stage = self.env["project.task.type"]
        a_faire = Stage.create({"name": noms["todo"], "sequence": 0, "project_ids": [(4, self.compta.id)]})
        self._apparier(self.compta)
        task = self._share()
        mirror = self._mirror_of(task)
        self.assertEqual(mirror.project_id, self.compta)
        # Le receveur range le miroir dans « Sur la table ».
        mirror.write({"stage_id": self.col_travail.id})
        # L'émetteur attend le client : le miroir passe « En cours », la clé « todo »,
        # celle de l'étape « À faire » que porte le projet.
        task.write({"state": "05_waiting_client"})
        self._flush()
        self.assertEqual(mirror.state, "01_in_progress")
        self.assertEqual(mirror.stage_id, self.col_travail, "un état a ramené le miroir dans « À faire »")
        task.write({"name": "Renommée par l'émetteur"})
        self._flush()
        self.assertEqual(mirror.name, "Renommée par l'émetteur")
        self.assertEqual(mirror.stage_id, self.col_travail, "une carte a ramené le miroir dans « À faire »")
        # Témoin : sans colonne courante du bon genre, l'étape du même nom sert encore.
        self.assertEqual(self.peer_a._stage_for("01_in_progress", project=self.compta), a_faire)

    def test_44c_l_adresse_qui_traverse_ne_nomme_pas_le_projet(self):
        task = self._share()
        mirror = self._mirror_of(task)
        for carte in (task._federation_card(), mirror._federation_card()):
            self.assertNotIn("/odoo/project/", carte["url"] or "")
        self.assertIn(f"/odoo/project.task/{mirror.id}", task._federation_link().remote_url or "")

    # --- Rien ne déménage --------------------------------------------------------------
    def test_45_un_miroir_deja_ne_ne_demenage_pas(self):
        ancienne = self._share(name="Ancienne")
        avant = self._mirror_of(ancienne)
        self.assertEqual(avant.project_id, self.peer_a.mirror_project_id)
        self._apparier(self.compta)
        ancienne.write({"name": "Ancienne, renommée"})
        self._flush()
        self.assertEqual(avant.project_id, self.peer_a.mirror_project_id)
        # Retirée puis re-partagée : le miroir est réactivé là où il était.
        ancienne.write({"federation_peer_id": False})
        self._flush()
        ancienne.write({"federation_peer_id": self.peer_b.id})
        self._flush()
        self.assertTrue(avant.active)
        self.assertEqual(avant.project_id, self.peer_a.mirror_project_id)
        nouvelle = self._share(name="Nouvelle")
        self.assertEqual(self._mirror_of(nouvelle).project_id, self.compta)

    def test_46_un_projet_qui_ne_peut_plus_recevoir_rend_la_main_au_projet_des_taches_recues(self):
        ligne = self._apparier(self.compta)
        # Le receveur retire le pair du projet : il refuse ses prochaines tâches ICI.
        self.compta.federation_peer_ids = [(3, self.peer_a.id)]
        t1 = self._share(name="Pair retiré")
        self.assertEqual(self._mirror_of(t1).project_id, self.peer_a.mirror_project_id)
        # Réapparié puis archivé : même repli.
        ligne.local_project_id = False
        ligne.local_project_id = self.compta
        self.assertIn(self.peer_a, self.compta.federation_peer_ids)
        self.compta.active = False
        t2 = self._share(name="Projet archivé")
        self.assertEqual(self._mirror_of(t2).project_id, self.peer_a.mirror_project_id)

    # --- Dans les deux sens ------------------------------------------------------------
    def test_47_bilateral_le_projet_apparie_repart_vers_le_projet_apparie(self):
        """A range « Projet local » de B dans « Comptabilité ici » ; B range
        « Comptabilité ici » de A dans « Projet local ». Chacun reçoit les tâches de
        l'autre là où il travaille déjà."""
        self._apparier(self.compta)                                          # chez A
        self._apparier(self.project, projet_distant=self.compta, peer=self.peer_b)  # chez B
        aller = self._share(name="Aller")
        self.assertEqual(self._mirror_of(aller).project_id, self.compta)
        retour = self.env["project.task"].create({"name": "Retour", "project_id": self.compta.id})
        retour.write({"federation_peer_id": self.peer_a.id})
        self._flush()
        miroir = self._mirror_on(self.peer_b, retour)
        self.assertEqual(miroir.project_id, self.project)
        self.assertEqual(miroir._federation_link().origin, "remote")
        self.assertEqual(retour._federation_link().origin, "local")

    # --- Les gardes ----------------------------------------------------------------------
    def test_48_un_projet_d_une_autre_societe_est_refuse(self):
        autre = self.env["res.company"].create({"name": "Autre société"})
        ailleurs = self.env["project.project"].create({"name": "Ailleurs", "company_id": autre.id})
        with self.assertRaises(ValidationError):
            self._apparier(ailleurs)

    def test_49_ce_que_le_reseau_envoie_est_nettoye_et_borne(self):
        Row = self.env["federation.peer.project"]
        for carte in ({}, {"project": "12"}, {"project": {"ref": 12}}, {"project": {"ref": "   "}}):
            self.assertFalse(self.peer_a._remote_project(carte), carte)
        ligne = self.peer_a._remote_project({"project": {"ref": " 77\n", "name": "Nom\x00 du\tprojet"}})
        self.assertEqual(ligne.remote_ref, "77")
        self.assertEqual(ligne.remote_name, "Nom du projet")
        self.assertEqual(self.peer_a._remote_project({"project": {"ref": "77"}}), ligne,
                         "une carte sans nom ne vide pas l'étiquette")
        self.assertEqual(ligne.remote_name, "Nom du projet")
        deja = Row.search_count([("peer_id", "=", self.peer_a.id)])
        with patch.object(federation_peer_project, "MAX_REMOTE_PROJECTS", deja):
            self.assertFalse(self.peer_a._remote_project({"project": {"ref": "78"}}))
        self.assertEqual(Row.search_count([("peer_id", "=", self.peer_a.id)]), deja)

    def test_50_la_table_est_aux_administrateurs(self):
        with self.assertRaises(AccessError):
            self.env["federation.peer.project"].with_user(self.receveur).search([])

    # --- Le miroir déplacé à la main (défaut d'avant) ------------------------------------
    def test_51_un_miroir_deplace_prend_les_etapes_de_son_projet(self):
        """🔴 Avant : l'étape venait toujours du projet miroir, même pour un miroir
        déplacé ailleurs à la main."""
        task = self._share()
        mirror = self._mirror_of(task)
        self.compta.federation_peer_ids = [(4, self.peer_a.id)]
        mirror.write({"project_id": self.compta.id, "stage_id": self.col_travail.id})
        task.write({"state": "1_done"})
        self._flush()
        self.assertEqual(mirror.stage_id, self.col_fini)
        self.assertIn(mirror.stage_id, self.compta.type_ids)
