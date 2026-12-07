# -*- coding: utf-8 -*-
"""Qui est déjà pris à cette heure (1.2.0).

Ce que coûtait l'absence de cette information : un aller-retour de courriels
(« es-tu libre jeudi ? ») pour une chose que la base savait déjà.

⚠️ Deux pièges sont mesurés ici plutôt que supposés.

1. Le masquage de ce module met `partner_ids` à `False` au niveau
   « disponibilité seulement ». Lire les invités de la rencontre concurrente
   rendrait donc vide, et l'on concluerait que personne n'est pris : le calcul
   passe par un agrégat sur `calendar.attendee`, qui répond à la seule question
   posée.
2. Un invité qui a refusé l'autre rencontre n'est pas pris, et une rencontre
   marquée « libre » n'occupe personne.
"""

from datetime import datetime, timedelta

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("bf_calendar_share", "post_install", "-at_install")
class TestColleguesOccupes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(
            cls.env.context, tracking_disable=True, tz="UTC"))
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.marie = Users.create({
            "name": "Marie Essai", "login": "essai.marie@test.invalid",
            "email": "essai.marie@test.invalid"})
        cls.jean = Users.create({
            "name": "Jean Essai", "login": "essai.jean@test.invalid",
            "email": "essai.jean@test.invalid"})
        cls.cliente = cls.env["res.partner"].create({
            "name": "Cliente Essai", "email": "cliente.essai@ailleurs.invalid"})
        cls.debut = datetime(2026, 12, 8, 14, 0, 0)
        cls.fin = datetime(2026, 12, 8, 15, 0, 0)

    def _event(self, invites, debut=None, fin=None, **vals):
        base = {
            "name": "Rencontre Essai",
            "start": debut or self.debut,
            "stop": fin or self.fin,
            "partner_ids": [Command.set(invites.ids)],
        }
        base.update(vals)
        return self.env["calendar.event"].with_context(
            no_mail_to_attendees=True, skip_nc_sync=True).create(base)

    # -- le cas de base ----------------------------------------------------

    def test_personne_d_occupe_quand_l_agenda_est_libre(self):
        rencontre = self._event(self.marie.partner_id + self.jean.partner_id)
        self.assertFalse(rencontre._bf_collegues_occupes())
        self.assertFalse(rencontre.bf_occupes_info)

    def test_un_collegue_pris_ailleurs_est_nomme(self):
        self._event(self.marie.partner_id, debut=self.debut + timedelta(minutes=30),
                    fin=self.fin + timedelta(minutes=30), name="Autre chose")
        rencontre = self._event(self.marie.partner_id + self.jean.partner_id)
        self.assertEqual(rencontre._bf_collegues_occupes(), self.marie.partner_id)
        self.assertEqual(rencontre.bf_occupes_info, "Marie Essai")

    def test_deux_collegues_pris_sont_tous_les_deux_nommes(self):
        self._event(self.marie.partner_id + self.jean.partner_id,
                    name="Autre chose")
        rencontre = self._event(self.marie.partner_id + self.jean.partner_id)
        self.assertEqual(rencontre._bf_collegues_occupes(),
                         self.marie.partner_id + self.jean.partner_id)
        for nom in ("Marie Essai", "Jean Essai"):
            self.assertIn(nom, rencontre.bf_occupes_info)

    # -- ce qui n'occupe pas ----------------------------------------------

    def test_une_rencontre_libre_n_occupe_personne(self):
        self._event(self.marie.partner_id, name="Bloc libre", show_as="free")
        rencontre = self._event(self.marie.partner_id)
        self.assertFalse(rencontre._bf_collegues_occupes())

    def test_un_invite_qui_a_refuse_n_est_pas_pris(self):
        autre = self._event(self.marie.partner_id, name="Refusée")
        autre.attendee_ids.filtered(
            lambda a: a.partner_id == self.marie.partner_id).state = "declined"
        rencontre = self._event(self.marie.partner_id)
        self.assertFalse(rencontre._bf_collegues_occupes())

    def test_la_rencontre_elle_meme_ne_s_occupe_pas(self):
        rencontre = self._event(self.marie.partner_id)
        self.assertFalse(rencontre._bf_collegues_occupes())

    def test_une_rencontre_qui_ne_chevauche_pas_n_occupe_pas(self):
        self._event(self.marie.partner_id, debut=self.fin,
                    fin=self.fin + timedelta(hours=1), name="Juste après")
        rencontre = self._event(self.marie.partner_id)
        self.assertFalse(rencontre._bf_collegues_occupes(),
                         "deux rencontres bout à bout ne se chevauchent pas")

    def test_une_rencontre_archivee_n_occupe_personne(self):
        autre = self._event(self.marie.partner_id, name="Archivée")
        autre.active = False
        rencontre = self._event(self.marie.partner_id)
        self.assertFalse(rencontre._bf_collegues_occupes())

    def test_une_cliente_externe_n_est_jamais_nommee(self):
        """On ne regarde que les collègues : l'agenda d'un client n'est pas ici."""
        self._event(self.cliente, name="Chez la cliente")
        rencontre = self._event(self.marie.partner_id + self.cliente)
        self.assertFalse(rencontre._bf_collegues_occupes())

    # -- le piège du masquage ---------------------------------------------

    def test_le_masquage_ne_cache_pas_l_occupation(self):
        """🔴 Le cœur de la fonction.

        Marie ne partage que sa disponibilité. Lire `partner_ids` de son autre
        rencontre rendrait `False` (le masquage de ce module), et un calcul
        naïf conclurait que personne n'est pris. L'agrégat, lui, répond.
        """
        self.marie.bf_calendar_share_default = "freebusy"
        autre = self._event(self.marie.partner_id, name="Son autre rencontre",
                            user_id=self.marie.id)
        rencontre = self._event(self.marie.partner_id + self.jean.partner_id,
                                user_id=self.jean.id)
        vu = rencontre.with_user(self.jean)
        self.env.invalidate_all()
        # Jean ne voit pas le titre de l'autre rencontre.
        # ⚠️ On mesure le COMPORTEMENT, pas le libellé : « Busy » est traduit
        # (« Occupé » sur une base française), et l'ancrer sur l'anglais ferait
        # échouer l'essai pour une raison qui n'a rien à voir avec le sujet.
        masque = autre.with_user(self.jean).display_name
        self.assertNotIn("Son autre rencontre", masque,
                         "le titre doit rester caché")
        # … mais il sait que Marie est prise.
        self.env.invalidate_all()
        self.assertIn("Marie Essai", vu.bf_occupes_info or "")

    def test_le_nom_de_l_autre_rencontre_n_est_jamais_rendu(self):
        self._event(self.marie.partner_id, name="Secret commercial Essai")
        rencontre = self._event(self.marie.partner_id)
        self.assertNotIn("Secret commercial", rencontre.bf_occupes_info or "")

    # -- robustesse --------------------------------------------------------

    def test_sans_heures_rien_n_est_calcule(self):
        rencontre = self._event(self.marie.partner_id)
        rencontre.invalidate_recordset()
        vide = rencontre.new({"partner_ids": [Command.set(self.marie.partner_id.ids)]})
        self.assertFalse(vide._bf_collegues_occupes())

    def test_sans_invite_interne_rien_n_est_calcule(self):
        rencontre = self._event(self.cliente)
        self.assertFalse(rencontre._bf_collegues_occupes())
