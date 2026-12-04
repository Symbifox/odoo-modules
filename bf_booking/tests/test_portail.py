# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Le portail minimal du cœur : section 8.1.

``bf_appointment`` surcharge les routes d'une réservation pour renvoyer vers
ses propres pages (8.2). Ces essais acceptent donc, pour une personne qui a
accès, la fiche du cœur OU ce renvoi ; ce qu'ils vérifient vaut dans les deux
cas : aucune route n'agit, et un accès refusé mène à ``/my``.
"""

from urllib.parse import urlparse

from lxml import etree

from odoo import Command
from odoo.tests import HttpCase, new_test_user, tagged
from odoo.tools import file_open

from .common import CoeurCase


@tagged("post_install", "-at_install", "bf_booking")
class TestPortail(HttpCase, CoeurCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.portail = new_test_user(
            cls.env, login="coeur-portail-http", groups="base.group_portal"
        )
        cls.booking = cls.Booking.create(
            {
                "type_id": cls.type.id,
                "partner_ids": [Command.set(cls.portail.partner_id.ids)],
                "start": cls.lundi,
            }
        )
        cls.jeton = cls.booking._portal_ensure_token()

    def _chemin(self, reponse):
        return urlparse(reponse.headers.get("Location", "")).path

    def _fiche_ou_renvoi(self, reponse):
        """La fiche du cœur (200) ou le renvoi d'un module qui la remplace."""
        if reponse.status_code == 200:
            self.assertIn(f"# {self.booking.id}", reponse.text)
            return
        self.assertIn(reponse.status_code, (301, 302, 303))
        chemin = self._chemin(reponse)
        self.assertTrue(
            chemin == f"/my/bookings/{self.booking.id}"
            or chemin.startswith(f"/appointment/b/{self.booking.id}/"),
            chemin,
        )

    def test_8_1_liste_des_reservations(self):
        self.authenticate(self.portail.login, self.portail.login)
        reponse = self.url_open("/my/bookings")
        self.assertEqual(reponse.status_code, 200)
        self.assertIn(f"# {self.booking.id}", reponse.text, "nom affiché du portail")
        self.assertIn(self.booking.get_portal_url(), reponse.text.replace("&amp;", "&"))
        self.assertEqual(self.url_open("/my/bookings/page/2").status_code, 200)

    def test_8_1_liste_reservee_aux_personnes_connectees(self):
        reponse = self.url_open("/my/bookings", allow_redirects=False)
        self.assertIn(reponse.status_code, (301, 302, 303))
        self.assertEqual(self._chemin(reponse), "/web/login")

    def test_8_1_fiche_par_jeton_ou_par_droit(self):
        reponse = self.url_open(
            f"/my/bookings/{self.booking.id}?access_token={self.jeton}",
            allow_redirects=False,
        )
        self._fiche_ou_renvoi(reponse)
        self.authenticate(self.portail.login, self.portail.login)
        self._fiche_ou_renvoi(
            self.url_open(f"/my/bookings/{self.booking.id}", allow_redirects=False)
        )

    def test_8_1_acces_refuse_ou_absent_mene_a_my(self):
        for adresse in (
            f"/my/bookings/{self.booking.id}",
            f"/my/bookings/{self.booking.id}?access_token=faux",
            "/my/bookings/999999999",
            f"/my/bookings/{self.booking.id}/cancel",
            f"/my/bookings/{self.booking.id}/confirm?access_token=faux",
            f"/my/bookings/{self.booking.id}/schedule/2030/1",
        ):
            reponse = self.url_open(adresse, allow_redirects=False)
            self.assertIn(reponse.status_code, (301, 302, 303), adresse)
            self.assertEqual(self._chemin(reponse), "/my", adresse)

    def test_8_1_les_routes_d_action_n_agissent_pas(self):
        avant = (self.booking.state, self.booking.start, self.booking.active)
        for suite in ("/schedule", "/schedule/2030/2", "/cancel", "/confirm"):
            reponse = self.url_open(
                f"/my/bookings/{self.booking.id}{suite}?access_token={self.jeton}",
                allow_redirects=False,
            )
            self._fiche_ou_renvoi(reponse)
            self.booking.invalidate_recordset()
            self.assertEqual(
                (self.booking.state, self.booking.start, self.booking.active),
                avant,
                suite,
            )

    def test_8_1_accueil_et_compteur(self):
        self.authenticate(self.portail.login, self.portail.login)
        accueil = self.url_open("/my")
        self.assertEqual(accueil.status_code, 200)
        self.assertIn("/my/bookings", accueil.text)
        self.assertIn("booking_count", accueil.text)
        compteurs = self.make_jsonrpc_request(
            "/my/counters", {"counters": ["booking_count"]}
        )
        self.assertEqual(compteurs["booking_count"], 1)
        with file_open("bf_booking/static/src/js/portal_counters.js") as fichier:
            self.assertIn('"booking_count"', fichier.read())

    def test_8_1_compteur_a_zero(self):
        vide = new_test_user(
            self.env, login="coeur-portail-vide", groups="base.group_portal"
        )
        self.authenticate(vide.login, vide.login)
        compteurs = self.make_jsonrpc_request(
            "/my/counters", {"counters": ["booking_count"]}
        )
        self.assertEqual(compteurs["booking_count"], 0)

    def test_8_1_fil_d_ariane(self):
        self.authenticate(self.portail.login, self.portail.login)
        liste = self.url_open("/my/bookings")
        page = etree.fromstring(liste.content, etree.HTMLParser())
        actifs = page.xpath(
            "//ol[contains(@class, 'o_portal_submenu')]/li[contains(@class, 'active')]"
        )
        self.assertTrue(actifs)
        # Le libellé est celui du cœur, ou celui qu'un module y substitue.
        self.assertTrue("".join(actifs[-1].itertext()).strip())
        vue = etree.fromstring(self.env.ref("bf_booking.portal_breadcrumbs").arch)
        lien = vue.xpath("//a[@t-attf-href='/my/bookings?{{ keep_query() }}']")
        self.assertTrue(lien)
        suivant = lien[0].getnext()
        self.assertEqual((suivant.tag, "t-else" in suivant.attrib), ("t", True))
        self.assertTrue(vue.xpath("//t[@t-out='booking_sudo.name']"))
        accueil = etree.fromstring(self.env.ref("bf_booking.portal_my_home").arch)
        compteur = accueil.xpath("//t[@t-set='placeholder_count']")[0]
        self.assertIn("booking_count", compteur.get("t-value"))
        self.assertTrue(
            [
                t
                for t in compteur.itersiblings(preceding=True)
                if t.get("t-set") == "icon"
            ]
        )
