"""18.0.3.2.0 : le lien de rencontre fourni par le demandeur.

Un client tient ses rencontres sur sa propre plateforme de visioconférence quand
l'autre partie l'exige. Le champ du formulaire marqué « Lien de visio du demandeur »
porte alors l'adresse de la salle : elle devient le lien de visio de la
réservation, et le fournisseur du type n'est pas sollicité. Champ laissé vide,
rien ne change : le fournisseur donne sa salle comme avant.

Trois familles d'essais :

- le COMPORTEMENT à la confirmation et au déplacement, avec Jitsi (purement
  local) et, là où le satellite est installé, avec Google Meet ;
- ce qui PART : le courriel de confirmation et son `.ics`, lus à
  `ir.mail_server.build_email` ;
- l'ENTRÉE, qui vient d'un formulaire public : ce qui est refusé, et pourquoi
  un lien du demandeur n'est jamais pris pour notre salle Talk.
"""
import re
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import unquote_plus

import pytz

from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.bf_appointment.models._meeting_link import (
    MEETING_LINK_HOSTS,
    MEETING_LINK_HOSTS_PARAM,
    PROBLEME_FORME,
    PROBLEME_HOTE,
    clean_meeting_link,
    meeting_link_hosts,
    meeting_link_problem,
)

from .test_ics_reservation import _Montage

LIEN = "https://visio.zz-essai.invalid/l/meetup-join/19%3ameeting_zz%40thread.v2/0?context=%7b%22Tid%22%3a%22zz%22%7d"
# Les hôtes d'essai ne sont pas des services de visio : ils entrent par le
# paramètre système, comme le ferait un administrateur pour un fournisseur de plus.
HOTES_ESSAI = ("zz-essai.invalid", "zz-essai.co.uk")
HOTES_ESSAI_PARAM = "zz-essai.invalid, zz-essai.co.uk"
# Bien formé, en https, et taillé pour passer pour Teams : l'hôte réel est le pirate.
LIEN_PIRATE = "https://teams.microsoft.com.zz-pirate.invalid/l/meetup-join/19%3ameeting_zz"


class _MontageLien(_Montage):

    @classmethod
    def _monter_lien(cls, suffixe, fournisseur="jitsi"):
        cls._monter(suffixe)
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_appointment.jitsi_domain", "meet.zz-essai.invalid")
        cls.env["ir.config_parameter"].sudo().set_param(
            MEETING_LINK_HOSTS_PARAM, HOTES_ESSAI_PARAM)
        cls.booking_type.write({
            "video_provider": fournisseur,
            "requires_recording_consent": False,
        })
        Champ = cls.env["appointment.intake.field"]
        cls.champ_lien = Champ.create({
            "type_id": cls.booking_type.id, "name": "Lien de votre salle zz",
            "field_type": "text", "is_meeting_link": True, "sequence": 10,
        })
        cls.champ_libre = Champ.create({
            "type_id": cls.booking_type.id, "name": "Sujet zz",
            "field_type": "text", "sequence": 20,
        })

    def _repondre(self, reservation, valeur, champ=None):
        return self.env["appointment.intake.answer"].create({
            "booking_id": reservation.id,
            "field_id": (champ or self.champ_lien).id,
            "value": valeur,
        })

    def _fournisseur_interdit(self):
        """Le fournisseur ne doit pas être sollicité : il lève si on l'appelle."""
        def interdit(reservation):
            raise AssertionError("le fournisseur du type a été sollicité")
        return patch.object(
            type(self.env["resource.booking"]), "_generate_video_url", interdit)


