# -*- coding: utf-8 -*-
"""Catégories de livraison, blocs et fréquence biquotidienne."""
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests.common import tagged

from .common import FluxCase


class LivraisonCase(FluxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Les abonnements déjà en base (une base d'essai peut être une copie)
        # ne livrent rien pendant l'essai, et ne programment aucun réveil.
        cls.env["bf.flux.preference"].search([]).write({"frequence": "aucun"})
        cls.u_atelier.tz = "Pacific/Auckland"
        cls.liste_a = cls.env["bf.flux.liste"].create({
            "name": "Liste A", "source_ids": [(6, 0, cls.src_defense.ids)],
            "user_ids": [(6, 0, cls.u_atelier.ids)]})
        cls.liste_b = cls.env["bf.flux.liste"].create({
            "name": "Liste B", "source_ids": [(6, 0, cls.src_aero.ids)],
            "user_ids": [(6, 0, cls.u_atelier.ids)]})
        cls.cat = cls.env["bf.flux.categorie"].create({
            "name": "Essai détaillé", "code": "essai_detaille",
            "bloc_ids": [(0, 0, {"sequence": 1, "bloc": "entete"}),
                         (0, 0, {"sequence": 2, "bloc": "top"}),
                         (0, 0, {"sequence": 3, "bloc": "cartes"}),
                         (0, 0, {"sequence": 4, "bloc": "pied"})]})

    def _element(self, titre, source, **kw):
        return self.env["bf.flux.element"].create(dict({
            "titre": titre, "cle": f"cle-{titre}", "lien": f"https://exemple.test/{len(titre)}",
            "resume": f"Chapeau de {titre}.", "source_ids": [(6, 0, source.ids)],
            "date_publication": fields.Datetime.now()}, **kw))

    def _retenir(self, liste, titre, **kw):
        source = liste.source_ids[:1]
        return self.env["bf.flux.retenue"].create(dict({
            "liste_id": liste.id, "element_id": self._element(titre, source).id,
            "motifs": "toute la source"}, **kw))

    def _pref(self, liste, **vals):
        pref = self.env["bf.flux.preference"]._flux_preference(liste, self.u_atelier)
        pref.write(vals)
        return pref

    def _envoyer(self):
        avant = self.env["mail.mail"].search([])
        self.env["bf.flux.preference"]._cron_resume()
        return (self.env["mail.mail"].search([]) - avant).filtered(
            lambda m: self.u_atelier.partner_id in m.recipient_ids)


@tagged("post_install", "-at_install")
class TestCategories(LivraisonCase):

    def test_sans_categorie_le_resume_simple(self):
        self._retenir(self.liste_a, "Premier titre")
        mail = self._envoyer()
        self.assertEqual(len(mail), 1)
        self.assertIn("Vos flux : ", mail.subject)
        self.assertIn("Premier titre", mail.body_html)
        self.assertIn("Voici ce que", mail.body_html)

    def test_une_livraison_par_categorie(self):
        self._retenir(self.liste_a, "Titre de A")
        self._retenir(self.liste_b, "Titre de B")
        self._pref(self.liste_b, categorie_id=self.cat.id)
        mails = self._envoyer()
        self.assertEqual(len(mails), 2, "résumé simple pour A, catégorie d'essai pour B")
        detaille = mails.filtered(lambda m: "Essai détaillé" in m.subject)
        self.assertIn("Titre de B", detaille.body_html)
        self.assertNotIn("Titre de A", detaille.body_html)
        self.assertIn("Chapeau de Titre de B", detaille.body_html, "les cartes portent le chapeau")
        self.assertIn("À lire en premier", detaille.body_html)
        self.assertNotIn("&lt;", detaille.body_html)

    def test_deux_listes_meme_categorie_un_courriel(self):
        self._retenir(self.liste_a, "Titre de A")
        self._retenir(self.liste_b, "Titre de B")
        self._pref(self.liste_a, categorie_id=self.cat.id)
        self._pref(self.liste_b, categorie_id=self.cat.id)
        mail = self._envoyer()
        self.assertEqual(len(mail), 1)
        self.assertIn("Titre de A", mail.body_html)
        self.assertIn("Titre de B", mail.body_html)

    def test_rien_a_dire_rien_ne_part(self):
        self._pref(self.liste_a, categorie_id=self.cat.id)
        self.assertFalse(self._envoyer().filtered(lambda m: "Essai" in m.subject))
        self.cat.envoyer_si_vide = True
        self._pref(self.liste_a, dernier_envoi=False)
        mail = self._envoyer().filtered(lambda m: "Essai" in m.subject)
        self.assertEqual(len(mail), 1, "un bulletin à heure fixe dit « rien de neuf »")

    def test_frequence_non_permise(self):
        self.cat.write({"permet_biquotidien": False})
        with self.assertRaises(ValidationError):
            self._pref(self.liste_a, categorie_id=self.cat.id, frequence="biquotidien")

    def test_liste_non_permise(self):
        self.cat.liste_ids = self.liste_b
        with self.assertRaises(ValidationError):
            self._pref(self.liste_a, categorie_id=self.cat.id)

    def test_nature_des_sujets(self):
        concurrent = self.env["bf.flux.sujet"].create({
            "name": "Concurrent Inc", "liste_id": self.liste_a.id, "nature": "concurrent"})
        client = self.env["bf.flux.sujet"].create({
            "name": "Client Ltée", "liste_id": self.liste_a.id, "nature": "client"})
        self._retenir(self.liste_a, "Le concurrent lance", sujet_ids=[(6, 0, concurrent.ids)])
        self._retenir(self.liste_a, "Le client grandit", sujet_ids=[(6, 0, client.ids)])
        self._retenir(self.liste_a, "Sans sujet")
        self.cat.write({"nature_sujet": "concurrent", "regroupement": "sujet"})
        self._pref(self.liste_a, categorie_id=self.cat.id)
        mail = self._envoyer()
        self.assertIn("Le concurrent lance", mail.body_html)
        self.assertNotIn("Le client grandit", mail.body_html)
        self.assertNotIn("Sans sujet", mail.body_html)
        self.assertIn("Concurrent Inc", mail.body_html, "le groupe porte le nom du sujet")

    def test_les_sujets_qui_retiennent_sont_gardes(self):
        sujet = self.env["bf.flux.sujet"].create({"name": "Lockheed Martin", "liste_id": self.liste_a.id})
        autre = self.env["bf.flux.sujet"].create({"name": "Bombardier", "liste_id": self.liste_a.id})
        elem = self._element("Lockheed Martin ouvre une usine", self.src_defense)
        retenue = self.liste_a._flux_evaluer(elem)
        self.assertEqual(retenue.sujet_ids, sujet)
        self.assertNotIn(autre, retenue.sujet_ids)

    def test_un_bloc_sans_gabarit_se_tait(self):
        self._retenir(self.liste_a, "Titre de A")
        self._pref(self.liste_a, categorie_id=self.cat.id)
        Categorie = type(self.env["bf.flux.categorie"])
        original = Categorie._flux_gabarits_blocs

        def sans_top(s):
            g = original(s)
            g["top"] = "bf_flux.gabarit_qui_n_existe_pas"
            return g
        with patch.object(Categorie, "_flux_gabarits_blocs", sans_top):
            mail = self._envoyer()
        self.assertIn("Titre de A", mail.body_html)
        self.assertNotIn("À lire en premier", mail.body_html)

    def test_une_livraison_cassee_ne_bloque_pas_les_autres(self):
        self._retenir(self.liste_a, "Titre de A")
        self._retenir(self.liste_b, "Titre de B")
        pref_b = self._pref(self.liste_b, categorie_id=self.cat.id)
        Categorie = type(self.env["bf.flux.categorie"])
        original = Categorie._flux_rendre

        def casse(s, *a, **kw):
            if s.code == "essai_detaille":
                raise ValueError("bloc cassé")
            return original(s, *a, **kw)
        with patch.object(Categorie, "_flux_rendre", casse), \
                self.assertLogs("odoo.addons.bf_flux.models.flux_preference", level="ERROR"):
            mail = self._envoyer()
        self.assertEqual(len(mail), 1)
        self.assertIn("Titre de A", mail.body_html, "le résumé simple part quand même")
        self.assertFalse(pref_b.dernier_envoi, "la livraison cassée sera reprise")

    def test_apercu_reserve_a_la_gestion(self):
        from odoo.exceptions import AccessError
        with self.assertRaises(AccessError):
            self.cat.with_user(self.u_atelier).action_apercu()

    def test_apercu_n_envoie_ni_ne_marque(self):
        self._retenir(self.liste_a, "Titre de A")
        pref = self._pref(self.liste_a, categorie_id=self.cat.id)
        avant = self.env["mail.mail"].search_count([])
        action = self.cat.with_user(self.u_gestion).action_apercu()
        self.assertIn("Titre de A", str(action["context"]["default_corps"]))
        self.assertEqual(self.env["mail.mail"].search_count([]), avant)
        self.assertFalse(pref.dernier_envoi)


@tagged("post_install", "-at_install")
class TestBiquotidien(LivraisonCase):
    """Auckland, 7 h et 16 h : 18 h et 3 h UTC en été (NZDT, UTC+13)."""

    def setUp(self):
        super().setUp()
        self.pref = self._pref(self.liste_a, frequence="biquotidien", heure_1=7.0, heure_2=16.0)

    def test_creneaux_dans_le_fuseau(self):
        # 2026-12-03 10:00 UTC = 23:00 à Auckland le 3 : dernier créneau 16 h le 3.
        maintenant = datetime(2026, 12, 3, 10, 0)
        self.assertEqual(self.pref._flux_dernier_creneau(maintenant), datetime(2026, 12, 3, 3, 0))
        self.assertEqual(self.pref._flux_prochain_creneau(maintenant), datetime(2026, 12, 3, 18, 0))

    def test_du_seulement_apres_un_creneau(self):
        maintenant = datetime(2026, 12, 3, 10, 0)
        self.pref.dernier_envoi = datetime(2026, 12, 3, 3, 0, 30)
        self.assertFalse(self.pref._flux_due(maintenant), "déjà envoyé à 16 h")
        self.assertTrue(self.pref._flux_due(datetime(2026, 12, 3, 18, 0, 1)), "7 h le 4")
        self.pref.dernier_envoi = datetime(2026, 12, 3, 2, 59)
        self.assertTrue(self.pref._flux_due(maintenant), "16 h est passée depuis")

    def test_pas_de_derive(self):
        """Le délai d'avant dérivait d'une heure par cron en retard ; le créneau, non."""
        self.pref.dernier_envoi = datetime(2026, 12, 2, 18, 40)  # 7 h 40, cron en retard
        self.assertTrue(self.pref._flux_due(datetime(2026, 12, 3, 3, 0, 5)),
                        "16 h part à 16 h, même 8 h 20 après un envoi en retard")

    def test_reveil_programme_au_creneau(self):
        cron = self.env.ref("bf_flux.cron_resume")
        Declencheur = self.env["ir.cron.trigger"].sudo()
        prochain = self.env["bf.flux.preference"]._flux_programmer_creneaux(datetime(2026, 12, 3, 10, 0))
        self.assertEqual(prochain, datetime(2026, 12, 3, 18, 0))
        au_creneau = [("cron_id", "=", cron.id), ("call_at", "=", datetime(2026, 12, 3, 18, 0))]
        self.assertEqual(Declencheur.search_count(au_creneau), 1)
        self.env["bf.flux.preference"]._flux_programmer_creneaux(datetime(2026, 12, 3, 10, 5))
        self.assertEqual(Declencheur.search_count(au_creneau), 1, "un seul réveil par créneau")

    def test_heures_identiques_refusees(self):
        with self.assertRaises(ValidationError):
            self.pref.write({"heure_1": 9.0, "heure_2": 9.0})

    def test_periode_dans_le_fuseau(self):
        self._retenir(self.liste_a, "Titre BID")
        self.pref.write({"categorie_id": self.cat.id})
        self.pref.dernier_envoi = fields.Datetime.now() - timedelta(days=1)
        self._retenir(self.liste_a, "Titre BID 2")
        mail = self._envoyer()
        self.assertIn("depuis le ", mail.body_html)
