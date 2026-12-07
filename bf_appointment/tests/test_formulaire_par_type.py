"""18.0.3.2.0 : trois réglages du formulaire public, par type.

Un client voulait, pour UN type de rendez-vous : l'organisation au-dessus du nom
complet et obligatoire, un autre titre que « Vos coordonnées », et un champ des
invités qui ne se dise plus « facultatif ». Chaque réglage est inerte à son
défaut, et c'est la première chose éprouvée ici : un type qui n'y touche pas doit
servir la même page qu'avant.

La page se lit dans la langue du site, française ou anglaise selon la base : les
libellés par défaut sont donc cherchés dans les deux.
"""
import re
from unittest.mock import patch

from odoo import Command
from odoo.tests import HttpCase, tagged

COURRIEL = "zz-essai-formulaire@type.invalid"


def _un_de(page, *variantes):
    return any(v in page for v in variantes)


@tagged("post_install", "-at_install", "bf_appointment", "bf_appointment_formulaire")
class TestFormulaireParType(HttpCase):

    def setUp(self):
        super().setUp()
        if not self.env["ir.module.module"].sudo().search_count(
                [("name", "=", "website"), ("state", "=", "installed")]):
            self.skipTest("module `website` absent : routes non routées")
        # Le limiteur de création (5 par 10 minutes et par adresse) est partagé
        # par tous les essais du processus : chacun repart d'un seau vide.
        from odoo.addons.bf_appointment.controllers import main as ctrl
        ctrl._bucket_data.clear()
        attendances = [
            Command.create({
                "name": "j%s" % d, "dayofweek": str(d), "hour_from": 0.0,
                "hour_to": 24.0, "day_period": "morning",
            })
            for d in range(7)
        ]
        calendrier = self.env["resource.calendar"].create({
            "name": "24/7 zz-formulaire", "attendance_ids": attendances, "tz": "UTC"})
        ressource = self.env["resource.resource"].create({
            "name": "zz-formulaire material", "calendar_id": calendrier.id,
            "resource_type": "material", "tz": "UTC"})
        combinaison = self.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([ressource.id])]})
        self.type_rdv = self.env["resource.booking.type"].create({
            "name": "Type zz-formulaire", "slug": "zz-type-formulaire-essai",
            "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": calendrier.id, "video_provider": "none",
            "requires_recording_consent": False,
            "sends_intake_acknowledgement": False,
            "collect_company": True, "allow_guests": True,
            "is_public": True, "listed_on_landing": False,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": combinaison.id})],
        })
        self.env.cr.flush()

    # -- outils -------------------------------------------------------------

    def _page(self):
        return self.url_open("/appointment/%s" % self.type_rdv.slug).text

    def _champ(self, page, identifiant):
        """La balise entière du champ `id="…"`."""
        trouve = re.search(r'<(?:input|textarea)\b[^>]*\bid="%s"[^>]*>' % identifiant, page)
        self.assertTrue(trouve, "champ %s absent de la page" % identifiant)
        return trouve.group(0)

    def _libelle_des_invites(self, page):
        trouve = re.search(r'<label[^>]*for="bf_guests"[^>]*>(.*?)</label>', page, re.S)
        self.assertTrue(trouve, "libellé du champ des invités absent")
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", trouve.group(1))).strip()

    def _reserver(self, **donnees):
        page = self.url_open("/appointment/%s" % self.type_rdv.slug)
        jeton = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.text)
        envoi = {"csrf_token": jeton.group(1), "name": "Zz Essai Formulaire",
                 "email": COURRIEL}
        envoi.update(donnees)
        with patch.object(type(self.env["resource.booking"]),
                          "_send_appointment_email", lambda *a, **k: None):
            return self.url_open(
                "/appointment/%s/book" % self.type_rdv.slug, data=envoi)

    def _reservations(self):
        return self.env["resource.booking"].search([
            ("type_id", "=", self.type_rdv.id),
            ("partner_ids.email", "=", COURRIEL)])

    # -- le défaut : rien ne change -------------------------------------------

    def test_sans_reglage_la_page_reste_celle_d_avant(self):
        page = self._page()
        self.assertTrue(_un_de(page, "Vos coordonnées", "Your details"))
        self.assertEqual(page.count('id="company"'), 1)
        self.assertGreater(
            page.index('id="company"'), page.index('id="email"'),
            "sans réglage, l'organisation reste après le nom et le courriel")
        societe = self._champ(page, "company")
        self.assertNotIn("required", societe)
        self.assertTrue(_un_de(societe, "(facultatif)", "(optional)"))
        libelle = self._libelle_des_invites(page)
        self.assertTrue(_un_de(libelle, "Autres invités (facultatif)",
                               "Other guests (optional)"), libelle)

    def test_sans_reglage_la_reservation_passe_sans_organisation(self):
        self._reserver()
        self.assertEqual(len(self._reservations()), 1)

    # -- 1. l'organisation ----------------------------------------------------

    def test_l_organisation_passe_au_dessus_du_nom(self):
        self.type_rdv.company_before_name = True
        page = self._page()
        self.assertEqual(page.count('id="company"'), 1, "le champ n'est rendu qu'une fois")
        self.assertLess(page.index('id="company"'), page.index('id="name"'))

    def test_l_organisation_au_dessus_du_nom_ne_fait_rien_sans_collecte(self):
        self.type_rdv.write({"collect_company": False, "company_before_name": True,
                             "company_required": True})
        self.assertNotIn('id="company"', self._page())
        self._reserver()
        self.assertEqual(
            len(self._reservations()), 1,
            "un champ qui n'est pas affiché ne peut pas être exigé")

    def test_l_organisation_obligatoire_se_lit_a_l_ecran(self):
        self.type_rdv.company_required = True
        page = self._page()
        societe = self._champ(page, "company")
        self.assertIn("required", societe)
        self.assertFalse(_un_de(societe, "(facultatif)", "(optional)"),
                         "un champ obligatoire ne se dit pas facultatif")
        bloc = re.search(r'<label for="company"[^>]*>(.*?)</label>', page, re.S)
        self.assertIn("text-danger", bloc.group(1), "l'astérisque manque")

    def test_le_serveur_exige_l_organisation(self):
        """Le navigateur l'exige déjà ; un envoi direct ne doit pas passer."""
        self.type_rdv.company_required = True
        reponse = self._reserver()
        self.assertFalse(self._reservations(), "réservation créée sans organisation")
        self.assertIn("error=", reponse.url)
        reponse = self._reserver(company="   ")
        self.assertFalse(self._reservations(), "des espaces ne sont pas une organisation")

    def test_l_organisation_fournie_est_gardee(self):
        self.type_rdv.write({"company_required": True, "company_before_name": True})
        self._reserver(company="Zz Organisation Essai")
        reservation = self._reservations()
        self.assertEqual(len(reservation), 1)
        self.assertEqual(reservation.partner_ids[:1].company_name, "Zz Organisation Essai")

    # -- 2. le titre du formulaire -------------------------------------------

    def test_le_titre_du_formulaire_se_remplace(self):
        self.type_rdv.form_title = "Demande de rencontre zz"
        page = self._page()
        self.assertIn("Demande de rencontre zz", page)
        self.assertFalse(_un_de(page, "Vos coordonnées", "Your details"))

    def test_le_titre_du_formulaire_est_echappe(self):
        self.type_rdv.form_title = "<b>zz</b> & co"
        page = self._page()
        self.assertNotIn("<b>zz</b>", page)
        self.assertIn("&lt;b&gt;zz&lt;/b&gt;", page)

    def test_le_titre_est_blanc_sur_la_couleur_du_type(self):
        """Le blanc est posé sur le titre lui-même, pas seulement hérité.

        Hérité de l'en-tête, il cédait au thème d'un site qui colore ses
        titres : « Vos coordonnées » sortait bleu sur vert.
        """
        self.type_rdv.color_hex = "#0A7D3B"
        page = self._page()
        entete = re.search(
            r'<div class="card-header[^"]*"[^>]*>\s*(?:<!--.*?-->\s*)*<h5 class="([^"]*)"',
            page, re.S)
        self.assertTrue(entete, "en-tête du formulaire introuvable")
        self.assertIn("#0A7D3B", entete.group(0))
        self.assertIn("text-white", entete.group(1).split())

    # -- 4. le libellé des invités --------------------------------------------

    def test_le_libelle_des_invites_se_remplace_en_entier(self):
        self.type_rdv.guests_label = "Autres participants zz"
        libelle = self._libelle_des_invites(self._page())
        self.assertEqual(libelle, "Autres participants zz")

    def test_le_libelle_des_invites_est_echappe(self):
        self.type_rdv.guests_label = "<i>zz</i>"
        page = self._page()
        self.assertNotIn("<i>zz</i>", page)

    def test_le_libelle_ne_s_affiche_pas_sans_invites(self):
        self.type_rdv.write({"allow_guests": False, "guests_label": "Invités zz"})
        self.assertNotIn("Invités zz", self._page())
