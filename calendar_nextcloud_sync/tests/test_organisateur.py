"""La lecture garde l'organisateur (ORGANIZER) de l'agenda distant (2.33.0).

Jusqu'à la 2.32, ni la lecture Nextcloud ni la lecture Google ne
lisaient l'organisateur : `user_id` restait celui qui faisait tourner l'import,
et une invitation de client acceptée dans l'agenda ressemblait à une rencontre
de chez nous. Tout ce qui écrit aux invités devait donc écarter en bloc les
rencontres synchronisées.

Les essais qui discriminent (ROUGES sur la 2.32) : tous ceux qui lisent
`x_sync_organizer`, `x_imip_organizer` ou un `user_id` posé par la lecture.
"""

import unittest

from odoo.tests import tagged

from .test_google_source import BaseGoogle
from .test_retouche import SIMPLE, BaseRetouche

CLIENTE = "cliente@ailleurs-orga.invalid"


@tagged("post_install", "-at_install", "calendar_nextcloud_sync", "organisateur")
class TestOrganisateurNextcloud(BaseRetouche):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.detenteur = cls.env["res.users"].create({
            "name": "Détenteur orga",
            "login": "detenteur.orga@test.invalid",
            "email": "detenteur.orga@test.invalid",
            "tz": "UTC",
        })
        cls.collegue = cls.env["res.users"].create({
            "name": "Collègue orga",
            "login": "collegueorga",
            "email": "Collegue.orga@Test.invalid",
            "tz": "UTC",
        })
        cls.parti = cls.env["res.users"].create({
            "name": "Parti orga",
            "login": "parti.orga@test.invalid",
            "email": "parti.orga@test.invalid",
        })
        cls.parti.active = False
        cls.config.calendar_owner_id = cls.detenteur
        cls.a_imip = "x_imip_organizer" in cls.env["calendar.event"]._fields
        # Qui fait tourner l'import : c'est ce que `user_id` portait jusqu'ici.
        cls.importeur = cls.env.user

    def _donnees(self, **autres):
        data = {
            "uid": "simple-orga",
            "summary": "Rencontre",
            "start": "2027-03-10 15:00:00",
            "end": "2027-03-10 16:00:00",
            "allday": False,
            "location": "",
            "description": "",
            "attendees": [],
            "alarms": None,
            "status": None,
            "etag": "v0",
            "href": "/remote.php/dav/calendars/alice/perso/simple-orga.ics",
        }
        data.update(autres)
        return data

    def _importer(self, **autres):
        res = self.env["calendar.event"].create_from_nextcloud(
            self._donnees(**autres), self.config.id)
        return self.env["calendar.event"].browse(res["id"])

    def _exige_imip(self):
        if not self.a_imip:
            raise unittest.SkipTest("x_imip_organizer absent (bf_email_management non installé)")

    # -- lecture du .ics ----------------------------------------------------

    def test_le_parseur_rend_l_organizer_brut(self):
        texte = SIMPLE.replace(
            "STATUS:TENTATIVE",
            "STATUS:TENTATIVE\r\nORGANIZER;CN=\"Cliente: Inc\":mailto:%s" % CLIENTE)
        data = self.config._parse_ics_vevent(texte)
        self.assertEqual(data["organizer"], "mailto:%s" % CLIENTE,
                         "le « : » d'un CN entre guillemets ne coupe pas la valeur")

    def test_un_ics_sans_organizer_n_en_dit_rien(self):
        self.assertIsNone(self.config._parse_ics_vevent(SIMPLE)["organizer"])

    def test_l_organizer_d_une_alarme_n_est_pas_celui_de_l_evenement(self):
        texte = SIMPLE.replace("TRIGGER:-PT15M", "TRIGGER:-PT15M\r\nORGANIZER:mailto:x@y.invalid")
        self.assertIsNone(self.config._parse_ics_vevent(texte)["organizer"])

    def test_adresse_normalisee(self):
        Event = self.env["calendar.event"]
        self.assertEqual(Event._bf_nc_courriel_organisateur("MAILTO:Cliente@Ailleurs.INVALID"),
                         "cliente@ailleurs.invalid")
        self.assertFalse(Event._bf_nc_courriel_organisateur("mailto:"))
        self.assertFalse(Event._bf_nc_courriel_organisateur(None))

    # -- un événement simple ------------------------------------------------

    def test_organisateur_de_chez_nous_devient_user_id(self):
        event = self._importer(organizer="mailto:COLLEGUE.orga@test.invalid")
        self.assertEqual(event.user_id, self.collegue,
                         "l'organisateur lu, pas celui qui fait tourner l'import")
        self.assertEqual(event.x_sync_organizer, "collegue.orga@test.invalid")
        if self.a_imip:
            self.assertFalse(event.x_imip_organizer)

    def test_le_login_suffit_a_reconnaitre_un_usager(self):
        self.collegue.login = "collegue.login.orga@test.invalid"
        event = self._importer(organizer="mailto:collegue.login.orga@test.invalid")
        self.assertEqual(event.user_id, self.collegue)

    def test_organisateur_externe_est_une_invitation_recue(self):
        self._exige_imip()
        event = self._importer(organizer="mailto:%s" % CLIENTE)
        self.assertEqual(event.x_imip_organizer, CLIENTE)
        self.assertEqual(event.x_sync_organizer, CLIENTE)
        self.assertEqual(event.user_id, self.importeur,
                         "un organisateur externe ne déplace pas user_id")
        if hasattr(event, "_bf_est_une_invitation_recue"):
            self.assertTrue(event._bf_est_une_invitation_recue())

    def test_ics_muet_ne_change_rien(self):
        event = self._importer(organizer="mailto:%s" % CLIENTE)
        self._importer(etag="v1", summary="Renommée")
        self.assertEqual(event.name, "Renommée")
        self.assertEqual(event.x_sync_organizer, CLIENTE,
                         "un .ics sans ORGANIZER ne dit pas que l'organisateur a changé")
        neuf = self._importer(uid="muet-orga", href="/muet-orga.ics")
        self.assertFalse(neuf.x_sync_organizer)
        self.assertEqual(neuf.user_id, self.importeur)

    def test_organisateur_devenu_interne_retire_la_marque_externe(self):
        self._exige_imip()
        event = self._importer(organizer="mailto:%s" % CLIENTE)
        self._importer(etag="v1", organizer="mailto:collegue.orga@test.invalid")
        self.assertFalse(event.x_imip_organizer)
        self.assertEqual(event.user_id, self.collegue)

    def test_un_marqueur_qui_ne_vient_pas_de_la_lecture_reste(self):
        """une invitation acceptée dans un client
        d'agenda (marqueur sans `x_sync_organizer`), poussée puis relue avec
        l'ORGANIZER que notre poussée a écrit depuis `user_id`."""
        self._exige_imip()
        event = self._importer()
        event.with_context(skip_nc_sync=True).write({"x_imip_organizer": CLIENTE})
        self._importer(etag="v1", organizer="mailto:collegue.orga@test.invalid")
        self.assertEqual(event.x_imip_organizer, CLIENTE)

    def test_odoobot_archive_reste_de_chez_nous(self):
        """🔴 Une poussée écrit l'ORGANIZER depuis `user_id` : un événement créé
        par un cron revient avec l'adresse d'OdooBot, archivé en Odoo 18. Lu
        comme externe, il devenait une invitation reçue et ses invités ne
        recevaient plus rien."""
        self._exige_imip()
        racine = self.env.ref("base.user_root")
        racine.partner_id.email = "odoobot.orga@test.invalid"
        self.assertFalse(racine.active)
        event = self._importer(organizer="mailto:odoobot.orga@test.invalid")
        self.assertFalse(event.x_imip_organizer)
        self.assertEqual(event.user_id, self.importeur,
                         "OdooBot n'est pas posé en organisateur")

    def test_personne_partie_reste_de_chez_nous(self):
        self._exige_imip()
        event = self._importer(organizer="mailto:parti.orga@test.invalid")
        self.assertFalse(event.x_imip_organizer, "ses rencontres restent les nôtres")
        self.assertEqual(event.user_id, self.importeur, "un usager archivé n'est pas posé")

    def test_une_invitation_recue_par_courriel_garde_son_organisateur(self):
        """`x_imip_organizer` d'un événement né par la voie iMIP authentifie
        ses annulations : la lecture ne le réécrit pas."""
        self._exige_imip()
        event = self._importer()
        event.with_context(skip_nc_sync=True).write({
            "x_imip_uid": "imip-orga@ailleurs.invalid",
            "x_imip_organizer": "vrai@ailleurs.invalid",
        })
        self._importer(etag="v1", organizer="mailto:autre@ailleurs.invalid")
        self.assertEqual(event.x_imip_organizer, "vrai@ailleurs.invalid")
        self._importer(etag="v2", organizer="mailto:collegue.orga@test.invalid")
        self.assertEqual(event.x_imip_organizer, "vrai@ailleurs.invalid")
        self.assertEqual(event.user_id, self.importeur,
                         "la voie iMIP retrouve l'événement par user_id")

    def test_deux_usagers_meme_adresse_le_detenteur_d_abord(self):
        self.collegue.email = self.detenteur.email
        event = self._importer(organizer="mailto:%s" % self.detenteur.email)
        self.assertEqual(event.user_id, self.detenteur)

    # -- une série ------------------------------------------------------------

    def test_serie_creee_toutes_les_occurrences_le_portent(self):
        self._exige_imip()
        base, occurrences = self._serie(organizer="mailto:%s" % CLIENTE)
        self.assertGreater(len(occurrences), 1)
        self.assertEqual(set(occurrences.mapped("x_imip_organizer")), {CLIENTE})
        self.assertEqual(set(occurrences.mapped("x_sync_organizer")), {CLIENTE})

    def test_serie_interne_user_id_sur_chaque_occurrence(self):
        _base, occurrences = self._serie(organizer="mailto:collegue.orga@test.invalid")
        self.assertEqual(occurrences.user_id, self.collegue)
        self.assertEqual(set(occurrences.mapped("x_sync_organizer")),
                         {"collegue.orga@test.invalid"})

    def test_serie_inchangee_prend_l_organisateur_sur_place(self):
        """La série n'est pas recréée (ids gardés : OdJ et plages restent liés)."""
        self._exige_imip()
        base, occurrences = self._serie()
        ids = set(occurrences.ids)
        self.env["calendar.event"].create_from_nextcloud(
            self._donnees_serie(etag="v1", organizer="mailto:%s" % CLIENTE), self.config.id)
        apres = base.recurrence_id.calendar_event_ids
        self.assertEqual(set(apres.ids), ids, "série gardée en place")
        self.assertEqual(set(apres.mapped("x_imip_organizer")), {CLIENTE})

    def test_serie_recreee_depuis_un_ics_muet_garde_l_organisateur(self):
        """la règle change (la série est recréée) et le
        .ics ne porte pas d'ORGANIZER."""
        self._exige_imip()
        base, _occ = self._serie(organizer="mailto:%s" % CLIENTE)
        res = self.env["calendar.event"].create_from_nextcloud(
            self._donnees_serie(etag="v1", rrule="FREQ=WEEKLY;BYDAY=MO;COUNT=4"), self.config.id)
        neuve = self.env["calendar.event"].browse(res["id"]).recurrence_id.calendar_event_ids
        self.assertEqual(len(neuve), 4, "la série a bien été recréée")
        self.assertEqual(set(neuve.mapped("x_imip_organizer")), {CLIENTE})
        self.assertEqual(set(neuve.mapped("x_sync_organizer")), {CLIENTE})

    # -- le rattrapage (ETag inchangé) ----------------------------------------

    def test_rattrapage_d_un_evenement_deja_lu(self):
        self._exige_imip()
        event = self._importer()
        self.assertFalse(event.x_sync_organizer)
        data = self._donnees(organizer="mailto:%s" % CLIENTE)
        self.assertTrue(self.config._bf_nc_rattraper_sans_casser(event, data))
        self.assertEqual(event.x_imip_organizer, CLIENTE)
        self.assertFalse(self.config._bf_nc_rattraper_sans_casser(event, data),
                         "rien à refaire au passage suivant")

    def test_rattrapage_d_une_serie_deja_lue(self):
        base, occurrences = self._serie()
        data = self._donnees_serie(organizer="mailto:collegue.orga@test.invalid")
        porteur = occurrences.filtered("x_caldav_href")
        self.assertTrue(self.config._bf_nc_rattraper_sans_casser(porteur, data))
        self.assertEqual(base.recurrence_id.calendar_event_ids.user_id, self.collegue)

    def test_rattrapage_repare_une_occurrence_regeneree(self):
        """le porteur est à jour, une occurrence non."""
        base, occurrences = self._serie(organizer="mailto:collegue.orga@test.invalid")
        derniere = occurrences[-1]
        derniere.with_context(skip_nc_sync=True).write({"x_sync_organizer": False})
        porteur = occurrences.filtered("x_caldav_href")
        data = self._donnees_serie(organizer="mailto:collegue.orga@test.invalid")
        self.assertTrue(self.config._bf_nc_rattraper_sans_casser(porteur, data))
        self.assertEqual(derniere.x_sync_organizer, "collegue.orga@test.invalid")
        self.assertFalse(self.config._bf_nc_rattraper_sans_casser(porteur, data))

    def test_rattrapage_sans_organizer_ne_fait_rien(self):
        event = self._importer()
        self.assertFalse(self.config._bf_nc_rattraper_sans_casser(event, self._donnees()))


