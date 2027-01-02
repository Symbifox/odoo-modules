# -*- coding: utf-8 -*-
"""Les gestes : « est-ce que je lui ai déjà souhaité ? »."""

from datetime import date, datetime, timedelta
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.bf_celebrations.models import celebration_gesture
from odoo.addons.bf_celebrations.models.celebration_gesture import (
    PARAM_CURSEUR, plier, texte_ecrit,
)


class MontageGestes(TransactionCase):
    """Le montage commun, sans essai : les deux classes d'essais en héritent."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        groupe = cls.env.ref("base.group_user")
        cls.moi = cls.env["res.users"].create({
            "name": "Rosalie Gendron", "login": "cel_g_moi@example.test",
            "email": "cel_g_moi@example.test",
            "groups_id": [(6, 0, [groupe.id])],
            "tz": "America/Toronto",
        })
        cls.collegue = cls.env["res.users"].create({
            "name": "Édouard Pelletier", "login": "cel_g_col@example.test",
            "email": "cel_g_col@example.test",
            "groups_id": [(6, 0, [groupe.id])],
        })
        cls.cliente = cls.env["res.partner"].create({
            "name": "Annabelle Forget", "email": "annabelle@client.example"})
        cls.client2 = cls.env["res.partner"].create({
            "name": "Maxime Charest", "email": "maxime@client.example"})
        cls.robot = cls.env["res.partner"].create({
            "name": "Avis", "email": "no-reply@fournisseur.example"})
        cls.nouvel_an = cls.env.ref("bf_celebrations.gesture_occasion_new_year")
        cls.fetes = cls.env.ref("bf_celebrations.gesture_occasion_holidays")
        cls.anniversaire = cls.env.ref("bf_celebrations.gesture_occasion_birthday")
        # Un fil où écrire : le contact lui-même, qui a un chatter.
        cls.fil = cls.cliente
        cls.Occ = cls.env["bf.celebration.gesture.occasion"]
        cls.Geste = cls.env["bf.celebration.gesture"]
        cls.note = cls.env.ref("mail.mt_note")
        cls.commentaire = cls.env.ref("mail.mt_comment")

    def _curseur_au_bout(self):
        self.env.cr.execute("SELECT COALESCE(MAX(id), 0) FROM mail_message")
        self.env["ir.config_parameter"].sudo().set_param(
            PARAM_CURSEUR, self.env.cr.fetchone()[0])

    def _message(self, body, auteur, destinataires, quand, **valeurs):
        vals = {
            "model": "res.partner",
            "res_id": self.fil.id,
            "message_type": "email",
            "subtype_id": self.commentaire.id,
            "body": body,
            "author_id": auteur.id,
            "partner_ids": [(6, 0, destinataires.ids)],
            "date": quand,
        }
        vals.update(valeurs)
        return self.env["mail.message"].sudo().create(vals)

    def _gestes(self, **domaine):
        return self.Geste.sudo().search(
            [(k, "=", v) for k, v in domaine.items()])

    def _ecrire_recemment(self, partenaire):
        """Un courriel sans vœu, daté de maintenant : la personne entre dans
        l'auditoire (« les gens à qui j'ai écrit »)."""
        self._message("<p>Voici le suivi.</p>", self.moi.partner_id, partenaire,
                      datetime.now())



@tagged("post_install", "-at_install", "bf_celebrations")
class TestGestes(MontageGestes):

    # ------------------------------------------------------------------
    # Lire ce que l'auteur a écrit
    # ------------------------------------------------------------------

    def test_plier_ignore_casse_accents_et_ligatures(self):
        self.assertEqual(plier("Meilleurs Vœux, BONNE ANNÉE"), "meilleurs voeux, bonne annee")

    def test_texte_cite_marque_par_odoo_est_retire(self):
        body = ('<div>Merci pour le fichier.</div>'
                '<div data-o-mail-quote="1">Bonne année à toi aussi!</div>')
        self.assertNotIn("bonne annee", texte_ecrit(body))
        self.assertIn("merci pour le fichier", texte_ecrit(body))

    def test_blockquote_est_retire(self):
        body = '<p>Bien reçu.</p><blockquote>Happy new year!</blockquote>'
        self.assertNotIn("happy new year", texte_ecrit(body))

    def test_ce_qui_suit_a_ecrit_est_retire(self):
        body = ("<p>Parfait, merci!</p><p>Le vendredi 1 janvier 2027 à 5 h 26, "
                "Alex &lt;a@example.test&gt; a écrit :</p><p>Bonne année!</p>")
        texte = texte_ecrit(body)
        self.assertIn("parfait", texte)
        self.assertNotIn("bonne annee", texte)

    def test_ce_qui_suit_wrote_est_retire(self):
        body = ("<p>Thanks!</p><p>On Thu, Dec 31, 2026 at 9:00 AM Ann "
                "&lt;a@example.test&gt; wrote:</p><p>Happy New Year!</p>")
        self.assertNotIn("happy new year", texte_ecrit(body))

    def test_formule_a_frontiere_de_mot(self):
        """« bonne fête » (l'anniversaire) ne se lit pas dans « bonnes fêtes »."""
        self.assertFalse(self.anniversaire._reconnait(plier("Bonnes fêtes à toute l'équipe")))
        self.assertTrue(self.anniversaire._reconnait(plier("Bonne fête Annabelle!")))
        self.assertTrue(self.fetes._reconnait(plier("Bonnes fêtes à toute l'équipe")))
        # La frontière de GAUCHE : « abonné fête » plié donne « abonne fete ».
        self.assertFalse(self.anniversaire._reconnait(plier("Notre abonné fête ses dix ans")))

    # ------------------------------------------------------------------
    # Période et saison
    # ------------------------------------------------------------------

    def test_periode_qui_enjambe_le_31_decembre(self):
        occ = self.nouvel_an
        self.assertTrue(occ._dans_la_periode(date(2026, 12, 20)))
        self.assertTrue(occ._dans_la_periode(date(2027, 1, 31)))
        self.assertFalse(occ._dans_la_periode(date(2027, 2, 1)))
        self.assertFalse(occ._dans_la_periode(date(2026, 12, 14)))

    def test_saison_est_l_annee_de_la_fin(self):
        self.assertEqual(self.nouvel_an._saison(date(2026, 12, 28)), 2027)
        self.assertEqual(self.nouvel_an._saison(date(2027, 1, 5)), 2027)
        self.assertEqual(self.fetes._saison(date(2026, 12, 24)), 2026)
        self.assertEqual(self.anniversaire._saison(date(2027, 6, 3)), 2027)
        felic = self.env.ref("bf_celebrations.gesture_occasion_congratulations")
        self.assertFalse(felic._saison(date(2027, 6, 3)))

    # ------------------------------------------------------------------
    # Détection
    # ------------------------------------------------------------------

    def test_un_voeu_ecrit_devient_un_geste(self):
        self._curseur_au_bout()
        msg = self._message("<p>Merci, et bonne année!</p>", self.moi.partner_id,
                            self.cliente, datetime(2027, 1, 2, 15, 0))
        self.Occ._cron_detecter()
        geste = self._gestes(user_id=self.moi.id, partner_id=self.cliente.id,
                             occasion_id=self.nouvel_an.id)
        self.assertEqual(len(geste), 1)
        self.assertEqual(geste.direction, "given")
        self.assertEqual(geste.season, 2027)
        self.assertEqual(geste.origin, "auto")
        self.assertEqual(geste.channel, "email")
        self.assertEqual(geste.message_id, msg)

    def test_un_deuxieme_voeu_de_la_saison_ne_double_pas(self):
        self._curseur_au_bout()
        self._message("<p>Bonne année!</p>", self.moi.partner_id, self.cliente,
                      datetime(2026, 12, 28, 15, 0))
        self.Occ._cron_detecter()
        self._message("<p>Encore bonne année!</p>", self.moi.partner_id, self.cliente,
                      datetime(2027, 1, 3, 15, 0))
        self.Occ._cron_detecter()
        self.assertEqual(len(self._gestes(
            user_id=self.moi.id, partner_id=self.cliente.id,
            occasion_id=self.nouvel_an.id, direction="given")), 1)

    def test_un_voeu_cite_ne_compte_pas(self):
        self._curseur_au_bout()
        self._message('<p>Bien reçu.</p><div data-o-mail-quote="1">Bonne année!</div>',
                      self.moi.partner_id, self.cliente, datetime(2027, 1, 2))
        self.Occ._cron_detecter()
        self.assertFalse(self._gestes(user_id=self.moi.id, partner_id=self.cliente.id))

    def test_une_note_interne_ne_compte_pas(self):
        self._curseur_au_bout()
        self._message("<p>Penser à lui souhaiter bonne année</p>", self.moi.partner_id,
                      self.cliente, datetime(2027, 1, 2),
                      message_type="comment", subtype_id=self.note.id)
        self.Occ._cron_detecter()
        self.assertFalse(self._gestes(user_id=self.moi.id))

    def test_hors_periode_rien(self):
        self._curseur_au_bout()
        self._message("<p>Bonne année fiscale!</p>", self.moi.partner_id, self.cliente,
                      datetime(2027, 6, 2))
        self.Occ._cron_detecter()
        self.assertFalse(self._gestes(occasion_id=self.nouvel_an.id, user_id=self.moi.id))

    def test_le_sujet_d_une_reponse_ne_compte_pas(self):
        self._curseur_au_bout()
        self._message("<p>Voici le fichier.</p>", self.moi.partner_id, self.cliente,
                      datetime(2027, 1, 2), subject="Re: Bonne année 2027!")
        self.Occ._cron_detecter()
        self.assertFalse(self._gestes(user_id=self.moi.id))
        self._message("<p>Une pensée pour toi.</p>", self.moi.partner_id, self.client2,
                      datetime(2027, 1, 2), subject="Bonne année 2027!")
        self.Occ._cron_detecter()
        self.assertTrue(self._gestes(user_id=self.moi.id, partner_id=self.client2.id))

    def test_un_message_coche_les_fetes_et_le_nouvel_an(self):
        self._curseur_au_bout()
        self._message("<p>Joyeuses fêtes et bonne année!</p>", self.moi.partner_id,
                      self.cliente, datetime(2026, 12, 22))
        self.Occ._cron_detecter()
        occasions = self._gestes(user_id=self.moi.id, partner_id=self.cliente.id).occasion_id
        self.assertEqual(occasions, self.nouvel_an | self.fetes)

    def test_un_voeu_recu_sur_un_fil_suivi(self):
        self._curseur_au_bout()
        self.fil.message_subscribe(partner_ids=self.moi.partner_id.ids)
        self._message("<p>Bonne année Rosalie!</p>", self.client2,
                      self.env["res.partner"], datetime(2027, 1, 2))
        self.Occ._cron_detecter()
        geste = self._gestes(user_id=self.moi.id, partner_id=self.client2.id)
        self.assertEqual(geste.direction, "received")
        self.assertFalse(self._gestes(user_id=self.collegue.id))

    def test_un_automate_ne_souhaite_rien(self):
        self._curseur_au_bout()
        self.fil.message_subscribe(partner_ids=self.moi.partner_id.ids)
        self._message("<p>Happy new year from all of us!</p>", self.robot,
                      self.moi.partner_id, datetime(2027, 1, 2))
        self.Occ._cron_detecter()
        self.assertFalse(self._gestes(partner_id=self.robot.id))

    def test_une_reponse_automatique_ne_souhaite_rien(self):
        self._curseur_au_bout()
        self.fil.message_subscribe(partner_ids=self.moi.partner_id.ids)
        self._message("<p>Je suis absente. Joyeuses fêtes et bonne année!</p>",
                      self.client2, self.env["res.partner"], datetime(2026, 12, 28),
                      subject="Réponse automatique : Suivi du dossier")
        self._message("<p>Absent jusqu'au 5 janvier. Bonne année!</p>",
                      self.moi.partner_id, self.cliente, datetime(2026, 12, 28),
                      subject="Automatic reply: your request")
        self.Occ._cron_detecter()
        self.assertFalse(self._gestes(user_id=self.moi.id))

    def test_un_voeu_recu_sans_abonne_revient_au_responsable(self):
        """Un courriel archivé sans abonné interne (le cas de `bf.email`) :
        le vœu revient à l'usager du champ `user_id` de l'enregistrement."""
        self._curseur_au_bout()
        # 🔴 Dans cet ordre : poser `user_id` abonne l'usager au fil, et l'essai
        # passait alors par les abonnés sans jamais éprouver le repli.
        self.fil.user_id = self.moi
        self.fil.message_unsubscribe(partner_ids=self.fil.message_partner_ids.ids)
        self.assertFalse(self.fil.message_partner_ids)
        self._message("<p>Bonne année Rosalie!</p>", self.client2,
                      self.env["res.partner"], datetime(2027, 1, 2))
        self.Occ._cron_detecter()
        geste = self._gestes(user_id=self.moi.id, partner_id=self.client2.id)
        self.assertEqual(geste.direction, "received")

    def test_la_saisie_a_la_main_gagne(self):
        self.Geste.with_user(self.moi).create({
            "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id,
            "date": date(2027, 1, 1), "channel": "in_person",
        })
        self._curseur_au_bout()
        self._message("<p>Bonne année!</p>", self.moi.partner_id, self.cliente,
                      datetime(2027, 1, 2))
        self.Occ._cron_detecter()
        geste = self._gestes(user_id=self.moi.id, partner_id=self.cliente.id,
                             occasion_id=self.nouvel_an.id)
        self.assertEqual(len(geste), 1)
        self.assertEqual(geste.channel, "in_person")

    def test_le_curseur_avance(self):
        self._curseur_au_bout()
        msg = self._message("<p>Rien.</p>", self.moi.partner_id, self.cliente,
                            datetime(2027, 1, 2))
        self.Occ._cron_detecter()
        self.assertEqual(self.Occ._lire_curseur(), msg.id)

    # ------------------------------------------------------------------
    # Chacun ses gestes
    # ------------------------------------------------------------------

    def test_un_collegue_ne_voit_pas_mes_gestes(self):
        geste = self.Geste.with_user(self.moi).create({
            "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id,
            "date": date(2027, 1, 1),
        })
        self.assertFalse(self.Geste.with_user(self.collegue).search([("id", "=", geste.id)]))
        with self.assertRaises(AccessError):
            geste.with_user(self.collegue).read(["partner_id"])

    def test_un_administrateur_non_plus(self):
        geste = self.Geste.with_user(self.moi).create({
            "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id,
            "date": date(2027, 1, 1),
        })
        admin = self.env.ref("base.user_admin")
        self.assertFalse(self.Geste.with_user(admin).search([("id", "=", geste.id)]))

    # ------------------------------------------------------------------
    # Le tableau, la liste, la fiche
    # ------------------------------------------------------------------

    def test_a_souhaiter_moins_deja_souhaite_et_ignore(self):
        self._ecrire_recemment(self.cliente | self.client2 | self.robot)
        occ = self.nouvel_an.with_user(self.moi).with_context(bf_gesture_today="2027-01-02")
        a_souhaiter, _r, _g = occ._listes()
        self.assertIn(self.cliente.id, a_souhaiter)
        self.assertIn(self.client2.id, a_souhaiter)
        self.Geste.with_user(self.moi).create({
            "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id,
            "date": date(2027, 1, 2),
        })
        self.cliente.with_user(self.moi).with_context(
            bf_gesture_occasion_id=self.nouvel_an.id, bf_gesture_today="2027-01-02",
        ).action_bf_gesture_skip()  # déjà souhaitée : un « ignoré » de plus ne gêne pas
        self.client2.with_user(self.moi).with_context(
            bf_gesture_occasion_id=self.nouvel_an.id, bf_gesture_today="2027-01-02",
        ).action_bf_gesture_skip()
        a_souhaiter, _r, _g = occ._listes()
        self.assertNotIn(self.cliente.id, a_souhaiter)
        self.assertNotIn(self.client2.id, a_souhaiter)
        self.assertIn(self.robot.id, a_souhaiter)
        occ.invalidate_recordset()
        self.assertEqual(occ.given_count, 1)

    def test_la_liste_ouverte_se_relit_a_chaque_rechargement(self):
        """Le domaine de l'action se réévalue : un contact marqué en sort."""
        self._ecrire_recemment(self.cliente | self.client2)
        occ = self.nouvel_an.with_user(self.moi).with_context(bf_gesture_today="2027-01-02")
        action = occ.action_to_greet()
        Contacts = self.env["res.partner"].with_user(self.moi).with_context(
            **action["context"], bf_gesture_today="2027-01-02")
        self.assertEqual(Contacts.search(action["domain"]), self.cliente | self.client2)
        self.client2.with_user(self.moi).with_context(
            bf_gesture_occasion_id=self.nouvel_an.id, bf_gesture_today="2027-01-02",
        ).action_bf_gesture_skip()
        self.assertEqual(Contacts.search(action["domain"]), self.cliente)
        a_rendre = occ.action_to_return()
        self.assertFalse(self.env["res.partner"].with_user(self.moi).with_context(
            **a_rendre["context"], bf_gesture_today="2027-01-02").search(a_rendre["domain"]))

    def test_la_liste_d_un_collegue_est_la_sienne(self):
        self._ecrire_recemment(self.cliente)
        occ = self.nouvel_an.with_user(self.collegue).with_context(bf_gesture_today="2027-01-02")
        a_souhaiter, _r, _g = occ._listes()
        self.assertNotIn(self.cliente.id, a_souhaiter)

    def test_a_rendre(self):
        self.Geste.sudo().create({
            "user_id": self.moi.id, "partner_id": self.client2.id,
            "occasion_id": self.nouvel_an.id, "direction": "received",
            "date": date(2027, 1, 2),
        })
        occ = self.nouvel_an.with_user(self.moi).with_context(bf_gesture_today="2027-01-03")
        _s, a_rendre, _g = occ._listes()
        self.assertEqual(a_rendre, [self.client2.id])

    def test_bandeau_de_la_fiche(self):
        contact = self.cliente.with_user(self.moi).with_context(bf_gesture_today="2027-01-02")
        self.assertIn("not greeted yet", contact.bf_gesture_banner)
        self.Geste.with_user(self.moi).create({
            "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id,
            "date": date(2027, 1, 2), "channel": "phone",
        })
        contact.invalidate_recordset()
        self.assertIn("greeted on 2027-01-02 (Phone call)", contact.bf_gesture_banner)
        self.assertEqual(contact.bf_gesture_count, 1)
        # Le collègue ne voit pas mon geste : pour lui, rien n'est fait.
        vu_par_lui = self.cliente.with_user(self.collegue).with_context(
            bf_gesture_today="2027-01-02")
        self.assertIn("not greeted yet", vu_par_lui.bf_gesture_banner)
        self.assertEqual(vu_par_lui.bf_gesture_count, 0)

    def test_pas_de_bandeau_hors_periode(self):
        contact = self.cliente.with_user(self.moi).with_context(bf_gesture_today="2027-06-02")
        self.assertFalse(contact.bf_gesture_banner)

    def test_le_nom_d_une_occasion_est_echappe(self):
        """Le bandeau ne rend pas le nom du contact ; celui de l'occasion, oui,
        et il se saisit en configuration."""
        self.Geste.with_user(self.moi).create({
            "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id,
            "date": date(2027, 1, 2),
        })
        self.nouvel_an.sudo().name = "<i>New Year</i>"
        contact = self.cliente.with_user(self.moi).with_context(bf_gesture_today="2027-01-02")
        self.assertNotIn("<i>", str(contact.bf_gesture_banner))
        self.assertIn("&lt;i&gt;", str(contact.bf_gesture_banner))

    def test_un_doublon_a_la_main_est_refuse(self):
        self.Geste.with_user(self.moi).create({
            "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id,
            "date": date(2027, 1, 2),
        })
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.Geste.with_user(self.moi).create({
                "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id,
                "date": date(2027, 1, 20),
            })


@tagged("post_install", "-at_install", "bf_celebrations")
class TestGestesCasLimites(MontageGestes):
    """Les cas limites de la propriété, du curseur et des formules."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.felicitations = cls.env.ref("bf_celebrations.gesture_occasion_congratulations")

    # Le `user_id` d'autrui
    def test_on_ne_cree_pas_au_nom_d_un_collegue(self):
        self.Geste.with_user(self.moi).create({
            "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id,
            "date": date(2027, 1, 2),
        })
        # Que le collègue ait ou non le geste, la réponse est la même : le
        # geste est le sien, sans erreur qui trahirait celui de l'autre.
        geste = self.Geste.with_user(self.collegue).create({
            "user_id": self.moi.id, "partner_id": self.cliente.id,
            "occasion_id": self.nouvel_an.id, "date": date(2027, 1, 2),
        })
        self.assertEqual(geste.user_id, self.collegue)
        with self.assertRaises(AccessError):
            geste.with_user(self.collegue).write({"user_id": self.moi.id})

    # Un message qui plante n'arrête ni le lot ni le curseur
    def test_un_message_qui_plante_est_saute(self):
        self._curseur_au_bout()
        self._message("<p>PLANTE bonne année</p>", self.moi.partner_id, self.cliente,
                      datetime(2027, 1, 2))
        dernier = self._message("<p>Bonne année!</p>", self.moi.partner_id, self.client2,
                                datetime(2027, 1, 2))
        vrai = celebration_gesture.texte_ecrit

        def piege(body):
            if "PLANTE" in str(body):
                raise RuntimeError("corps illisible")
            return vrai(body)
        with patch.object(celebration_gesture, "texte_ecrit", side_effect=piege), \
                mute_logger("odoo.addons.bf_celebrations.models.celebration_gesture"):
            self.Occ._cron_detecter()
        self.assertTrue(self._gestes(user_id=self.moi.id, partner_id=self.client2.id))
        self.assertFalse(self._gestes(user_id=self.moi.id, partner_id=self.cliente.id))
        self.assertEqual(self.Occ._lire_curseur(), dernier.id)

    # Une occasion sans année revient autant qu'il le faut
    def test_une_occasion_sans_annee_revient(self):
        for jour in (date(2025, 3, 4), date(2027, 5, 6)):
            self.Geste.with_user(self.moi).create({
                "partner_id": self.cliente.id, "occasion_id": self.felicitations.id,
                "date": jour,
            })
        self.assertEqual(len(self._gestes(user_id=self.moi.id, partner_id=self.cliente.id)), 2)

    def test_une_occasion_sans_annee_detectee_deux_fois(self):
        self.felicitations.sudo().auto_detect = True
        self._curseur_au_bout()
        self._message("<p>Félicitations pour le poste!</p>", self.moi.partner_id, self.cliente,
                      datetime(2027, 3, 4, 15))
        self._message("<p>Encore félicitations!</p>", self.moi.partner_id, self.cliente,
                      datetime(2027, 3, 4, 16))
        self._message("<p>Félicitations pour le prix!</p>", self.moi.partner_id, self.cliente,
                      datetime(2027, 9, 9, 15))
        self.Occ._cron_detecter()
        gestes = self._gestes(user_id=self.moi.id, partner_id=self.cliente.id,
                              occasion_id=self.felicitations.id)
        self.assertEqual(sorted(gestes.mapped("date")), [date(2027, 3, 4), date(2027, 9, 9)])

    # Le curseur absent n'est pas le curseur 0
    def test_sans_curseur_on_repart_de_quarante_cinq_jours(self):
        """Félicitations, sans période : l'essai ne dépend pas du jour où il roule."""
        self.felicitations.sudo().auto_detect = True
        self.env["ir.config_parameter"].sudo().search([("key", "=", PARAM_CURSEUR)]).unlink()
        msg = self._message("<p>Félicitations!</p>", self.moi.partner_id, self.cliente,
                            datetime.now() - timedelta(days=1))
        self.Occ._cron_detecter()
        self.assertGreaterEqual(self.Occ._lire_curseur(), msg.id)
        self.assertTrue(self._gestes(user_id=self.moi.id, partner_id=self.cliente.id,
                                     occasion_id=self.felicitations.id))

    def test_le_curseur_zero_est_une_valeur(self):
        param = self.env["ir.config_parameter"].sudo()
        param.set_param(PARAM_CURSEUR, "0")
        self.assertEqual(self.Occ._lire_curseur(), 0)
        param.set_param(PARAM_CURSEUR, "n'importe quoi")
        with mute_logger("odoo.addons.bf_celebrations.models.celebration_gesture"):
            self.assertIsNone(self.Occ._lire_curseur())
        param.search([("key", "=", PARAM_CURSEUR)]).unlink()
        self.assertIsNone(self.Occ._lire_curseur())
        self.Occ._ecrire_curseur(42)
        self.assertEqual(self.Occ._lire_curseur(), 42)

    # Un message validé après le passage du curseur
    def test_un_message_valide_en_retard_est_relu(self):
        msg = self._message("<p>Bonne année!</p>", self.moi.partner_id, self.cliente,
                            datetime(2027, 1, 2))
        self._message("<p>Rien.</p>", self.moi.partner_id, self.client2, datetime(2027, 1, 2))
        self._curseur_au_bout()
        self.assertGreater(self.Occ._lire_curseur(), msg.id)
        self.Occ._cron_detecter()
        self.assertTrue(self._gestes(user_id=self.moi.id, partner_id=self.cliente.id))

    # Des formules trop larges
    def test_les_formules_qui_ne_souhaitent_rien(self):
        self.assertFalse(self.anniversaire._reconnait(plier("Bonne fête nationale à tous!")))
        self.assertFalse(self.anniversaire._reconnait(plier("Bonne fête des mères")))
        self.assertTrue(self.anniversaire._reconnait(
            plier("Bonne fête nationale, et bonne fête Annabelle!")))
        self.assertFalse(self.nouvel_an._reconnait(plier("Nos tarifs pour la nouvelle année")))
        self.assertFalse(self.nouvel_an._reconnait(plier("Our plans for the new year")))
        self.assertTrue(self.nouvel_an._reconnait(plier("Belle nouvelle année à vous!")))

    # L'anniversaire d'un collègue n'est pas gardé
    def test_l_anniversaire_d_un_collegue_n_est_pas_garde(self):
        self._curseur_au_bout()
        self._message("<p>Bonne fête!</p>", self.moi.partner_id,
                      self.collegue.partner_id | self.cliente, datetime(2027, 6, 3, 15))
        self.Occ._cron_detecter()
        self.assertFalse(self._gestes(partner_id=self.collegue.partner_id.id))
        self.assertTrue(self._gestes(user_id=self.moi.id, partner_id=self.cliente.id,
                                     occasion_id=self.anniversaire.id))

    def test_un_voeu_d_anniversaire_recu_ne_va_pas_aux_abonnes(self):
        self._curseur_au_bout()
        self.fil.message_subscribe(partner_ids=(self.moi | self.collegue).partner_id.ids)
        self._message("<p>Joyeux anniversaire Rosalie!</p>", self.client2,
                      self.moi.partner_id, datetime(2027, 6, 3, 15))
        self.Occ._cron_detecter()
        self.assertTrue(self._gestes(user_id=self.moi.id, partner_id=self.client2.id))
        self.assertFalse(self._gestes(user_id=self.collegue.id))

    def test_un_voeu_d_anniversaire_recu_sans_destinataire_va_au_responsable(self):
        """Sans période, seuls les destinataires directs comptent ; un courriel
        archivé (`bf.email`) n'en a aucun d'interne : le responsable reste."""
        self._curseur_au_bout()
        self.fil.user_id = self.moi
        self.fil.message_unsubscribe(partner_ids=self.fil.message_partner_ids.ids)
        self._message("<p>Joyeux anniversaire Rosalie!</p>", self.client2,
                      self.env["res.partner"], datetime(2027, 6, 3, 15))
        self.Occ._cron_detecter()
        geste = self._gestes(user_id=self.moi.id, partner_id=self.client2.id,
                             occasion_id=self.anniversaire.id)
        self.assertEqual(geste.direction, "received")

    # Mineurs
    def test_une_citation_a_la_racine_est_retiree(self):
        self.assertNotIn("bonne annee",
                         texte_ecrit('<div data-o-mail-quote="1">Bonne année à vous!</div>'))

    def test_le_jour_se_lit_dans_le_fuseau_de_l_auteur(self):
        """31 décembre 19 h 30 à Montréal = 1er janvier 0 h 30 UTC : c'est un
        vœu des Fêtes 2026, pas rien."""
        self._curseur_au_bout()
        self._message("<p>Joyeuses fêtes!</p>", self.moi.partner_id, self.cliente,
                      datetime(2027, 1, 1, 0, 30))
        self.Occ._cron_detecter()
        geste = self._gestes(user_id=self.moi.id, partner_id=self.cliente.id,
                             occasion_id=self.fetes.id)
        self.assertEqual((geste.date, geste.season), (date(2026, 12, 31), 2026))

    def test_le_sujet_repris_du_nom_de_l_enregistrement_ne_compte_pas(self):
        self._curseur_au_bout()
        self._message("<p>Voici le calendrier.</p>", self.moi.partner_id, self.cliente,
                      datetime(2027, 1, 2), subject="Envoi des vœux — Bonne année 2027",
                      record_name="Envoi des vœux — Bonne année 2027")
        self.Occ._cron_detecter()
        self.assertFalse(self._gestes(user_id=self.moi.id))


@tagged("post_install", "-at_install", "bf_celebrations")
class TestGestesLienEtSaisons(MontageGestes):
    """Les cas limites du lien au courriel, des saisons et des citations."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.felicitations = cls.env.ref("bf_celebrations.gesture_occasion_congratulations")

    # Un `message_id` fabriqué livrait le nom de n'importe quel document
    def test_on_ne_lie_pas_un_message_a_la_main(self):
        secret = self.env["mail.message"].sudo().create({
            "model": "res.partner", "res_id": self.client2.id, "body": "x",
            "message_type": "comment", "record_name": "Dossier confidentiel",
        })
        geste = self.Geste.with_user(self.moi).create({
            "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id,
            "date": date(2027, 1, 2), "message_id": secret.id, "origin": "auto",
        })
        self.assertFalse(geste.message_id)
        self.assertEqual(geste.origin, "manual")
        with self.assertRaises(AccessError):
            geste.with_user(self.moi).write({"message_id": secret.id})
        # Réécrire sa propre valeur n'est pas changer de main (un import le fait).
        geste.with_user(self.moi).write({"user_id": self.moi.id, "note": "ok"})
        self.assertEqual(geste.note, "ok")

    # Le doublon clair aussi en écriture
    def test_un_doublon_par_ecriture_est_refuse(self):
        for jour in (date(2027, 1, 2), date(2026, 1, 2)):
            self.Geste.with_user(self.moi).create({
                "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id, "date": jour,
            })
        ancien = self._gestes(user_id=self.moi.id, date=date(2026, 1, 2))
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            ancien.with_user(self.moi).write({"date": date(2027, 1, 3)})

    # Rendre une occasion annuelle fusionne les gestes d'une même saison
    def test_rendre_une_occasion_annuelle_fusionne_les_doublons(self):
        for jour, note in ((date(2027, 9, 9), "prix"), (date(2027, 3, 4), "poste")):
            self.Geste.with_user(self.moi).create({
                "partner_id": self.cliente.id, "occasion_id": self.felicitations.id,
                "date": jour, "note": note,
            })
        self.Geste.with_user(self.collegue).create({
            "partner_id": self.cliente.id, "occasion_id": self.felicitations.id,
            "date": date(2027, 5, 5),
        })
        self.felicitations.sudo().write({"yearly": True})
        self.env.flush_all()
        mien = self._gestes(user_id=self.moi.id, occasion_id=self.felicitations.id)
        self.assertEqual((len(mien), mien.date, mien.season), (1, date(2027, 3, 4), 2027))
        self.assertEqual(mien.note, "poste\nprix")
        self.assertEqual(len(self._gestes(user_id=self.collegue.id,
                                          occasion_id=self.felicitations.id)), 1)

    def test_avancer_la_periode_fusionne_les_doublons(self):
        """Un geste du 10 décembre 2026, avant la période (saison 2026), et un
        du 2 janvier 2027 : avancer le début au 1er décembre les met tous deux
        en 2027. Le plus ancien reste."""
        for jour in (date(2026, 12, 10), date(2027, 1, 2)):
            self.Geste.with_user(self.moi).create({
                "partner_id": self.cliente.id, "occasion_id": self.nouvel_an.id, "date": jour,
            })
        self.nouvel_an.sudo().write({"start_day": 1})
        self.env.flush_all()
        geste = self._gestes(user_id=self.moi.id, occasion_id=self.nouvel_an.id)
        self.assertEqual((len(geste), geste.date, geste.season), (1, date(2026, 12, 10), 2027))

    # Outlook pose un repère, et le courriel d'avant le SUIT
    def test_une_reponse_outlook_ne_compte_que_le_haut(self):
        corps = (
            "<div>Merci, c'est noté.</div><div id='appendonsend'></div><hr/>"
            "<div id='divRplyFwdMsg'><b>De :</b> Rosalie<br/><b>Envoyé :</b> 30 déc.</div>"
            "<div>Bonjour,</div><div>Bonne année à toute l'équipe!</div>"
        )
        texte = texte_ecrit(corps)
        self.assertIn("merci", texte)
        self.assertNotIn("bonne annee", texte)
        emboite = ("<div><p>Bonne année à vous aussi!</p>"
                   "<div><div id='divRplyFwdMsg'>De : X</div><p>Joyeuses fêtes</p></div>"
                   "<p>encore cité</p></div>")
        texte = texte_ecrit(emboite)
        self.assertIn("bonne annee", texte)
        self.assertNotIn("joyeuses", texte)
        self.assertNotIn("encore", texte)

    # Les annonces et les sujets voisins
    def test_les_bilans_et_les_sujets_voisins(self):
        self.assertFalse(self.nouvel_an._reconnait(plier("2026 a été une bonne année pour nous")))
        self.assertFalse(self.nouvel_an._reconnait(
            plier("Meilleurs vœux de succès dans tes nouvelles fonctions")))
        self.assertTrue(self.nouvel_an._reconnait(plier("Meilleurs vœux pour 2027!")))
        self.assertFalse(self.anniversaire._reconnait(plier("Bonne fête de Noël!")))
        self.assertFalse(self.fetes._reconnait(
            plier("Pendant les célébrations de fin d'année, nos bureaux seront fermés")))
        # Le vrai vœu ne doit pas tomber avec le faux.
        self.assertTrue(self.fetes._reconnait(
            plier("Bonne fin de semaine et bonnes célébrations de fin d'année!")))
        self._curseur_au_bout()
        self._message("<p>Bonne année, et voici le rapport.</p>", self.moi.partner_id,
                      self.cliente, datetime(2027, 1, 2), subject="Absentéisme : rapport")
        self.Occ._cron_detecter()
        self.assertTrue(self._gestes(user_id=self.moi.id, partner_id=self.cliente.id))

    # Le responsable doit pouvoir lire l'enregistrement
    def test_le_responsable_qui_ne_lit_pas_n_a_rien(self):
        Occ = self.Occ.sudo()
        internes = self.moi | self.collegue
        self.fil.user_id = self.moi
        self.assertEqual(Occ._responsable(self.fil._name, self.fil.id, internes), {self.moi})
        with patch.object(type(self.env[self.fil._name]), "has_access", return_value=False):
            self.assertEqual(Occ._responsable(self.fil._name, self.fil.id, internes), set())
