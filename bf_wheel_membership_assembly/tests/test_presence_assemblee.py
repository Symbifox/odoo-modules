# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.bf_membership_assembly.tests.common import AssemblyCase


@tagged("post_install", "-at_install")
class TestPresenceAssemblee(AssemblyCase):
    """Le code QR de la roue note la présence d'un membre à l'assemblée.

    Décor de `AssemblyCase` : Alice, Bruno, Francine, Gilles et Henri votent
    eux-mêmes ; l'Organisme Les Essais vote par Carole.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.public = cls.env.ref("base.public_user")

        def compte(partner, login):
            return new_test_user(
                cls.env, login=login, name=partner.name, partner_id=partner.id,
                groups="base.group_portal")

        cls.u_alice = compte(cls.alice, "alice-roue")
        cls.u_bruno = compte(cls.bruno, "bruno-roue")
        cls.u_carole = compte(cls.carole, "carole-roue")
        cls.u_ines = compte(cls.ines, "ines-roue")
        cls.animation = new_test_user(cls.env, login="animation-roue", groups="base.group_user")
        cls.manager = new_test_user(
            cls.env, login="resp-roue-et-membres",
            groups="base.group_user,bf_wheel.group_bf_wheel_manager,"
                   "bf_membership.group_membership_user")

    def setUp(self):
        super().setUp()
        self.assemblee = self._convened(proxy_allowed=True)
        self.roue = self.env["bf.wheel"].create({
            "name": "Tirage de l'AGA",
            "source": "presence",
            "assembly_id": self.assemblee.id,
        })
        self.roue.action_open_checkin()

    def inscrire(self, user, appareil):
        nom = "Personne Sans Compte" if user._is_public() else None
        return self.roue.sudo()._register_attendee(user=user, device_token=appareil, name=nom)

    def ligne(self, partner):
        return self._line(self.assemblee, partner)

    def notes(self, user, presence):
        return self.roue._checkin_values(user, presence)["notes"]

    # ------------------------------------------------------------------
    # Qui est noté présent
    # ------------------------------------------------------------------
    def test_un_membre_connecte_est_note_sur_place(self):
        self.assertEqual(self.ligne(self.alice).attendance, "absent")
        avant = self.assemblee.voice_count
        presence = self.inscrire(self.u_alice, "tel-alice")
        self.assertEqual(self.ligne(self.alice).attendance, "onsite")
        self.assertEqual(presence.voter_ids, self.ligne(self.alice))
        self.assertTrue(presence.is_member)
        self.assertEqual(self.assemblee.voice_count, avant + 1, "la voix compte au quorum")
        self.assertIn("code QR", self.assemblee.message_ids[:1].body,
                      "le fil de l'assemblée dit d'où vient la présence")
        self.assertEqual(self.notes(self.u_alice, presence)[0]["kind"], "success")

    def test_la_deleguee_d_une_organisation(self):
        presence = self.inscrire(self.u_carole, "tel-carole")
        ligne = self.ligne(self.member_org)
        self.assertEqual(ligne.representative_id, self.carole)
        self.assertEqual(ligne.attendance, "onsite")
        self.assertEqual(presence.voter_ids, ligne)

    def test_une_personne_sans_compte_compte_pour_le_tirage_seulement(self):
        avant = self.assemblee.voice_count
        presence = self.inscrire(self.public, "tel-x")
        self.assertFalse(presence.voter_ids)
        self.assertEqual(self.assemblee.voice_count, avant)
        notes = self.notes(self.public, presence)
        self.assertEqual(len(notes), 1)
        self.assertIn("Connectez-vous", notes[0]["text"])

    def test_un_compte_hors_de_la_liste(self):
        """Ines a un compte et une adhésion honoraire, sans droit de vote."""
        presence = self.inscrire(self.u_ines, "tel-ines")
        self.assertFalse(presence.voter_ids)
        self.assertIn("ne figure pas", self.notes(self.u_ines, presence)[0]["text"])
        self.assertEqual(len(self.roue._candidates()), 1, "elle est sur la roue quand même")

    def test_invitee_puis_connectee_est_notee(self):
        invitee = self.inscrire(self.public, "tel-alice")
        self.assertEqual(self.ligne(self.alice).attendance, "absent")
        connectee = self.inscrire(self.u_alice, "tel-alice")
        self.assertEqual(connectee, invitee)
        self.assertEqual(self.ligne(self.alice).attendance, "onsite")

    def test_un_second_scan_ne_retrace_rien(self):
        self.inscrire(self.u_alice, "tel-alice")
        messages = len(self.assemblee.message_ids)
        self.inscrire(self.u_alice, "tablette-alice")
        self.assertEqual(len(self.assemblee.message_ids), messages)

    # ------------------------------------------------------------------
    # Ce que le code ne touche pas
    # ------------------------------------------------------------------
    def test_une_procuration_reste(self):
        self._attend(self.assemblee, self.gilles)
        self.ligne(self.bruno).write({
            "attendance": "proxy", "proxy_holder_id": self.ligne(self.gilles).id})
        presence = self.inscrire(self.u_bruno, "tel-bruno")
        self.assertEqual(self.ligne(self.bruno).attendance, "proxy")
        self.assertFalse(presence.voter_ids)
        note = self.notes(self.u_bruno, presence)[0]
        self.assertEqual(note["kind"], "warning")
        self.assertIn("procuration", note["text"])

    def test_a_distance_reste(self):
        self._attend(self.assemblee, self.alice, mode="remote")
        presence = self.inscrire(self.u_alice, "tel-alice")
        self.assertEqual(self.ligne(self.alice).attendance, "remote")
        self.assertFalse(presence.voter_ids)

    def test_une_assemblee_en_brouillon_ne_recoit_rien(self):
        brouillon = self._assembly()
        self.roue.assembly_id = brouillon
        presence = self.inscrire(self.u_alice, "tel-alice")
        self.assertFalse(presence.voter_ids)
        self.assertFalse(brouillon.voter_ids.filtered(lambda v: v.attendance != "absent"))

    def test_une_assemblee_annulee_ne_recoit_rien(self):
        self.assemblee.action_cancel()
        presence = self.inscrire(self.u_alice, "tel-alice")
        self.assertFalse(presence.voter_ids)
        self.assertEqual(self.ligne(self.alice).attendance, "absent")

    # ------------------------------------------------------------------
    # Le retrait
    # ------------------------------------------------------------------
    def test_retirer_defait_la_presence_notee_par_le_code(self):
        presence = self.inscrire(self.u_alice, "tel-alice")
        presence.with_user(self.animation).action_remove()
        self.assertEqual(self.ligne(self.alice).attendance, "absent")
        self.assertIn("retirée", self.assemblee.message_ids[:1].body)
        presence.with_user(self.animation).action_restore()
        self.assertEqual(self.ligne(self.alice).attendance, "onsite")

    def test_retirer_ne_defait_pas_ce_que_le_secretariat_a_corrige(self):
        presence = self.inscrire(self.u_alice, "tel-alice")
        self.ligne(self.alice).attendance = "remote"
        presence.with_user(self.animation).action_remove()
        self.assertEqual(self.ligne(self.alice).attendance, "remote")

    def test_retirer_ne_touche_pas_une_presence_du_secretariat(self):
        self._attend(self.assemblee, self.alice)
        presence = self.inscrire(self.u_alice, "tel-alice")
        self.assertFalse(presence.voter_ids, "le code n'a rien noté : elle était déjà là")
        presence.with_user(self.animation).action_remove()
        self.assertEqual(self.ligne(self.alice).attendance, "onsite")

    def test_remettre_ne_ramene_pas_une_absence_du_secretariat(self):
        """🔴 La personne est partie et le secrétariat l'a notée absente :
        « Retirer » puis « Remettre » ne la ramène pas au quorum."""
        presence = self.inscrire(self.u_alice, "tel-alice")
        self.ligne(self.alice).attendance = "absent"
        presence.with_user(self.animation).action_remove()
        presence.with_user(self.animation).action_restore()
        self.assertEqual(self.ligne(self.alice).attendance, "absent")

    def test_inscrite_a_deux_roues_de_la_meme_assemblee(self):
        presence = self.inscrire(self.u_alice, "tel-alice")
        autre = self.env["bf.wheel"].create({
            "name": "Second tirage", "source": "presence", "assembly_id": self.assemblee.id})
        autre.action_open_checkin()
        autre.sudo()._register_attendee(user=self.u_alice, device_token="tel-alice")
        presence.with_user(self.animation).action_remove()
        self.assertEqual(self.ligne(self.alice).attendance, "onsite",
                         "encore inscrite au second tirage : elle est dans la salle")
        # 🔴 Puis retirée du second tirage aussi : plus inscrite nulle part, sa
        # présence est défaite (la ligne est passée à la sœur restée en jeu).
        soeur = autre.with_context(active_test=False).attendee_ids
        soeur.with_user(self.animation).action_remove()
        self.assertEqual(self.ligne(self.alice).attendance, "absent")

    def test_un_lot_qui_reprend_une_deja_retiree(self):
        """Alice est retirée (absente), puis le secrétariat la remet sur place à
        la main. Un retrait en lot qui reprend sa ligne grisée ne la défait pas :
        ce retrait-là n'a rien retiré d'elle."""
        presence = self.inscrire(self.u_alice, "tel-alice")
        autre = self.inscrire(self.u_bruno, "tel-bruno")
        presence.with_user(self.animation).action_remove()
        self.ligne(self.alice).attendance = "onsite"
        (presence | autre).with_user(self.animation).with_context(active_test=False).action_remove()
        self.assertEqual(self.ligne(self.alice).attendance, "onsite")
        self.assertEqual(self.ligne(self.bruno).attendance, "absent")

    def test_une_soeur_deja_retiree_ne_retient_pas_la_presence(self):
        presence = self.inscrire(self.u_alice, "tel-alice")
        autre = self.env["bf.wheel"].create({
            "name": "Second tirage", "source": "presence", "assembly_id": self.assemblee.id})
        autre.action_open_checkin()
        soeur = autre.sudo()._register_attendee(user=self.u_alice, device_token="tel-alice")
        soeur.with_user(self.animation).action_remove()
        # Depuis la liste des présences, qui porte `active_test: False`.
        presence.with_user(self.animation).with_context(active_test=False).action_remove()
        self.assertEqual(self.ligne(self.alice).attendance, "absent")

    def test_la_page_annonce_la_note_avant_le_bouton(self):
        valeurs = self.roue._checkin_values(self.u_alice, self.env["bf.wheel.attendee"])
        self.assertEqual(valeurs["etat"], "confirm")
        self.assertIn("SUR PLACE", valeurs["confirm_notes"][0]["text"])
        valeurs = self.roue._checkin_values(self.u_ines, self.env["bf.wheel.attendee"])
        self.assertFalse(valeurs["confirm_notes"], "hors de la liste : rien à annoncer")

    def test_lier_une_assemblee_demande_le_droit_de_l_ecrire(self):
        responsable_roue = new_test_user(
            self.env, login="resp-roue-sans-membres",
            groups="base.group_user,bf_wheel.group_bf_wheel_manager")
        with self.assertRaises(AccessError):
            self.env["bf.wheel"].with_user(responsable_roue).create({
                "name": "Roue hors droit", "source": "presence", "assembly_id": self.assemblee.id})
        # Ni en liant après coup une roue créée sans assemblée.
        sans = self.env["bf.wheel"].with_user(responsable_roue).create(
            {"name": "Roue sans assemblée", "source": "presence"})
        with self.assertRaises(AccessError):
            sans.write({"assembly_id": self.assemblee.id})
        # 🔴 Ni par une valeur par défaut du contexte, que l'ORM ajoute après `vals`.
        with self.assertRaises(AccessError):
            self.env["bf.wheel"].with_user(responsable_roue).with_context(
                default_assembly_id=self.assemblee.id).create({
                    "name": "Roue hors droit", "source": "presence"})

    def test_une_roue_inscrite_ne_change_pas_d_assemblee(self):
        self.inscrire(self.public, "tel-x")
        autre = self._convened()
        with self.assertRaises(UserError):
            self.roue.with_user(self.manager).write({"assembly_id": autre.id})

    def test_retirer_un_mandataire_le_sort_de_la_roue_seulement(self):
        """Un mandataire ne redevient pas absent (la liste le refuserait) : il
        sort de la roue, sa présence reste, et un retrait en lot n'échoue pas."""
        presence = self.inscrire(self.u_alice, "tel-alice")
        autre = self.inscrire(self.public, "tel-x")
        self.ligne(self.bruno).write({
            "attendance": "proxy", "proxy_holder_id": self.ligne(self.alice).id})
        (presence | autre).with_user(self.animation).action_remove()
        self.assertFalse(presence.active)
        self.assertFalse(autre.active)
        self.assertEqual(self.ligne(self.alice).attendance, "onsite")
        self.assertIn("porte des procurations", self.assemblee.message_ids[:1].body)

    # ------------------------------------------------------------------
    # L'écran
    # ------------------------------------------------------------------
    def test_l_ecran_compte_les_membres_et_le_quorum(self):
        # Un membre et DEUX personnes qui n'en sont pas : un compte qui compterait
        # le mauvais groupe tomberait aussi sur 1 avec une seule (vu par mutation).
        self.inscrire(self.u_alice, "tel-alice")
        self.inscrire(self.public, "tel-x")
        self.inscrire(self.u_ines, "tel-ines")
        data = self.roue.get_display_data()["presence"]
        self.assertEqual(data["count"], 3)
        self.assertIn("1 membre votant", data["lines"])
        self.assertTrue(any(ligne.startswith("quorum") for ligne in data["lines"]))

    def test_sans_assemblee_la_roue_ne_change_pas(self):
        self.roue.assembly_id = False
        presence = self.inscrire(self.u_alice, "tel-alice")
        self.assertFalse(presence.voter_ids)
        self.assertEqual(self.ligne(self.alice).attendance, "absent")
        self.assertEqual(self.roue.get_display_data()["presence"]["lines"], [])