@tagged("post_install", "-at_install", "bf_appointment", "bf_appointment_lien")
class TestLienDuDemandeur(_MontageLien, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter_lien("zz-lien-essai")
        cls.confirmation = cls.env.ref(
            "bf_appointment.mail_template_appointment_confirmation")

    # -- rien de saisi : comme avant -----------------------------------------

    def test_sans_reponse_le_fournisseur_donne_sa_salle(self):
        resa = self._reservation()
        resa.action_confirm()
        self.assertEqual(
            resa.videocall_location,
            "https://meet.zz-essai.invalid/bf-%s-%s" % (resa.id, resa.video_room_token))

    def test_un_type_sans_champ_marque_ne_change_pas(self):
        self.champ_lien.is_meeting_link = False
        resa = self._reservation()
        self._repondre(resa, LIEN)
        resa.action_confirm()
        self.assertTrue(resa.videocall_location.startswith("https://meet.zz-essai.invalid/"))

    def test_une_adresse_dans_un_autre_champ_ne_compte_pas(self):
        resa = self._reservation()
        self._repondre(resa, LIEN, champ=self.champ_libre)
        resa.action_confirm()
        self.assertTrue(resa.videocall_location.startswith("https://meet.zz-essai.invalid/"))

    def test_une_reponse_inutilisable_laisse_le_fournisseur(self):
        """Écrite au back-office, hors du contrôle de la page."""
        valeurs = ("Teams", "http://visio.zz-essai.invalid/x", "javascript:alert(1)")
        # Un jour par réservation : deux rendez-vous sur la même heure et la même
        # ressource seraient refusés, et ce n'est pas le sujet.
        for jour, valeur in enumerate(valeurs, start=3):
            resa = self._reservation(dans=jour)
            self._repondre(resa, valeur)
            resa.action_confirm()
            self.assertTrue(
                resa.videocall_location.startswith("https://meet.zz-essai.invalid/"),
                "%r ne doit pas devenir un lien de visio" % valeur)

    # -- un lien saisi : il passe devant ---------------------------------------

    def test_le_lien_saisi_devient_le_lien_de_visio(self):
        resa = self._reservation()
        self._repondre(resa, LIEN)
        with self._fournisseur_interdit():
            resa.action_confirm()
        self.assertEqual(resa.videocall_location, LIEN)
        self.assertEqual(resa.meeting_id.videocall_location, LIEN,
                         "l'événement d'agenda porte le même lien")
        self.assertTrue(
            resa.video_room_token,
            "le jeton est la trace de la confirmation que lit la page publique")

    def test_le_lien_saisi_sert_aussi_sans_fournisseur(self):
        self.booking_type.video_provider = "none"
        resa = self._reservation()
        self._repondre(resa, LIEN)
        resa.action_confirm()
        self.assertEqual(resa.videocall_location, LIEN)

    def test_le_deplacement_garde_le_lien(self):
        resa = self._reservation()
        self._repondre(resa, LIEN)
        resa.action_confirm()
        jeton = resa.video_room_token
        with self._fournisseur_interdit():
            resa.write({"start": resa.start + timedelta(hours=2)})
            resa.action_confirm()
        self.assertEqual(resa.videocall_location, LIEN)
        self.assertEqual(resa.video_room_token, jeton)

    def test_la_note_a_l_hote_n_est_ecrite_qu_une_fois(self):
        resa = self._reservation()
        self._repondre(resa, LIEN)

        def notes():
            return self.env["mail.message"].sudo().search_count([
                ("model", "=", "resource.booking"), ("res_id", "=", resa.id),
                ("body", "ilike", "visio.zz-essai.invalid")])
        resa.action_confirm()
        self.assertEqual(notes(), 1)
        resa.action_confirm()
        self.assertEqual(notes(), 1, "une seconde confirmation ne répète pas la note")

    def test_le_drapeau_de_secours_tombe_avec_le_lien_du_demandeur(self):
        """La réparation de la nuit ne doit pas reprendre le lien du demandeur.

        `_cron_repair_video_rooms` prend les réservations dont le drapeau de
        secours est levé, leur crée une salle Talk et RÉÉCRIT leur lien. Une
        réservation partie en secours qui reçoit ensuite le lien du demandeur
        doit sortir de ce lot. Le cron lui-même n'est pas lancé ici : il
        balaie toute la table, et un essai ne touche pas aux réservations
        qu'il n'a pas créées.
        """
        resa = self._reservation()
        resa.action_confirm()
        resa.video_fallback_active = True
        self._repondre(resa, LIEN)
        resa.write({"start": resa.start + timedelta(hours=2)})
        resa.action_confirm()
        self.assertEqual(resa.videocall_location, LIEN)
        self.assertFalse(resa.video_fallback_active)
        # À lien inchangé aussi (seconde confirmation) : le drapeau, relevé,
        # retombe avant la sortie anticipée.
        resa.video_fallback_active = True
        resa.action_confirm()
        self.assertFalse(resa.video_fallback_active)
        self.assertFalse(self.env["resource.booking"].search([
            ("id", "=", resa.id), ("video_fallback_active", "=", True)]))

    # -- ce qui part -----------------------------------------------------------

    def _sans_page_de_rencontre(self):
        """18.0.3.3.0 : `bf_meeting_landing` remplace, par conception, la
        salle de tout courriel qui part par sa page `/rencontre/<jeton>`. Là où il
        est installé, ces essais ne voient plus la salle ;
        ce chemin-là est éprouvé par les essais de `bf_meeting_landing`."""
        if self.env["ir.module.module"].sudo().search_count([
                ("name", "=", "bf_meeting_landing"), ("state", "=", "installed")]):
            self.skipTest("bf_meeting_landing installé : la page de rencontre remplace la salle")

    def test_le_courriel_et_son_ics_portent_le_lien_saisi(self):
        self._sans_page_de_rencontre()
        resa = self._reservation()
        self._repondre(resa, LIEN)
        resa.action_confirm()
        envois, espion = self._espion()
        with espion:
            resa._send_appointment_email(self.confirmation, recipient="booker")
        self.assertTrue(envois, "aucun courriel n'est parti")
        message = envois[-1]["message"]
        corps = message.get_body(("html",)).get_content()
        self.assertIn('href="%s"' % LIEN.replace("&", "&amp;"), corps)
        self.assertNotIn("meet.zz-essai.invalid", corps)
        pieces = self._ics_de(envois[-1])
        self.assertEqual(len(pieces), 1, "la confirmation porte son .ics")
        ics = pieces[0][1]
        ics = ics.decode("utf-8") if isinstance(ics, bytes) else ics
        self.assertIn("\r\nURL:%s\r\n" % LIEN, ics)
        emplacement = re.search(r"\r\nLOCATION:(.*)\r\n", ics).group(1)
        self.assertEqual(emplacement.replace("\\;", ";").replace("\\,", ","), LIEN)

    def test_le_courriel_sans_reponse_porte_la_salle_du_fournisseur(self):
        """Le témoin : sans réponse, c'est bien l'autre lien qui part."""
        self._sans_page_de_rencontre()
        resa = self._reservation()
        resa.action_confirm()
        envois, espion = self._espion()
        with espion:
            resa._send_appointment_email(self.confirmation, recipient="booker")
        corps = envois[-1]["message"].get_body(("html",)).get_content()
        self.assertIn("meet.zz-essai.invalid", corps)

    # -- l'entrée : un formulaire public --------------------------------------

    def test_ce_que_le_controle_accepte_et_refuse(self):
        acceptes = [
            LIEN,
            "https://zoom.zz-essai.invalid/j/123456789?pwd=abc.DEF-1",
            "https://visio.zz-essai.co.uk:8443/salle;a,b",
            "HTTPS://Visio.ZZ-Essai.Invalid/x",
        ]
        for valeur in acceptes:
            self.assertEqual(clean_meeting_link("  %s " % valeur, HOTES_ESSAI), valeur)
        refuses = [
            "", None, "Teams", "visio.zz-essai.invalid/x",
            "http://visio.zz-essai.invalid/x", "javascript:alert(1)",
            "https://localhost/x", "https://127.0.0.1/x", "https://[::1]/x",
            "https://vrai.invalid@faux.invalid/x", "https://a:b@faux.invalid/x",
            "https://visio.zz-essai.invalid/a b",
            "https://visio.zz-essai.invalid/a\r\nATTENDEE:mailto:x@y.invalid",
            "https://visio.zz-essai.invalid/a\nb",
            'https://visio.zz-essai.invalid/"x', "https://visio.zz-essai.invalid/<b>",
            "https://visio.zz-essai.invalid/a\\b",
            "https://visio.zz-essai.invalid/‮gnp.exe",
            "https://vis​io.zz-essai.invalid/x",
            "https://visio.zz-essai.invalid:99999/x",
            "https://visio.zz-essai.invalid/" + "a" * 2000,
        ]
        for valeur in refuses:
            self.assertFalse(
                clean_meeting_link(valeur, HOTES_ESSAI), "%r accepté à tort" % (valeur,))
            self.assertEqual(meeting_link_problem(valeur, HOTES_ESSAI), PROBLEME_FORME)

    def test_seuls_les_services_de_visio_passent(self):
        """La liste d'office, sans paramètre. Ce formulaire est public et le lien
        repart sous notre bouton « Rejoindre la réunion » : un hôte quelconque en
        ferait un relais d'hameçonnage."""
        permis = [
            "https://teams.microsoft.com/l/meetup-join/19%3ameeting_zz%40thread.v2/0?context=%7b%22Tid%22%3a%22zz%22%7d",
            "https://teams.live.com/meet/9300000000000?p=zz",
            "https://us02web.zoom.us/j/81234567890?pwd=abc.DEF-1",
            "https://zz-boite.webex.com/meet/zz.essai",
            "https://meet.google.com/abc-defg-hij",
            "https://TEAMS.Microsoft.com/meet/123",
        ]
        for valeur in permis:
            self.assertEqual(clean_meeting_link(valeur), valeur)
            self.assertEqual(meeting_link_problem(valeur), "")
        hors_liste = [
            LIEN,  # l'hôte d'essai n'est pas un service de visio
            LIEN_PIRATE,
            "https://zoom.us.zz-pirate.invalid/j/1",
            "https://meet.google.com.zz-pirate.invalid/abc-defg-hij",
            "https://pirate-zoom.us/j/1",
            "https://xteams.microsoft.com/meet/1",
            "https://zz-pirate.invalid/?u=https://zoom.us/j/1",
            "https://zz-pirate.invalid/#teams.microsoft.com",
            "https://zz-pirate.invalid?teams.microsoft.com/meet/1",
            "https://google.com/url?q=https://zz-pirate.invalid",
            "https://microsoft.com/x",
        ]
        for valeur in hors_liste:
            self.assertFalse(clean_meeting_link(valeur), "%r accepté à tort" % (valeur,))
            self.assertEqual(meeting_link_problem(valeur), PROBLEME_HOTE, valeur)
        # Les maquillages de l'hôte tombent à la forme, avant même la liste.
        for valeur in ("https://teams.microsoft.com%2ezz-pirate.invalid/x",
                       "https://teams.microsoft.com:443@zz-pirate.invalid/x",
                       "https://teams.microsoft.com./meet/1"):
            self.assertEqual(meeting_link_problem(valeur), PROBLEME_FORME, valeur)
        # Sans hôte permis du tout, rien ne passe.
        self.assertFalse(clean_meeting_link(permis[0], ()))
        self.assertFalse(clean_meeting_link(permis[0], None))

    def test_le_parametre_ajoute_des_hotes_sans_ouvrir_le_champ(self):
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param(MEETING_LINK_HOSTS_PARAM, False)
        self.assertEqual(meeting_link_hosts(self.env), MEETING_LINK_HOSTS)
        # Un joker, une adresse entière ou un domaine de premier niveau seul sont
        # ignorés : une faute de frappe ne doit pas ouvrir le champ à tous.
        ICP.set_param(
            MEETING_LINK_HOSTS_PARAM,
            " .Visio.ZZ-Ajout.invalid ;\n*  https://zz-autre.invalid, invalid, zoom.us")
        hotes = meeting_link_hosts(self.env)
        self.assertEqual(hotes[:len(MEETING_LINK_HOSTS)], MEETING_LINK_HOSTS)
        self.assertEqual(hotes[len(MEETING_LINK_HOSTS):], ("visio.zz-ajout.invalid",))
        self.assertTrue(clean_meeting_link("https://salle.visio.zz-ajout.invalid/x", hotes))
        self.assertFalse(clean_meeting_link("https://zz-autre.invalid/x", hotes))
        self.assertFalse(clean_meeting_link("https://zz-ajout.invalid/x", hotes))

    def test_une_reponse_hors_liste_laisse_le_fournisseur(self):
        """Lue sur la réservation, la réponse repasse par la liste d'hôtes : une
        écriture au back-office ne contourne pas le contrôle de la page."""
        resa = self._reservation()
        self._repondre(resa, LIEN_PIRATE)
        self.assertFalse(resa._bf_client_meeting_link())
        resa.action_confirm()
        self.assertTrue(resa.videocall_location.startswith("https://meet.zz-essai.invalid/"))

    def test_le_champ_marque_d_un_autre_type_ne_compte_pas(self):
        autre = self.env["resource.booking.type"].create({
            "name": "Type zz autre", "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": self.calendar.id,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": self.combination.id})],
        })
        champ_autre = self.env["appointment.intake.field"].create({
            "type_id": autre.id, "name": "Lien zz d'un autre type",
            "field_type": "text", "is_meeting_link": True, "sequence": 5})
        resa = self._reservation()
        self._repondre(resa, LIEN, champ=champ_autre)
        self.assertFalse(resa._bf_client_meeting_link())
        resa.action_confirm()
        self.assertTrue(resa.videocall_location.startswith("https://meet.zz-essai.invalid/"))

    def test_un_lien_sur_notre_nextcloud_n_est_pas_notre_salle(self):
        """Le lien du demandeur ne doit jamais faire renommer une salle Talk.

        `_bf_privacy_talk_token` nomme la salle PROPRE à la réservation : celle
        qu'un déplacement et l'anonymisation renomment. Une adresse collée sur
        le formulaire public n'en est pas une, même sur notre hôte.
        """
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_appointment.nc_talk_base_url", "https://nuage.zz-essai.invalid")
        salle = "https://nuage.zz-essai.invalid/call/zzabc123"
        # Le témoin : la même adresse, posée sans réponse du demandeur, EST lue
        # comme la salle de la réservation. La garde discrimine donc.
        temoin = self._reservation()
        temoin.videocall_location = salle
        self.assertEqual(temoin._bf_privacy_talk_token(), "zzabc123")
        resa = self._reservation(dans=4)
        self._repondre(resa, salle)
        resa.action_confirm()
        self.assertEqual(resa.videocall_location, salle)
        self.assertFalse(resa._bf_privacy_talk_token())

    def test_le_champ_marque_est_un_texte_et_il_est_seul(self):
        with self.assertRaises(ValidationError):
            self.champ_lien.field_type = "textarea"
        with self.assertRaises(ValidationError):
            self.champ_libre.is_meeting_link = True


@tagged("post_install", "-at_install", "bf_appointment", "bf_appointment_lien")
class TestLienDuDemandeurGoogleMeet(_MontageLien, TransactionCase):
    """Avec le satellite Google Meet, qui surcharge `_generate_video_url` sans
    appeler `super()` pour son fournisseur. Sauté là où il n'est pas installé."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.meet_installe = "google_meet" in dict(
            cls.env["resource.booking.type"]._fields["video_provider"].selection)
        if cls.meet_installe:
            cls._monter_lien("zz-lien-meet-essai", fournisseur="google_meet")

    def setUp(self):
        super().setUp()
        if not self.meet_installe:
            self.skipTest("bf_appointment_google_meet absent de ce locataire")

    def _meet(self, reponse):
        return patch.object(
            type(self.env["resource.booking"]), "_bf_google_meet_link", reponse)

    def test_rien_de_saisi_google_meet_comme_avant(self):
        resa = self._reservation()
        with self._meet(lambda r: ("https://meet.google.com/zzz-essai-zzz", False, False)):
            resa.action_confirm()
        self.assertEqual(resa.videocall_location, "https://meet.google.com/zzz-essai-zzz")

    def test_un_lien_saisi_google_n_est_pas_sollicite(self):
        resa = self._reservation()
        self._repondre(resa, LIEN)

        def interdit(reservation):
            raise AssertionError("un Meet a été demandé à Google")
        with self._meet(interdit):
            resa.action_confirm()
            resa.write({"start": resa.start + timedelta(hours=2)})
            resa.action_confirm()
        self.assertEqual(resa.videocall_location, LIEN)


@tagged("post_install", "-at_install", "bf_appointment", "bf_appointment_lien")
class TestLienDuDemandeurPage(HttpCase):
    """Le parcours public : la page, l'envoi, puis la confirmation."""

    COURRIEL = "zz-essai-lien@type.invalid"

    def setUp(self):
        super().setUp()
        if not self.env["ir.module.module"].sudo().search_count(
                [("name", "=", "website"), ("state", "=", "installed")]):
            self.skipTest("module `website` absent : routes non routées")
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
            "name": "24/7 zz-lien", "attendance_ids": attendances, "tz": "UTC"})
        ressource = self.env["resource.resource"].create({
            "name": "zz-lien material", "calendar_id": calendrier.id,
            "resource_type": "material", "tz": "UTC"})
        combinaison = self.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([ressource.id])]})
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_appointment.jitsi_domain", "meet.zz-essai.invalid")
        self.env["ir.config_parameter"].sudo().set_param(
            MEETING_LINK_HOSTS_PARAM, HOTES_ESSAI_PARAM)
        self.type_rdv = self.env["resource.booking.type"].create({
            "name": "Type zz-lien", "slug": "zz-type-lien-essai",
            "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": calendrier.id, "video_provider": "jitsi",
            "requires_recording_consent": False,
            "sends_intake_acknowledgement": False,
            "is_public": True, "listed_on_landing": False,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": combinaison.id})],
        })
        Champ = self.env["appointment.intake.field"]
        self.champ_lien = Champ.create({
            "type_id": self.type_rdv.id, "name": "Lien de votre salle zz",
            "field_type": "text", "is_meeting_link": True, "sequence": 10})
        self.champ_libre = Champ.create({
            "type_id": self.type_rdv.id, "name": "Sujet zz",
            "field_type": "text", "sequence": 20})
        self.env.cr.flush()

    def _reserver(self, **donnees):
        page = self.url_open("/appointment/%s" % self.type_rdv.slug)
        jeton = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.text)
        envoi = {"csrf_token": jeton.group(1), "name": "Zz Essai Lien",
                 "email": self.COURRIEL}
        envoi.update(donnees)
        with patch.object(type(self.env["resource.booking"]),
                          "_send_appointment_email", lambda *a, **k: None):
            return self.url_open(
                "/appointment/%s/book" % self.type_rdv.slug, data=envoi)

    def _reservations(self):
        return self.env["resource.booking"].search([
            ("type_id", "=", self.type_rdv.id),
            ("partner_ids.email", "=", self.COURRIEL)])

    def test_la_page_sert_un_champ_d_adresse(self):
        page = self.url_open("/appointment/%s" % self.type_rdv.slug).text
        marque = re.search(
            r'<input\b[^>]*\bid="intake_%s"[^>]*>' % self.champ_lien.id, page).group(0)
        libre = re.search(
            r'<input\b[^>]*\bid="intake_%s"[^>]*>' % self.champ_libre.id, page).group(0)
        self.assertIn('type="url"', marque)
        self.assertNotIn("required", marque, "le champ reste facultatif")
        self.assertIn('type="text"', libre)

    def test_un_lien_inutilisable_est_refuse_a_l_ecran(self):
        """Ni écarté en silence, ni accepté : la personne croirait avoir imposé
        sa salle et recevrait la nôtre."""
        for valeur in ("zoom.zz-essai.invalid/j/1", "http://visio.zz-essai.invalid/x",
                       "Teams"):
            reponse = self._reserver(**{"intake_%s" % self.champ_lien.id: valeur})
            self.assertFalse(self._reservations(), "%r a créé une réservation" % valeur)
            self.assertIn("error=", reponse.url)
            self.assertIn("https://", unquote_plus(reponse.url.split("error=", 1)[1]))

    def test_un_lien_https_hors_liste_est_refuse_a_l_ecran(self):
        """Commencer par https:// ne suffit pas : l'hôte doit être celui d'un
        service de visio permis, et le refus le dit."""
        for valeur in (LIEN_PIRATE, "https://zz-pirate.invalid/?u=https://zoom.us/j/1"):
            reponse = self._reserver(**{"intake_%s" % self.champ_lien.id: valeur})
            self.assertFalse(self._reservations(), "%r a créé une réservation" % valeur)
            self.assertIn("error=", reponse.url)
            motif = unquote_plus(reponse.url.split("error=", 1)[1])
            self.assertTrue("visioconf" in motif or "video meeting" in motif, motif)

    def test_la_reprise_dit_que_le_lien_saisi_n_est_pas_retenu(self):
        """Qui détient un lien personnel actif et passe par la page publique est
        renvoyé à son lien : sa réservation garde ses réponses, donc le lien de
        rencontre tapé ici ne la suit pas. L'avis le dit, et rien n'est reporté."""
        contact = self.env["res.partner"].create({
            "name": "Zz Essai Lien", "email": self.COURRIEL})
        assistant = self.env["bf.appointment.onetime.wizard"].create({
            "type_id": self.type_rdv.id, "partner_id": contact.id,
            "duration": 1.0, "expires_in_days": 30, "single_use": True})
        assistant.action_create_link()
        personnelle = assistant.booking_id
        self.assertTrue(personnelle)
        self.env.cr.flush()

        reponse = self._reserver(**{"intake_%s" % self.champ_lien.id: LIEN})
        self.assertEqual(self._reservations(), personnelle, "aucune réservation neuve")
        self.assertIn("notice=", reponse.url)
        avis = unquote_plus(reponse.url.split("notice=", 1)[1])
        self.assertTrue("retenu" in avis or "not kept" in avis, avis)
        personnelle.invalidate_recordset()
        self.assertFalse(personnelle.intake_answer_ids, "rien n'est reporté sur le lien personnel")
        self.assertFalse(personnelle._bf_client_meeting_link())

        # Sans lien saisi, l'avis ne parle pas d'un lien écarté.
        from odoo.addons.bf_appointment.controllers import main as ctrl
        ctrl._bucket_data.clear()
        reponse = self._reserver()
        avis = unquote_plus(reponse.url.split("notice=", 1)[1])
        self.assertFalse("retenu" in avis or "not kept" in avis, avis)

    def test_le_lien_saisi_tient_jusqu_a_la_confirmation_par_la_page(self):
        """De bout en bout par HTTP : l'envoi du formulaire, puis le POST sur
        `/confirm`. Le fournisseur du type n'est pas sollicité."""
        self._reserver(**{"intake_%s" % self.champ_lien.id: LIEN})
        reservation = self._reservations()
        self.assertEqual(len(reservation), 1)
        reservation._portal_ensure_token()
        maintenant = fields.Datetime.now()
        creneaux = self.type_rdv._bf_candidate_slots(
            fields.Datetime.context_timestamp(reservation, maintenant) + timedelta(hours=2),
            fields.Datetime.context_timestamp(reservation, maintenant) + timedelta(days=7),
            limit=1)
        quand = creneaux[0].astimezone(pytz.utc)
        self.env.cr.flush()
        base = "/appointment/b/%d/%s" % (reservation.id, reservation.access_token)
        Modele = type(self.env["resource.booking"])

        def interdit(resa):
            raise AssertionError("le fournisseur du type a été sollicité")

        with patch.object(Modele, "_send_appointment_email", lambda *a, **k: None), \
                patch.object(Modele, "_generate_video_url", interdit):
            page = self.url_open(base + "/schedule")
            self.assertEqual(page.status_code, 200)
            jeton = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.text)
            reponse = self.url_open(base + "/confirm", data={
                "csrf_token": jeton.group(1), "when": quand.isoformat(),
            }, allow_redirects=False)
        self.assertIn(reponse.status_code, (302, 303))
        reservation.invalidate_recordset()
        self.assertEqual(reservation.state, "confirmed")
        self.assertEqual(reservation.videocall_location, LIEN)

    def test_rien_de_saisi_la_reservation_passe(self):
        self._reserver()
        reservation = self._reservations()
        self.assertEqual(len(reservation), 1)
        self.assertFalse(reservation._bf_client_meeting_link())

    def test_le_lien_saisi_suit_la_reservation_jusqu_a_sa_page(self):
        self._reserver(**{"intake_%s" % self.champ_lien.id: "  %s  " % LIEN})
        reservation = self._reservations()
        self.assertEqual(len(reservation), 1)
        self.assertEqual(reservation.intake_answer_ids.value, LIEN)
        debut = (fields.Datetime.now() + timedelta(days=3)).replace(
            minute=0, second=0, microsecond=0)
        reservation.write({"start": debut})
        reservation.action_confirm()
        self.assertEqual(reservation.videocall_location, LIEN)
        self.env.cr.flush()
        fiche = self.url_open("/appointment/b/%s/%s" % (
            reservation.id, reservation.access_token)).text
        self.assertIn('href="%s"' % LIEN.replace("&", "&amp;"), fiche)
