# -*- coding: utf-8 -*-
import re
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo.exceptions import UserError
from odoo.tests import HttpCase, new_test_user, tagged
from odoo.tools import mute_logger

from ..controllers.main import COOKIE
from ..models.bf_wheel import BfWheel


@tagged("post_install", "-at_install")
class TestPagePublique(HttpCase):
    """La page qu'ouvre le code QR, jouée par la vraie route."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.roue = cls.env["bf.wheel"].create({
            "name": "Tirage de la soirée",
            "source": "presence",
        })
        cls.roue.action_open_checkin()
        cls.membre = new_test_user(
            cls.env, login="membre-page", name="Kwame Mensah", groups="base.group_portal")

    @property
    def page(self):
        return "/roue/%s" % self.roue.checkin_token

    def csrf(self, html):
        trouve = re.search(r'name="csrf_token" value="([^"]+)"', html)
        self.assertTrue(trouve, "le formulaire porte son jeton CSRF")
        return trouve.group(1)

    def presences(self):
        return self.env["bf.wheel.attendee"].with_context(active_test=False).search(
            [("wheel_id", "=", self.roue.id)])

    def test_jeton_inconnu(self):
        self.assertEqual(self.url_open("/roue/pas-un-jeton").status_code, 404)

    def test_parcours_sans_compte(self):
        reponse = self.url_open(self.page)
        self.assertEqual(reponse.status_code, 200)
        self.assertIn('name="first_name"', reponse.text)
        self.assertIn('name="last_name"', reponse.text)
        self.assertTrue(self.opener.cookies.get(COOKIE), "la page pose le témoin de l'appareil")
        self.assertFalse(self.presences(), "ouvrir la page n'inscrit personne")

        envoi = self.url_open(self.page + "/inscrire", data={
            "csrf_token": self.csrf(reponse.text),
            "first_name": "Léa", "last_name": "Tremblay",
        }, allow_redirects=False)
        self.assertIn(envoi.status_code, (302, 303))
        self.assertTrue(envoi.headers["Location"].endswith(self.page))
        presence = self.presences()
        self.assertEqual(presence.name, "Léa Tremblay")
        self.assertEqual(presence.kind, "guest")

        apres = self.url_open(self.page)
        self.assertIn("Votre présence est notée", apres.text)
        self.assertIn("Léa Tremblay", apres.text)
        self.assertNotIn('name="first_name"', apres.text, "plus de formulaire pour cet appareil")

    def test_le_temoin_vaut_pour_tout_le_site(self):
        """🔴 Un témoin borné à /roue n'est pas envoyé à /en/roue/... : chaque
        visite sous un préfixe de langue en posait un neuf."""
        self.url_open(self.page)
        temoins = [c for c in self.opener.cookies if c.name == COOKIE]
        self.assertEqual(len(temoins), 1)
        self.assertEqual(temoins[0].path, "/")

    def test_sous_un_prefixe_de_langue(self):
        reponse = self.url_open(self.page)
        self.url_open(self.page + "/inscrire", data={
            "csrf_token": self.csrf(reponse.text), "first_name": "Léa", "last_name": "Tremblay",
        }, allow_redirects=False)
        langues = self.env["res.lang"].search([("active", "=", True)])
        autre = langues.filtered(lambda l: l.url_code not in ("fr", "fr_CA"))[:1]
        if "website" not in self.env or not autre:
            self.skipTest("une seule langue active : pas de préfixe à mesurer")
        prefixe = self.url_open("/%s%s" % (autre.url_code, self.page))
        if prefixe.status_code == 404:
            self.skipTest("le site ne sert pas %s" % autre.url_code)
        self.assertNotIn('name="first_name"', prefixe.text,
                         "le même appareil, sous /%s, est reconnu" % autre.url_code)
        self.assertEqual(len(self.presences()), 1)

    def test_deux_touches_simultanees_rendent_la_page(self):
        reponse = self.url_open(self.page)
        with patch.object(BfWheel, "_register_attendee",
                          side_effect=IntegrityError("doublon simulé")):
            envoi = self.url_open(self.page + "/inscrire", data={
                "csrf_token": self.csrf(reponse.text), "first_name": "Léa", "last_name": "T",
            }, allow_redirects=False)
        self.assertIn(envoi.status_code, (302, 303), "une redirection, pas une erreur")

    def test_une_erreur_apres_la_creation_ne_laisse_rien(self):
        """Le point de sauvegarde de la route couvre tout l'appel : une erreur
        levée après la création (par un pont) n'écrit rien."""
        original = BfWheel._register_attendee

        def puis_refuse(wheel, *args, **kwargs):
            original(wheel, *args, **kwargs)
            raise UserError("refus après coup")

        reponse = self.url_open(self.page)
        with patch.object(BfWheel, "_register_attendee", puis_refuse):
            refus = self.url_open(self.page + "/inscrire", data={
                "csrf_token": self.csrf(reponse.text), "first_name": "Léa", "last_name": "T",
            }, allow_redirects=False)
        self.assertIn("refus après coup", refus.text)
        self.assertFalse(self.presences())

    def test_la_page_dit_que_le_nom_sera_projete(self):
        self.assertIn("s'affichera sur la roue", self.url_open(self.page).text)

    def test_un_second_envoi_du_meme_appareil(self):
        reponse = self.url_open(self.page)
        jeton = self.csrf(reponse.text)
        for nom in ("Léa", "Ami"):
            self.url_open(self.page + "/inscrire", data={
                "csrf_token": jeton, "first_name": nom, "last_name": "Tremblay",
            }, allow_redirects=False)
        self.assertEqual(self.presences().mapped("name"), ["Léa Tremblay"])

    def test_le_get_n_inscrit_pas_une_personne_connectee(self):
        """🔴 Une image cachée dans un courriel ne doit inscrire personne."""
        self.authenticate("membre-page", "membre-page")
        reponse = self.url_open(self.page)
        self.assertIn("Confirmer ma présence", reponse.text)
        self.assertIn("Kwame Mensah", reponse.text)
        self.assertFalse(self.presences())
        self.url_open(self.page + "/inscrire", data={"csrf_token": self.csrf(reponse.text)},
                      allow_redirects=False)
        presence = self.presences()
        self.assertEqual(presence.user_id, self.membre)
        self.assertEqual(presence.name, "Kwame Mensah")

    @mute_logger("odoo.http")
    def test_sans_jeton_csrf(self):
        self.url_open(self.page)
        reponse = self.url_open(self.page + "/inscrire", data={
            "first_name": "Léa", "last_name": "Tremblay"}, allow_redirects=False)
        self.assertEqual(reponse.status_code, 400)
        self.assertFalse(self.presences())

    def test_sans_temoin_de_l_appareil(self):
        reponse = self.url_open(self.page)
        jeton = self.csrf(reponse.text)
        self.opener.cookies.pop(COOKIE)
        refus = self.url_open(self.page + "/inscrire", data={
            "csrf_token": jeton, "first_name": "Léa", "last_name": "Tremblay"},
            allow_redirects=False)
        self.assertEqual(refus.status_code, 200)
        self.assertIn("refuse les témoins", refus.text)
        self.assertIn('value="Léa"', refus.text, "le formulaire garde ce qui a été tapé")
        self.assertFalse(self.presences())

    def test_inscriptions_fermees(self):
        self.roue.action_close_checkin()
        reponse = self.url_open(self.page)
        self.assertIn("Les inscriptions à ce tirage sont fermées", reponse.text)
        self.assertNotIn('name="first_name"', reponse.text)

    def test_un_nom_refuse_se_dit(self):
        reponse = self.url_open(self.page)
        refus = self.url_open(self.page + "/inscrire", data={
            "csrf_token": self.csrf(reponse.text), "first_name": "Léa", "last_name": " "},
            allow_redirects=False)
        self.assertIn("Il faut un prénom et un nom", refus.text)
        self.assertFalse(self.presences())
