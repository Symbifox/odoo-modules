"""La file elle-même : les états, les horodatages, les billets, la purge.

Chaque geste du comptoir doit écrire sa date. Un essai qui ne vérifie que
l'état laisserait passer un module qui a l'air de fonctionner et qui ne mesure
rien — c'est le trou classique d'une machine à états qui change d'état sans écrire
quand.
"""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestFile(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salle = cls.env["bf.waiting.room"].create({"name": "Comptoir"})
        cls.poste = cls.env["bf.waiting.station"].create(
            {"name": "Guichet 1", "room_id": cls.salle.id, "public_name": "Guichet A"}
        )

    def _entree(self, **vals):
        vals.setdefault("room_id", self.salle.id)
        return self.env["bf.waiting.entry"].create(vals)

    # --- Les horodatages ----------------------------------------------------

    def test_appeler_ecrit_l_heure_de_l_appel(self):
        entree = self._entree()
        self.assertFalse(entree.called_at)
        entree.action_appeler()
        self.assertEqual(entree.state, "called")
        self.assertTrue(entree.called_at, "un appel sans date ne se mesure pas")

    def test_le_service_se_mesure_entre_le_debut_et_la_fin(self):
        entree = self._entree()
        entree.action_commencer()
        entree.started_at = fields.Datetime.now() - timedelta(minutes=18)
        entree.action_terminer()
        self.assertEqual(entree.state, "done")
        self.assertTrue(17.0 < entree.service_minutes < 19.0)

    def test_l_attente_se_mesure_entre_l_arrivee_et_l_appel(self):
        entree = self._entree()
        entree.arrived_at = fields.Datetime.now() - timedelta(minutes=25)
        entree.action_appeler()
        self.assertTrue(24.0 < entree.waited_minutes < 26.0)

    def test_terminer_sans_appel_prealable_reste_coherent(self):
        """Le comptoir saute parfois l'appel. La mesure doit rester lisible."""
        entree = self._entree()
        entree.action_terminer()
        self.assertTrue(entree.called_at)
        self.assertTrue(entree.started_at)
        self.assertTrue(entree.ended_at)

    def test_une_presence_close_ne_se_referme_pas(self):
        entree = self._entree()
        entree.action_terminer()
        with self.assertRaises(UserError):
            entree.action_terminer()

    # --- L'ordre de la file -------------------------------------------------

    def test_l_urgence_passe_devant(self):
        premiere = self._entree(label="A-01")
        seconde = self._entree(label="A-02")
        urgente = self._entree(label="A-03", priority="1")
        self.assertEqual(urgente.position, 1)
        self.assertEqual(premiere.position, 2)
        self.assertEqual(seconde.position, 3)

    def test_une_presence_servie_sort_du_rang(self):
        premiere = self._entree(label="A-01")
        seconde = self._entree(label="A-02")
        premiere.action_commencer()
        self.assertEqual(premiere.position, 0)
        self.assertEqual(seconde.position, 1)

    def test_l_estimation_par_presence_compte_ce_qui_est_devant(self):
        self.salle.service_minutes_declared = 10
        self._entree(label="A-01")
        self._entree(label="A-02")
        troisieme = self._entree(label="A-03")
        self.assertEqual(troisieme.estimate_minutes, 20)

    # --- Les billets --------------------------------------------------------

    def test_le_billet_s_attribue_tout_seul(self):
        premiere = self._entree()
        seconde = self._entree()
        self.assertEqual(premiere.label, "A-01")
        self.assertEqual(seconde.label, "A-02")

    def test_le_compteur_repart_chaque_jour(self):
        self._entree()
        self.salle.invalidate_recordset()
        self.env.cr.execute(
            "UPDATE bf_waiting_room SET ticket_day = %s WHERE id = %s",
            # 🔴 La veille DE LA SALLE, pas celle d'UTC : de 19 h à minuit à
            # Montréal, « hier » en UTC est encore aujourd'hui pour la salle, et
            # l'essai tombait chaque soir, après 19 h.
            (self.salle._maintenant().date() - timedelta(days=1), self.salle.id),
        )
        self.salle.invalidate_recordset(["ticket_day"])
        suivante = self._entree()
        self.assertEqual(suivante.label, "A-01")

    def test_le_prefixe_suit_la_salle(self):
        self.salle.ticket_prefix = "B"
        self.assertEqual(self._entree().label, "B-01")

    def test_l_etiquette_libre_n_est_pas_ecrasee(self):
        salle = self.env["bf.waiting.room"].create(
            {"name": "Libre", "label_mode": "libre"}
        )
        entree = self.env["bf.waiting.entry"].create(
            {"room_id": salle.id, "label": "Étiquette écrite"}
        )
        self.assertEqual(entree.label, "Étiquette écrite")

    # --- Les postes ---------------------------------------------------------

    def test_un_poste_ne_sert_qu_une_personne(self):
        premiere = self._entree()
        premiere.station_id = self.poste
        premiere.action_commencer()
        seconde = self._entree()
        seconde.station_id = self.poste
        with self.assertRaises(ValidationError):
            seconde.action_commencer()

    def test_un_poste_d_une_autre_salle_est_refuse(self):
        ailleurs = self.env["bf.waiting.room"].create({"name": "Ailleurs"})
        poste = self.env["bf.waiting.station"].create(
            {"name": "Là-bas", "room_id": ailleurs.id}
        )
        with self.assertRaises(ValidationError):
            self._entree(station_id=poste.id)

    def test_le_poste_dit_s_il_est_occupe(self):
        self.assertEqual(self.poste.state, "libre")
        entree = self._entree(station_id=self.poste.id)
        entree.action_commencer()
        self.poste.invalidate_recordset()
        self.assertEqual(self.poste.state, "occupe")
        entree.action_terminer()
        self.poste.invalidate_recordset()
        self.assertEqual(self.poste.state, "libre")

    # --- Le repli dans les mesures -----------------------------------------

    def test_une_presence_terminee_se_replie_une_seule_fois(self):
        entree = self._entree()
        entree.action_terminer()
        stats = self.env["bf.waiting.stat"].search([("room_id", "=", self.salle.id)])
        self.assertEqual(len(stats), 1)
        self.assertEqual(stats.served_count, 1)
        self.assertFalse(entree._replier_mesure(), "un repli déjà fait ne se refait pas")
        self.assertEqual(stats.served_count, 1)

    def test_une_absence_se_compte_a_part(self):
        entree = self._entree()
        entree.action_absente()
        stat = self.env["bf.waiting.stat"].search([("room_id", "=", self.salle.id)])
        self.assertEqual(stat.served_count, 0)
        self.assertEqual(stat.left_count, 1)

    def test_la_mesure_se_range_a_l_heure_de_l_arrivee(self):
        arrivee = fields.Datetime.now() - timedelta(hours=3)
        entree = self._entree(arrived_at=arrivee)
        entree.action_terminer()
        heure_locale = entree.room_id._maintenant(arrivee).hour  # heure du LIEU
        stat = self.env["bf.waiting.stat"].search([("room_id", "=", self.salle.id)])
        self.assertEqual(stat.hour, heure_locale)

    def test_la_mesure_suit_le_fuseau_du_lieu_pas_celui_du_comptoir(self):
        """🔴 Le piège du fuseau, celui qui a déjà mordu le module des visites.

        Une salle à Vancouver mesurée au fuseau de qui clique range son 8 h du
        matin à 11 h, et l'estimation répond ensuite avec les passages d'une
        autre heure de la journée.
        """
        salle = self.env["bf.waiting.room"].create(
            {"name": "Vancouver", "tz": "America/Vancouver"}
        )
        self.env.user.tz = "America/Toronto"
        arrivee = fields.Datetime.to_datetime("2026-06-15 15:30:00")  # 8 h 30 à Vancouver
        entree = self.env["bf.waiting.entry"].create(
            {"room_id": salle.id, "arrived_at": arrivee}
        )
        entree.action_terminer()
        stat = self.env["bf.waiting.stat"].search([("room_id", "=", salle.id)])
        self.assertEqual(stat.hour, 8, "la mesure se range à l'heure du lieu")
        self.assertEqual(stat.day.isoformat(), "2026-06-15")

    def test_le_billet_change_de_jour_au_fuseau_du_lieu(self):
        salle = self.env["bf.waiting.room"].create(
            {"name": "Nuit", "tz": "Pacific/Auckland"}
        )
        entree = self.env["bf.waiting.entry"].create({"room_id": salle.id})
        self.assertTrue(entree.label.startswith("A-"))
        jour_local = salle._maintenant().date()
        self.assertEqual(salle.ticket_day, jour_local)

    def test_une_salle_sans_fuseau_declare_le_dit(self):
        salle = self.env["bf.waiting.room"].create({"name": "Sans fuseau", "tz": "UTC"})
        self.assertTrue(salle.tz_warning, "une salle en UTC doit s'annoncer comme telle")
        salle.tz = "America/Toronto"
        self.assertFalse(salle.tz_warning)

    # --- La purge -----------------------------------------------------------

    def test_la_purge_efface_les_presences_et_garde_les_mesures(self):
        vieille = self._entree()
        vieille.action_terminer()
        vieille.arrived_at = fields.Datetime.now() - timedelta(days=30)
        fraiche = self._entree()
        self.env["bf.waiting.room"]._cron_purger_presences()
        self.assertFalse(vieille.exists(), "une présence close et vieille s'efface")
        self.assertTrue(fraiche.exists(), "une présence du jour reste")
        stats = self.env["bf.waiting.stat"].search([("room_id", "=", self.salle.id)])
        self.assertEqual(sum(stats.mapped("served_count")), 1,
                         "la mesure survit à la présence qui l'a produite")

    def test_une_presence_oubliee_se_compte_sans_s_effacer(self):
        """Le défaut le plus banal d'une file : la personne que personne n'a close.

        Elle compte dans le rang de tout le monde et allonge l'attente
        annoncée. Le module ne la ferme pas tout seul — ce serait effacer
        quelqu'un — et ne l'écarte pas non plus du calcul — ce serait fausser
        l'attente dans l'autre sens. Il la compte, et la fiche le dit.
        """
        self.salle.service_minutes_declared = 10
        oubliee = self._entree()
        oubliee.arrived_at = fields.Datetime.now() - timedelta(hours=6)
        fraiche = self._entree()
        self.salle.invalidate_recordset()
        self.assertEqual(self.salle.stale_count, 1)
        self.assertEqual(self.salle.waiting_count, 2, "elle reste dans la file")
        self.assertEqual(self.salle._estimation()["devant"], 2,
                         "elle compte encore dans l'attente annoncée")
        self.env["bf.waiting.room"]._cron_purger_presences()
        self.assertTrue(oubliee.exists(), "la purge ne touche pas une présence ouverte")

    def test_le_delai_d_oubli_suit_la_salle(self):
        self.salle.stale_hours = 12
        oubliee = self._entree()
        oubliee.arrived_at = fields.Datetime.now() - timedelta(hours=6)
        self.salle.invalidate_recordset()
        self.assertEqual(self.salle.stale_count, 0)
        self.salle.stale_hours = 4
        self.salle.invalidate_recordset()
        self.assertEqual(self.salle.stale_count, 1)

    def test_les_mesures_ont_elles_aussi_une_fin(self):
        """Une ligne à un seul passage décrit ce passage : elle ne vit pas toujours."""
        entree = self._entree()
        entree.action_terminer()
        stat = self.env["bf.waiting.stat"].search([("room_id", "=", self.salle.id)])
        self.assertEqual(len(stat), 1)
        recente = self.env["bf.waiting.stat"].create({
            "room_id": self.salle.id, "day": fields.Date.today(), "hour": 23,
            "served_count": 3, "service_total": 30.0,
        })
        stat.day = fields.Date.today() - timedelta(days=400)
        self.env["bf.waiting.room"]._cron_purger_presences()
        self.assertFalse(stat.exists(), "au-delà de la conservation, la mesure part")
        self.assertTrue(recente.exists(), "la mesure récente reste")

    def test_la_purge_epargne_une_presence_encore_ouverte(self):
        """Quelqu'un oublié dans la file depuis trois semaines reste visible.

        L'effacer donnerait une salle propre et une personne perdue.
        """
        oubliee = self._entree()
        oubliee.arrived_at = fields.Datetime.now() - timedelta(days=21)
        self.env["bf.waiting.room"]._cron_purger_presences()
        self.assertTrue(oubliee.exists())

    # --- Les droits ---------------------------------------------------------

    def test_le_comptoir_fait_avancer_la_file_sans_configurer(self):
        comptoir = self.env["res.users"].create({
            "name": "Comptoir",
            "login": "comptoir_qa",
            "groups_id": [(6, 0, [self.env.ref("bf_waiting_room.group_bf_waiting_user").id])],
        })
        salle = self.salle.with_user(comptoir)
        entree = self.env["bf.waiting.entry"].with_user(comptoir).create(
            {"room_id": salle.id}
        )
        entree.action_appeler()
        self.assertEqual(entree.state, "called")
        with self.assertRaises(AccessError):
            salle.write({"name": "Renommée par le comptoir"})

    def test_fermer_un_poste_change_le_compte_affiche_tout_de_suite(self):
        """La fiche de la salle doit suivre la fermeture d'un poste dans la foulée.

        Survivante de la passe de mutations : retirer `station_ids.active` des
        dépendances ne tuait aucun essai, parce que tous passaient par le
        moteur et aucun par le compteur que la fiche affiche.
        """
        second = self.env["bf.waiting.station"].create(
            {"name": "Guichet 2", "room_id": self.salle.id}
        )
        self.assertEqual(self.salle.station_open_count, 2)
        second.active = False
        self.assertEqual(self.salle.station_open_count, 1)

    def test_l_application_existe_pour_quelqu_un_apres_l_installation(self):
        """🔴 Le défaut d'installation : un module que personne ne peut ouvrir.

        Le menu est réservé au comptoir et le comptoir n'était donné à
        personne : à l'installation, l'application n'existait pour aucun
        usager. Rien dans les essais de modèle ne le montrait.
        """
        admin = self.env.ref("base.user_admin")
        self.assertTrue(admin.has_group("bf_waiting_room.group_bf_waiting_manager"))
        self.assertTrue(admin.has_group("bf_waiting_room.group_bf_waiting_user"))
        menu = self.env.ref("bf_waiting_room.menu_bf_waiting_root")
        self.assertTrue(menu.with_user(admin)._filter_visible_menus())

    def test_le_comptoir_ne_coupe_pas_les_ecrans(self):
        """🔴 Une méthode publique est appelable par RPC.

        Cacher le bouton derrière un groupe ne met pas la méthode hors de
        portée : un appel direct suffirait à éteindre tous les écrans.
        """
        comptoir = self.env["res.users"].create({
            "name": "Comptoir 3",
            "login": "comptoir3_qa",
            "groups_id": [(6, 0, [self.env.ref("bf_waiting_room.group_bf_waiting_user").id])],
        })
        ancien = self.salle.access_token
        with self.assertRaises(AccessError):
            self.salle.with_user(comptoir).action_regenerer_jeton()
        self.assertEqual(self.salle.access_token, ancien)

    def test_le_comptoir_n_ouvre_pas_l_ecran(self):
        """Le troisième bouton qui rendait le jeton, et qui n'avait pas d'essai."""
        comptoir = self.env["res.users"].create({
            "name": "Comptoir 4",
            "login": "comptoir4_qa",
            "groups_id": [(6, 0, [self.env.ref("bf_waiting_room.group_bf_waiting_user").id])],
        })
        with self.assertRaises(AccessError):
            self.salle.with_user(comptoir).action_ouvrir_affichage()
        action = self.salle.action_ouvrir_affichage()
        self.assertIn("/attente/", action["url"])

    def test_une_etiquette_de_billet_ne_se_renomme_pas(self):
        """🔴 Le verrou de vue n'arrête ni un appel RPC ni une importation.

        C'est cette garde-ci, dans le modèle, qui rend vraie la phrase « un
        billet ne désigne personne » — et donc qui permet à la page à jeton de
        servir l'étiquette appelée.
        """
        entree = self._entree()
        self.assertTrue(entree.label.startswith("A-"))
        with self.assertRaises(UserError):
            entree.write({"label": "Nom Complet"})
        libre = self.env["bf.waiting.room"].create(
            {"name": "Salle libre", "label_mode": "libre"}
        )
        chez_eux = self.env["bf.waiting.entry"].create(
            {"room_id": libre.id, "label": "Étiquette écrite"}
        )
        chez_eux.write({"label": "Autre étiquette"})
        self.assertEqual(chez_eux.label, "Autre étiquette")

    def test_une_etiquette_ne_se_faufile_pas_dans_une_salle_a_billets(self):
        """🔴 Deux contournements de la garde, trouvés en relisant le code.

        Écrire la salle et l'étiquette dans le MÊME appel lisait la salle
        d'avant. Et déplacer une présence nominative vers une salle à billets
        y faisait entrer un nom sans toucher au champ.
        """
        libre = self.env["bf.waiting.room"].create(
            {"name": "Salle libre", "label_mode": "libre"}
        )
        entree = self.env["bf.waiting.entry"].create(
            {"room_id": libre.id, "label": "Nom Complet"}
        )
        with self.assertRaises(UserError):
            entree.write({"room_id": self.salle.id, "label": "Nom Complet"})
        entree.write({"room_id": self.salle.id})
        self.assertTrue(entree.label.startswith("A-"),
                        "entrer dans une salle à billets vaut un billet")

    def test_basculer_en_mode_billet_reetiquette_la_file(self):
        """Une salle qui a laissé taper des noms ne les garde pas en basculant."""
        libre = self.env["bf.waiting.room"].create(
            {"name": "Bascule", "label_mode": "libre"}
        )
        nominative = self.env["bf.waiting.entry"].create(
            {"room_id": libre.id, "label": "Nom Complet"}
        )
        close = self.env["bf.waiting.entry"].create(
            {"room_id": libre.id, "label": "Nom Clos"}
        )
        close.action_terminer()
        libre.label_mode = "ticket"
        self.assertTrue(nominative.label.startswith("A-"),
                        "la présence ouverte reçoit un billet")
        self.assertEqual(close.label, "Nom Clos",
                         "une visite close ne s'affiche plus : on n'y touche pas")

    def test_un_rappel_ne_ramene_pas_un_nom_dans_une_salle_a_billets(self):
        """🔴 La fuite rouverte par le périmètre du correctif précédent.

        Une salle en étiquette libre, un nom donné absent, la salle bascule en
        mode billet, puis « Remettre en file » : le nom revenait dans la file
        sans passer par la garde — et repartait vers TOUTES les pages à jeton
        de la salle, que ce mode-là autorise à servir l'étiquette appelée.
        """
        libre = self.env["bf.waiting.room"].create(
            {"name": "Bascule et rappel", "label_mode": "libre"}
        )
        entree = self.env["bf.waiting.entry"].create(
            {"room_id": libre.id, "label": "Nom Complet"}
        )
        entree.action_absente()
        libre.label_mode = "ticket"
        self.assertEqual(entree.label, "Nom Complet", "une visite close n'est pas touchée")
        entree.action_remettre_en_file()
        self.assertTrue(entree.label.startswith("A-"),
                        "revenir dans la file vaut un billet")
        self.assertEqual(entree.state, "waiting")

    def test_la_garde_d_etiquette_ne_se_leve_pas_par_le_contexte(self):
        """🔴 Le contexte d'un appel RPC est fourni par le CLIENT.

        La garde se levait sur une clé de contexte : l'acteur qu'elle visait
        pouvait la poser lui-même.
        """
        entree = self._entree()
        with self.assertRaises(UserError):
            entree.with_context(bf_waiting_rebaptise=True).write({"label": "Nom Complet"})
        with self.assertRaises(UserError):
            entree.with_context(bf_waiting_rebaptise=1).sudo().write({"label": "Nom Complet"})

    def test_une_conservation_de_mesures_nulle_est_refusee(self):
        from psycopg2 import IntegrityError
        from odoo.tools import mute_logger
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"):
            with self.env.cr.savepoint():
                self.salle.write({"stat_keep_months": 0})

    def test_la_purge_voit_aussi_les_salles_archivees(self):
        """🔴 `active_test` excluait justement les salles qu'on vient de fermer."""
        salle = self.env["bf.waiting.room"].create({"name": "Fermée pour de bon"})
        entree = self.env["bf.waiting.entry"].create({"room_id": salle.id})
        entree.action_terminer()
        entree.arrived_at = fields.Datetime.now() - timedelta(days=30)
        salle.active = False
        self.env["bf.waiting.room"]._cron_purger_presences()
        self.assertFalse(entree.exists(),
                         "une salle archivée ne garde pas ses lignes pour toujours")

    def test_la_configuration_regenere_le_jeton(self):
        gestion = self.env["res.users"].create({
            "name": "Gestion",
            "login": "gestion_qa",
            "groups_id": [(6, 0, [self.env.ref("bf_waiting_room.group_bf_waiting_manager").id])],
        })
        ancien = self.salle.access_token
        self.salle.with_user(gestion).action_regenerer_jeton()
        self.assertNotEqual(self.salle.access_token, ancien)

    def test_le_comptoir_ne_reecrit_pas_les_mesures(self):
        comptoir = self.env["res.users"].create({
            "name": "Comptoir 2",
            "login": "comptoir2_qa",
            "groups_id": [(6, 0, [self.env.ref("bf_waiting_room.group_bf_waiting_user").id])],
        })
        entree = self._entree()
        entree.action_terminer()
        stat = self.env["bf.waiting.stat"].search([("room_id", "=", self.salle.id)])
        with self.assertRaises(AccessError):
            stat.with_user(comptoir).write({"served_count": 99})

    def test_le_comptoir_ne_reecrit_pas_les_heures_par_la_bande(self):
        """Les heures et la mesure versée ne s'écrivent que par les gestes.

        Par RPC, le comptoir antidatait `started_at` avant « Terminer », ou
        remettait `stat_folded` à faux pour verser deux fois : l'attente
        affichée à l'écran public en était faussée.
        """
        comptoir = self.env["res.users"].create({
            "name": "Comptoir 3",
            "login": "comptoir3_qa",
            "groups_id": [(6, 0, [self.env.ref("bf_waiting_room.group_bf_waiting_user").id])],
        })
        entree = self._entree().with_user(comptoir)
        for vals in ({"started_at": fields.Datetime.now() - timedelta(hours=3)},
                     {"called_at": fields.Datetime.now()}, {"recall_count": 7},
                     {"stat_folded": True}, {"access_token": "x" * 24},
                     {"external_ref": "autre"}):
            with self.assertRaises(AccessError, msg=str(vals)):
                entree.write(vals)
        # Ni à la création : antidater puis « Terminer » revenait au même.
        Entree = self.env["bf.waiting.entry"].with_user(comptoir)
        for vals in ({"started_at": fields.Datetime.now() - timedelta(hours=3)},
                     {"called_at": fields.Datetime.now()}, {"stat_folded": True}):
            with self.assertRaises(AccessError, msg=str(vals)):
                Entree.create(dict(vals, room_id=self.salle.id))
        self.assertTrue(Entree.create({"room_id": self.salle.id, "external_ref": "pont-1"}))
        # Les gestes, eux, passent toujours, avec les droits de l'usager.
        entree.action_appeler()
        entree.action_absente()
        self.assertTrue(entree.sudo().stat_folded)
        with self.assertRaises(AccessError):
            entree.write({"stat_folded": False})
        entree.action_remettre_en_file()
        self.assertEqual((entree.recall_count, entree.called_at), (1, False))
        self.assertFalse(entree.sudo().stat_folded)
        entree.action_commencer()
        entree.action_terminer()
        self.assertEqual(entree.state, "done")
        self.assertTrue(entree.sudo().stat_folded)
        self.assertEqual(entree.sudo().write_uid, comptoir)