@tagged("post_install", "-at_install", "calendar_nextcloud_sync", "organisateur")
class TestOrganisateurGoogle(BaseGoogle):

    def test_self_met_le_detenteur_meme_si_l_adresse_differe(self):
        charge = self._charge()
        charge["organizer"] = {"email": "compte.google@gmail.invalid", "self": True}
        self.assertEqual(self._lire(charge), "created")
        event = self.env["calendar.event"].search([("x_nc_uid", "=", charge["id"])])
        self.assertEqual(event.user_id, self.detenteur)
        self.assertEqual(event.x_sync_organizer, "compte.google@gmail.invalid")
        if "x_imip_organizer" in event._fields:
            self.assertFalse(event.x_imip_organizer)

    def test_organisateur_externe_chez_google(self):
        if "x_imip_organizer" not in self.env["calendar.event"]._fields:
            raise unittest.SkipTest("bf_email_management non installé")
        charge = self._charge(organisateur_self=False)
        charge["organizer"] = {"email": "Client@Ailleurs-orga.invalid"}
        self._lire(charge)
        event = self.env["calendar.event"].search([("x_nc_uid", "=", charge["id"])])
        self.assertEqual(event.x_imip_organizer, "client@ailleurs-orga.invalid")

    def test_sans_organizer_rien_ne_bouge(self):
        charge = self._charge()
        del charge["organizer"]
        self._lire(charge)
        event = self.env["calendar.event"].search([("x_nc_uid", "=", charge["id"])])
        self.assertFalse(event.x_sync_organizer)
