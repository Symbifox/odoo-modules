# -*- coding: utf-8 -*-
from datetime import timedelta
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from ..models.bf_wheel import BfWheel


@tagged("post_install", "-at_install")
class TestPresence(TransactionCase):
    """La roue qui tire parmi les personnes qui ont scanné son code QR.

    La page publique appelle `_register_attendee` en sudo : ces essais l'appellent
    comme elle, avec l'usager réel de la requête en argument.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.roue = cls.env["bf.wheel"].create({
            "name": "Tirage de l'assemblée",
            "source": "presence",
        })
        cls.roue.action_open_checkin()
        cls.public = cls.env.ref("base.public_user")
        cls.employe = new_test_user(
            cls.env, login="employe-presence", name="Rosalie Gagnon", groups="base.group_user")
        cls.membre = new_test_user(
            cls.env, login="membre-presence", name="Kwame Mensah", groups="base.group_portal")

    def inscrire(self, roue=None, user=None, appareil="appareil-a", **noms):
        roue = (roue or self.roue).sudo()
        user = user or self.public
        nom = None
        if user._is_public():
            nom = roue._guest_name(**noms)
        return roue._register_attendee(user=user, device_token=appareil, name=nom)

    # ------------------------------------------------------------------
    # Le nom d'une personne sans compte
    # ------------------------------------------------------------------
    def test_prenom_et_nom_par_defaut(self):
        self.assertEqual(self.roue.guest_identity, "full_name",
                         "prénom et nom par défaut")
        presence = self.inscrire(first_name="  Léa ", last_name="Tremblay  Roy")
        self.assertEqual(presence.name, "Léa Tremblay Roy",
                         "les blancs en trop partent, à l'intérieur comme aux bords")
        self.assertEqual(presence.kind, "guest")
        self.assertFalse(presence.user_id)

    def test_prenom_et_nom_sont_exiges(self):
        with self.assertRaises(UserError):
            self.inscrire(first_name="Léa", last_name="  ")
        with self.assertRaises(UserError):
            self.inscrire(first_name="", last_name="Tremblay")

    def test_pseudonyme(self):
        self.roue.guest_identity = "pseudonym"
        presence = self.inscrire(pseudonym="Renard bleu", first_name="Ignoré")
        self.assertEqual(presence.name, "Renard bleu")
        with self.assertRaises(UserError):
            self.inscrire(appareil="appareil-b", pseudonym=" ")

    def test_un_nom_trop_long_est_refuse(self):
        with self.assertRaises(UserError):
            self.inscrire(first_name="A" * 40, last_name="B" * 40)

    # ------------------------------------------------------------------
    # Les portes fermées
    # ------------------------------------------------------------------
    def test_inscriptions_fermees(self):
        self.roue.action_close_checkin()
        with self.assertRaises(UserError):
            self.inscrire(first_name="Léa", last_name="Tremblay")
        jeton = self.roue.checkin_token
        self.assertTrue(jeton, "fermer garde le jeton")
        self.roue.action_open_checkin()
        self.assertNotEqual(self.roue.checkin_token, jeton,
                            "rouvrir change le code : la photo de l'an passé n'inscrit personne")

    def test_sans_temoin_pas_d_inscription(self):
        """🔴 Sans témoin, la garde de l'appareil ne voit rien."""
        with self.assertRaises(UserError):
            self.roue.sudo()._register_attendee(user=self.public, device_token=False, name="Léa T")
        self.assertFalse(self.roue.attendee_ids)

    def test_une_roue_a_segments_ne_prend_pas_d_inscription(self):
        roue = self.env["bf.wheel"].create({"name": "Segments", "source": "manual"})
        roue.action_open_checkin()
        with self.assertRaises(UserError):
            self.inscrire(roue=roue, first_name="Léa", last_name="Tremblay")

    # ------------------------------------------------------------------
    # Les doublons
    # ------------------------------------------------------------------
    def test_un_appareil_une_inscription(self):
        premiere = self.inscrire(first_name="Léa", last_name="Tremblay")
        seconde = self.inscrire(first_name="Ami", last_name="Absent")
        self.assertEqual(seconde, premiere, "le même appareil rend la première inscription")
        self.assertEqual(len(self.roue.attendee_ids), 1)
        self.assertEqual(premiere.name, "Léa Tremblay", "le second nom n'a rien remplacé")

    def test_un_compte_une_inscription_sur_deux_appareils(self):
        a = self.inscrire(user=self.membre, appareil="telephone")
        b = self.inscrire(user=self.membre, appareil="tablette")
        self.assertEqual(a, b)
        self.assertEqual(a.kind, "user")
        self.assertEqual(a.name, "Kwame Mensah", "une personne connectée entre sous son nom")

    def test_l_empreinte_seule_est_gardee(self):
        presence = self.inscrire(appareil="secret-du-temoin", first_name="Léa", last_name="T")
        self.assertNotEqual(presence.device_hash, "secret-du-temoin")
        self.assertEqual(presence.device_hash, BfWheel._device_hash("secret-du-temoin"))

    def test_invitee_puis_connectee_sur_le_meme_appareil(self):
        """La garde de l'appareil ne doit pas bloquer pour toujours la personne
        qui s'est inscrite sans compte, puis s'est connectée."""
        invitee = self.inscrire(first_name="K", last_name="M")
        connectee = self.inscrire(user=self.membre)
        self.assertEqual(connectee, invitee, "la même part, pas une seconde")
        self.assertEqual(connectee.kind, "user")
        self.assertEqual(connectee.user_id, self.membre)
        self.assertEqual(connectee.name, "Kwame Mensah")
        self.assertEqual(len(self.roue.attendee_ids), 1)

    def test_un_second_compte_sur_le_meme_appareil(self):
        premiere = self.inscrire(user=self.membre)
        seconde = self.inscrire(user=self.employe)
        self.assertEqual(seconde, premiere, "un appareil inscrit une seule personne")
        self.assertEqual(premiere.user_id, self.membre, "et ne change pas de titulaire")
        valeurs = self.roue._checkin_values(self.employe, premiere)
        self.assertEqual(valeurs["etat"], "other")

    def test_une_course_entre_deux_touches(self):
        """🔴 Deux requêtes simultanées : la base refuse la seconde, et la route
        rend la première au lieu d'une erreur 500."""
        premiere = self.inscrire(first_name="Léa", last_name="Tremblay")
        vide = self.env["bf.wheel.attendee"]
        with patch.object(BfWheel, "_find_attendee", side_effect=[vide, premiere]), \
                mute_logger("odoo.sql_db"):
            rendue = self.roue.sudo()._register_attendee(
                user=self.public, device_token="appareil-a", name="Léa Tremblay")
        self.assertEqual(rendue, premiere)
        self.assertEqual(len(self.roue.attendee_ids), 1)
        # La transaction reste utilisable après le refus de la contrainte.
        self.assertTrue(self.env["bf.wheel"].search_count([]))

    def test_une_course_que_l_instantane_ne_voit_pas(self):
        """En vraie concurrence, l'instantané de la seconde requête ne voit pas la
        ligne de la première : l'erreur d'unicité remonte, la transaction reste
        utilisable, et la route redirige vers la page (essai HTTP)."""
        self.inscrire(first_name="Léa", last_name="Tremblay")
        vide = self.env["bf.wheel.attendee"]
        with patch.object(BfWheel, "_find_attendee", side_effect=[vide, vide]), \
                mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError):
            self.roue.sudo()._register_attendee(
                user=self.public, device_token="appareil-a", name="Léa Tremblay")
        self.assertEqual(len(self.roue.attendee_ids), 1)

    def test_un_contexte_ne_remet_pas_une_retiree_au_tirage(self):
        """🔴 Le tirage ne dépend d'aucune clé de contexte : `active_test: False`
        venu d'un appel RPC ne remet pas une présence retirée sur la roue."""
        retiree = self.inscrire(first_name="Léa", last_name="Tremblay")
        self.inscrire(appareil="appareil-b", first_name="Noé", last_name="Côté")
        retiree.action_remove()
        roue = self.roue.with_context(active_test=False)
        noms = [c["label"] for c in roue._candidates_from_presence()]
        self.assertEqual(noms, ["Noé Côté"])
        self.assertEqual(roue._presence_display()["count"], 1)

    def test_le_plafond_compte_les_seules_presences_en_jeu(self):
        self.roue.checkin_limit = 1
        self.inscrire(first_name="Faux", last_name="Nom").action_remove()
        self.inscrire(appareil="appareil-b", first_name="Noé", last_name="Côté")
        with self.assertRaisesRegex(UserError, "complet"):
            self.inscrire(appareil="appareil-c", first_name="Trop", last_name="Tard")

    def test_le_plafond(self):
        self.roue.checkin_limit = 2
        self.inscrire(first_name="Léa", last_name="Tremblay")
        self.inscrire(appareil="appareil-b", first_name="Noé", last_name="Côté")
        with self.assertRaisesRegex(UserError, "complet"):
            self.inscrire(appareil="appareil-c", first_name="Trop", last_name="Tard")
        # Rescanner d'un appareil déjà inscrit rend son inscription, plafond ou non.
        self.assertEqual(self.inscrire(first_name="X", last_name="Y").name, "Léa Tremblay")
        self.roue.checkin_limit = 0
        self.inscrire(appareil="appareil-c", first_name="Enfin", last_name="Là")
        self.assertEqual(len(self.roue.attendee_ids), 3)

    # ------------------------------------------------------------------
    # Personne n'inscrit à la main
    # ------------------------------------------------------------------
    def test_ni_creation_ni_modification_a_la_main(self):
        """Même un responsable de la roue, et l'administrateur livré (uid 2, qui
        n'est PAS le superutilisateur), n'ajoutent ni ne renomment une présence."""
        presence = self.inscrire(first_name="Léa", last_name="Tremblay")
        responsable = new_test_user(
            self.env, login="resp-presence",
            groups="base.group_user,bf_wheel.group_bf_wheel_manager")
        for qui in (responsable, self.env.ref("base.user_admin")):
            Attendee = self.env["bf.wheel.attendee"].with_user(qui)
            # ⚠️ `AccessError` hérite de `UserError` : sans la garde, l'absence de droit
            # de création refuserait aussi, et l'essai passerait sans la voir. Mesuré
            # par mutation. Le message dit que c'est bien la garde qui refuse.
            with self.assertRaisesRegex(UserError, "code QR de la roue"):
                Attendee.create({"wheel_id": self.roue.id, "name": "Faux", "kind": "guest"})
            with self.assertRaises(UserError):
                presence.with_user(qui).write({"name": "Autre nom"})
        self.assertEqual(presence.name, "Léa Tremblay")

    def test_un_employe_ne_vide_pas_la_liste(self):
        self.inscrire(first_name="Léa", last_name="Tremblay")
        with self.assertRaises(AccessError):
            self.roue.with_user(self.employe).action_clear_attendees()
        with self.assertRaises(AccessError):
            self.roue.with_user(self.employe).action_open_checkin()

    # ------------------------------------------------------------------
    # L'animation retire, et remet
    # ------------------------------------------------------------------
    def test_retirer_sort_de_la_roue_et_bloque_l_appareil(self):
        presence = self.inscrire(first_name="Ami", last_name="Absent")
        self.inscrire(appareil="appareil-b", first_name="Léa", last_name="Tremblay")
        presence.with_user(self.employe).action_remove()
        self.assertFalse(presence.active)
        self.assertEqual(presence.removed_by_id, self.employe)
        self.assertEqual([c["label"] for c in self.roue._candidates()], ["Léa Tremblay"])
        # Rescanner depuis le même appareil ne défait pas le retrait.
        encore = self.inscrire(first_name="Ami", last_name="Absent")
        self.assertEqual(encore, presence)
        self.assertFalse(encore.active)
        self.assertEqual(self.roue._checkin_values(self.public, encore)["etat"], "removed")
        presence.with_user(self.employe).action_restore()
        self.assertTrue(presence.active)
        self.assertEqual(len(self.roue._candidates()), 2)

    def test_le_portail_ne_retire_personne(self):
        presence = self.inscrire(first_name="Léa", last_name="Tremblay")
        with self.assertRaises(AccessError):
            presence.with_user(self.membre).action_remove()

    # ------------------------------------------------------------------
    # Le tirage
    # ------------------------------------------------------------------
    def test_tirage_parmi_les_presents(self):
        a = self.inscrire(first_name="Léa", last_name="Tremblay")
        self.inscrire(appareil="appareil-b", first_name="Noé", last_name="Côté")
        self.roue.remove_drawn = True
        with patch.object(type(self.env["bf.wheel"]), "_draw_index", return_value=0):
            resultat = self.roue.action_spin()
        spin = self.env["bf.wheel.spin"].browse(resultat["spin_id"])
        self.assertEqual(spin.winner_label, "Léa Tremblay")
        self.assertEqual(spin.attendee_id, a, "le registre dit quelle présence est sortie")
        self.assertEqual(spin.source, "presence")
        self.assertTrue(a.drawn, "la roue retire ses gagnants")
        self.assertEqual([c["label"] for c in self.roue._candidates()], ["Noé Côté"])
        self.roue.action_reset_drawn()
        self.assertFalse(a.drawn)
        self.assertEqual(len(self.roue._candidates()), 2)

    def test_deux_homonymes_font_deux_parts(self):
        self.inscrire(first_name="Marie", last_name="Roy")
        self.inscrire(appareil="appareil-b", first_name="Marie", last_name="Roy")
        self.assertEqual([c["label"] for c in self.roue._candidates()], ["Marie Roy", "Marie Roy"])

    # ------------------------------------------------------------------
    # Le code QR et l'écran
    # ------------------------------------------------------------------
    def test_jeton_et_adresse(self):
        roue = self.env["bf.wheel"].create({"name": "Neuve", "source": "presence"})
        self.assertFalse(roue.checkin_token)
        self.assertFalse(roue.checkin_url)
        roue.action_open_checkin()
        self.assertGreaterEqual(len(roue.checkin_token), 20)
        self.assertEqual(roue.checkin_url, "%s/roue/%s" % (roue.get_base_url(), roue.checkin_token))
        self.assertNotEqual(roue.checkin_token, self.roue.checkin_token)

    def test_vider_change_le_jeton(self):
        self.inscrire(first_name="Léa", last_name="Tremblay")
        ancien = self.roue.checkin_token
        self.roue.action_clear_attendees()
        self.assertFalse(self.roue.with_context(active_test=False).attendee_ids)
        self.assertNotEqual(self.roue.checkin_token, ancien,
                            "une photo du code d'hier n'inscrit personne aujourd'hui")

    def test_l_ecran_recoit_le_code_seulement_ouvert(self):
        self.inscrire(first_name="Léa", last_name="Tremblay")
        data = self.roue.get_display_data()
        self.assertEqual(data["presence"]["count"], 1)
        self.assertEqual(data["presence"]["url"], self.roue.checkin_url)
        self.assertEqual([c["label"] for c in data["candidates"]], ["Léa Tremblay"])
        self.roue.action_close_checkin()
        data = self.roue.get_display_data()
        self.assertFalse(data["presence"]["url"], "inscriptions fermées : plus de code à l'écran")
        self.assertFalse(data["presence"]["open"])

    def test_une_roue_a_segments_n_a_pas_de_presence(self):
        roue = self.env["bf.wheel"].create({
            "name": "Segments", "segment_ids": [(0, 0, {"name": "Un"})]})
        self.assertFalse(roue.get_display_data()["presence"])

    def test_les_etats_de_la_page(self):
        valeurs = self.roue._checkin_values(self.public, self.env["bf.wheel.attendee"])
        self.assertEqual(valeurs["etat"], "form")
        self.assertEqual(self.roue._checkin_values(self.membre, self.env["bf.wheel.attendee"])["etat"],
                         "confirm", "une personne connectée confirme, elle ne remplit rien")
        presence = self.inscrire(first_name="Léa", last_name="Tremblay")
        self.assertEqual(self.roue._checkin_values(self.public, presence)["etat"], "registered")
        self.assertEqual(self.roue._checkin_values(self.membre, presence)["etat"], "confirm",
                         "inscrite sans compte, puis connectée : elle peut confirmer sous son compte")
        self.roue.action_close_checkin()
        self.assertEqual(self.roue._checkin_values(self.public, presence)["etat"], "registered",
                         "fermer n'efface pas ce qu'une personne a déjà fait")
        self.assertEqual(
            self.roue._checkin_values(self.public, self.env["bf.wheel.attendee"])["etat"], "closed")

    # ------------------------------------------------------------------
    # L'élagage
    # ------------------------------------------------------------------
    def test_l_elagage_efface_la_liste_au_delai(self):
        presence = self.inscrire(first_name="Léa", last_name="Tremblay")
        self.env.cr.execute(
            "UPDATE bf_wheel_attendee SET create_date = %s WHERE id = %s",
            (fields.Datetime.now() - timedelta(days=91), presence.id))
        presence.invalidate_recordset()
        jeune = self.inscrire(appareil="appareil-b", first_name="Noé", last_name="Côté")
        self.env["bf.wheel.spin"]._gc_claims()
        self.assertFalse(presence.exists(), "au délai, le nom part")
        self.assertTrue(jeune.exists(), "avant le délai, il reste")

    def test_l_elagage_efface_le_nom_du_gagnant(self):
        """🔴 Sur une roue de présences, le gagnant est le nom d'une personne de la
        salle, et la page lui promet qu'il s'efface au délai."""
        self.inscrire(first_name="Léa", last_name="Tremblay")
        spin = self.env["bf.wheel.spin"].browse(self.roue.action_spin()["spin_id"])
        self.assertEqual(spin.winner_label, "Léa Tremblay")
        self.env.cr.execute("UPDATE bf_wheel_spin SET date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(days=91), spin.id))
        spin.invalidate_recordset()
        self.env["bf.wheel.spin"]._gc_claims()
        self.assertTrue(spin.purged)
        self.assertEqual(spin.winner_label, "Présence n° 1")
        self.assertFalse(spin.candidates)

    def test_l_elagage_garde_le_gagnant_d_une_roue_a_segments(self):
        roue = self.env["bf.wheel"].create({
            "name": "Segments", "segment_ids": [(0, 0, {"name": "Café"})]})
        spin = self.env["bf.wheel.spin"].browse(roue.action_spin()["spin_id"])
        self.env.cr.execute("UPDATE bf_wheel_spin SET date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(days=91), spin.id))
        spin.invalidate_recordset()
        self.env["bf.wheel.spin"]._gc_claims()
        self.assertEqual(spin.winner_label, "Café", "un segment n'est pas une personne")

    def test_a_zero_rien_ne_s_efface(self):
        self.roue.claim_retention_days = 0
        presence = self.inscrire(first_name="Léa", last_name="Tremblay")
        self.env.cr.execute(
            "UPDATE bf_wheel_attendee SET create_date = %s WHERE id = %s",
            (fields.Datetime.now() - timedelta(days=900), presence.id))
        self.env["bf.wheel.spin"]._gc_claims()
        self.assertTrue(presence.exists())
