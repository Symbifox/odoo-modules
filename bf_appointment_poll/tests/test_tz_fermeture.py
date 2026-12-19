"""D'où vient le fuseau de la page de vote, et les plages que l'agenda
n'offre plus.

Deux défauts corrigés :

1. une répondante a vu toutes les plages dans le fuseau de l'organisateur,
   qui avait ouvert SON lien depuis un autre continent : la page avait
   retenu le fuseau de son navigateur à lui ;
2. une fermeture d'agenda posée après les plages ne s'est vue nulle part : une
   répondante a encore voté sur des plages toutes fermées, et la fixation a été
   refusée sans explication.
"""

import base64
import re
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged


class _Monture:
    """Un type 24/7 sur une ressource PERSONNE : ses événements occupés la
    retiennent, ce qu'il faut pour éprouver la retenue bloquante."""

    @classmethod
    def _monter(cls):
        cls.env = cls.env(context=dict(
            cls.env.context, tracking_disable=True, tz="UTC"))
        cls.organisateur = new_test_user(
            cls.env, login="org_essai", groups="base.group_user",
            name="Organisatrice essai", tz="Pacific/Auckland")
        cls.calendrier = cls.env["resource.calendar"].create({
            "name": "24/7 essai",
            "tz": "UTC",
            "attendance_ids": [
                Command.create({
                    "name": f"Jour {d}", "dayofweek": str(d),
                    "hour_from": 0.0, "hour_to": 24.0, "day_period": "morning",
                })
                for d in range(7)
            ],
        })
        cls.ressource = cls.env["resource.resource"].create({
            "name": "Organisatrice essai",
            "calendar_id": cls.calendrier.id,
            "resource_type": "user",
            "user_id": cls.organisateur.id,
            "tz": "UTC",
        })
        combinaison = cls.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([cls.ressource.id])],
        })
        cls.type_ = cls.env["resource.booking.type"].create({
            "name": "Type essai",
            "duration": 1.0,
            "slot_duration": 1.0,
            "modifications_deadline": 0.0,
            "combination_assignment": "sorted",
            "resource_calendar_id": cls.calendrier.id,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": combinaison.id}),
            ],
        })
        cls.poll = cls.env["appointment.poll"].create({
            "name": "Sondage essai",
            "type_id": cls.type_.id,
            "user_id": cls.organisateur.id,
        })
        cls.fiche = cls.env["res.partner"].create({
            "name": "Répondante de Toronto",
            "email": "toronto@test.invalid",
            "tz": "America/Toronto",
        })
        cls.repondante = cls.env["appointment.poll.participant"].create({
            "poll_id": cls.poll.id,
            "email": "toronto@test.invalid",
            "partner_id": cls.fiche.id,
        })
        base = (fields.Datetime.now() + timedelta(days=4)).replace(
            minute=0, second=0, microsecond=0)
        cls.plages = cls.env["appointment.poll.slot"].create([
            {"poll_id": cls.poll.id,
             "start": base + timedelta(hours=i),
             "stop": base + timedelta(hours=i + 1)}
            for i in range(3)
        ])

    def _fermer(self, plage):
        """Une fermeture d'agenda sur CETTE plage."""
        return self.env["resource.calendar.leaves"].create({
            "name": "Horaire fermé",
            "calendar_id": self.calendrier.id,
            "resource_id": self.ressource.id,
            "date_from": plage.start,
            "date_to": plage.stop,
            "time_type": "leave",
        })

    def _frais(self, enregistrements):
        """`is_bookable` n'a pas de `depends` : on relit après chaque geste."""
        enregistrements.invalidate_recordset()
        return enregistrements


@tagged("bf_appointment_poll", "post_install", "-at_install")
class TestFuseau(_Monture, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter()

    def test_a_captured_browser_zone_yields_to_the_contact(self):
        """🔴 Le défaut lui-même : le témoin d'un AUTRE navigateur gagnait."""
        self.repondante._remember_tz("Pacific/Auckland")
        self.assertEqual(self.repondante.tz, "Pacific/Auckland")
        self.assertFalse(self.repondante.tz_chosen, "un témoin n'est pas un choix")
        self.assertEqual(self.repondante._display_tz(), "America/Toronto",
                         "le fuseau capté a battu la fiche")

    def test_a_choice_on_screen_beats_the_contact(self):
        self.assertTrue(self.repondante._set_tz("Europe/Paris"))
        self.assertTrue(self.repondante.tz_chosen)
        self.assertEqual(self.repondante._display_tz(), "Europe/Paris")

    def test_the_browser_still_serves_when_there_is_no_contact(self):
        sans_fiche = self.env["appointment.poll.participant"].create({
            "poll_id": self.poll.id, "email": "libre@test.invalid"})
        sans_fiche._remember_tz("Europe/Lisbon")
        self.assertEqual(sans_fiche._display_tz(), "Europe/Lisbon")

    def test_a_written_zone_is_a_choice_and_a_cleared_one_is_not(self):
        self.repondante.tz = "America/Vancouver"
        self.assertTrue(self.repondante.tz_chosen)
        self.assertEqual(self.repondante._display_tz(), "America/Vancouver")
        self.repondante.tz = False
        self.assertFalse(self.repondante.tz_chosen)
        neuf = self.env["appointment.poll.participant"].create({
            "poll_id": self.poll.id, "email": "ecrit@test.invalid",
            "tz": "Asia/Tokyo"})
        self.assertTrue(neuf.tz_chosen)

    def test_a_self_signup_zone_is_only_captured(self):
        """L'inscription libre passe le témoin à `create` : capté, pas choisi."""
        self.poll.write({"self_signup": True, "state": "open"})
        inscrit, motif = self.poll._self_signup_join(
            "Libre", "inscrit@test.invalid", tz="Pacific/Auckland")
        self.assertTrue(inscrit, motif)
        self.assertEqual(inscrit.tz, "Pacific/Auckland")
        self.assertFalse(inscrit.tz_chosen)

    def test_the_device_notice(self):
        self.assertEqual(
            self.repondante._device_tz_differs("Pacific/Auckland", "America/Toronto"),
            "Pacific/Auckland")
        self.assertFalse(
            self.repondante._device_tz_differs("America/Montreal", "America/Toronto"),
            "même heure : rien à dire")
        self.assertFalse(self.repondante._device_tz_differs(None, "America/Toronto"))
        self.assertFalse(
            self.repondante._device_tz_differs("Mars/Olympus_Mons", "America/Toronto"))
        self.repondante._set_tz("America/Toronto")
        self.assertFalse(
            self.repondante._device_tz_differs("Pacific/Auckland", "America/Toronto"),
            "elle a choisi : on ne lui repropose rien")

    def test_the_device_notice_survives_the_clock_change(self):
        """`utcoffset(naïf)` lisait l'heure UTC comme
        une heure LOCALE, et levait dans le trou de l'heure d'été comme dans
        l'heure doublée : erreur 500 sur la page de vote, une heure durant."""
        cas = [
            # 02 h 30 n'existe pas à Toronto le 14 mars 2027 (trou).
            ("2027-03-14 02:30:00", "Europe/Paris", "America/Toronto",
             "Europe/Paris"),
            ("2027-03-14 02:30:00", "America/New_York", "America/Toronto",
             False),
            # 02 h 30 existe deux fois à Auckland le 4 avril 2027 (doublée).
            ("2027-04-04 02:30:00", "America/Toronto", "Pacific/Auckland",
             "America/Toronto"),
            # 06 h 30 UTC : Toronto est encore à -5, comme Bogota. Lue comme
            # heure locale, elle passait déjà à -4 : faux avis, sans erreur.
            ("2027-03-14 06:30:00", "America/Bogota", "America/Toronto",
             False),
        ]
        for quand, appareil, lecteur, attendu in cas:
            maintenant = fields.Datetime.to_datetime(quand)
            with self.subTest(maintenant=quand, appareil=appareil), \
                    patch.object(fields.Datetime, "now",
                                 staticmethod(lambda *a, m=maintenant, **k: m)):
                self.assertEqual(
                    self.repondante._device_tz_differs(appareil, lecteur), attendu)


@tagged("bf_appointment_poll", "post_install", "-at_install")
class TestFermeture(_Monture, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter()

    def test_every_slot_is_bookable_on_an_open_calendar(self):
        self.assertTrue(all(self.plages.mapped("is_bookable")))
        self.assertEqual(self.poll.unbookable_slot_count, 0)

    def test_a_closure_marks_the_slot(self):
        self._fermer(self.plages[1])
        plages = self._frais(self.plages)
        self.assertEqual(plages.mapped("is_bookable"), [True, False, True])
        self.assertEqual(self._frais(self.poll).unbookable_slot_count, 1)

    def test_another_busy_event_marks_the_slot(self):
        """L'agenda de l'organisatrice compte : un autre rendez-vous ferme."""
        self.env["calendar.event"].create({
            "name": "Autre chose",
            "start": self.plages[2].start,
            "stop": self.plages[2].stop,
            "user_id": self.organisateur.id,
            "partner_ids": [Command.set(self.organisateur.partner_id.ids)],
            "show_as": "busy",
        })
        self.assertEqual(self._frais(self.plages).mapped("is_bookable"),
                         [True, True, False])

    def test_the_polls_own_blocking_hold_does_not_close_its_slot(self):
        """⚠️ Sans l'écart, chaque plage d'un sondage « bloquant » se
        déclarait fermée par sa propre retenue."""
        self.poll.hold_mode = "blocking"
        self.plages._create_hold()
        self.assertTrue(all(self.plages.hold_event_id.mapped(
            lambda e: e.show_as == "busy")))
        self.assertTrue(all(self._frais(self.plages).mapped("is_bookable")),
                        "la retenue du sondage a fermé sa propre plage")

    def test_scheduling_frees_an_overlapping_hold_of_the_poll(self):
        """Une plage voisine qui CHEVAUCHE la plage
        choisie la retenait encore. Dite réservable, elle était refusée à la
        fixation par le message technique du parent."""
        self.type_.slot_duration = 0.5
        self.poll.hold_mode = "blocking"
        decalee = self.env["appointment.poll.slot"].create({
            "poll_id": self.poll.id,
            "start": self.plages[0].start + timedelta(minutes=30),
            "stop": self.plages[0].stop + timedelta(minutes=30)})
        (self.plages | decalee)._create_hold()
        self.assertTrue(self._frais(decalee).is_bookable)
        self.poll.state = "closed"
        reservation = self.poll.action_schedule(decalee)
        self.assertEqual(reservation.start, decalee.start)

    def _ancre(self):
        """Une heure pleine, donc sur la grille du type 24/7 (au pas de
        30 min depuis 00 h 00 UTC). Assez loin pour que le bassin l'offre
        (il part d'une heure après maintenant), assez près pour tenir dans
        ses 60 premiers candidats, et dont la fenêtre éprouvée (une heure
        avant, deux heures et demie après) ne passe pas minuit."""
        t = (fields.Datetime.now() + timedelta(hours=3)).replace(
            minute=0, second=0, microsecond=0)
        if t.hour > 20:
            t = t.replace(hour=2) + timedelta(days=1)
        elif t.hour < 2:
            t = t.replace(hour=2)
        return t

    def _plage(self, debut, **kw):
        return self.env["appointment.poll.slot"].create({
            "poll_id": self.poll.id, "start": debut,
            "stop": debut + timedelta(hours=1), **kw})

    def test_scheduling_next_to_an_off_grid_hold(self):
        """Cas A : une retenue du sondage HORS grille (h + 15)
        décale la grille du parent, qui repart à la fin de chaque moment
        occupé. La voisine (h + 1 h 30), dite réservable, était refusée à la
        fixation par le message technique : `action_schedule` ne libérait que
        la plage choisie et celles qui la chevauchent."""
        self.type_.slot_duration = 0.5
        self.poll.hold_mode = "blocking"
        t = self._ancre()
        hors_grille = self._plage(t + timedelta(minutes=15))
        voisine = self._plage(t + timedelta(hours=1, minutes=30))
        (hors_grille | voisine)._create_hold()
        self.assertTrue(self._frais(voisine).is_bookable)
        self.poll.state = "closed"
        reservation = self.poll.action_schedule(voisine)
        self.assertEqual(reservation.start, voisine.start)
        self.assertFalse((hors_grille | voisine).hold_event_id)

    def test_open_mode_pool_join_and_schedule_read_the_same_grid(self):
        """Cas B (régression) : en « chacun propose », le bassin
        se calculait AVEC les retenues et offrait h + 1 h 45, une heure que
        `is_bookable`, calculé sans elles, déclarait fermée. On ne pouvait
        plus ni la rejoindre ni la fixer."""
        self.type_.slot_duration = 0.5
        self.poll.write({"hold_mode": "blocking", "slot_source": "open",
                         "state": "open"})
        t = self._ancre()
        hors_grille = self._plage(t + timedelta(minutes=15))
        hors_grille._create_hold()
        bassin = self.poll._slot_pool(self.repondante)
        cible = min(p for p in bassin if p >= hors_grille.stop)
        self.assertEqual(cible, t + timedelta(hours=1, minutes=30),
                         "le bassin a suivi la grille décalée par la retenue")
        neuve = self.poll._add_slot_from_pool(self.repondante, cible)
        self.assertTrue(neuve)
        self.assertTrue(neuve.hold_event_id)
        self.assertTrue(self._frais(neuve).is_bookable,
                        "le bassin a offert une plage que la fixation refuse")
        seconde = self.env["appointment.poll.participant"].create({
            "poll_id": self.poll.id, "email": "seconde@test.invalid"})
        self.assertEqual(self.poll._add_slot_from_pool(seconde, cible), neuve,
                         "rejoindre la plage proposée a été refusé")
        self.poll.state = "closed"
        reservation = self.poll.action_schedule(self._frais(neuve))
        self.assertEqual(reservation.start, cible)

    def test_the_pool_skips_what_overlaps_a_held_slot(self):
        """Le bassin se lit désormais SANS les retenues du
        sondage. Il écarte donc lui-même les candidats qui chevauchent une
        plage retenue « occupée », comme la retenue le faisait avant ce changement,
        mais sur la grille non décalée. Une retenue « visible » (libre) ne
        les écartait pas : elle ne les écarte toujours pas."""
        self.type_.slot_duration = 0.5
        self.poll.write({"hold_mode": "blocking", "slot_source": "open",
                         "state": "open"})
        t = self._ancre()
        tenue = self._plage(t + timedelta(minutes=15))
        tenue._create_hold()
        bassin = set(self.poll._slot_pool(self.repondante))
        for minutes in (-30, 0, 30, 60):
            self.assertNotIn(t + timedelta(minutes=minutes), bassin,
                             "candidat qui chevauche la plage retenue")
        for minutes in (-60, 90):
            self.assertIn(t + timedelta(minutes=minutes), bassin)
        tenue._release_hold()
        self.poll.hold_mode = "visible"
        tenue._create_hold()
        self.assertEqual(tenue.hold_event_id.show_as, "free")
        bassin = set(self.poll._slot_pool(self.repondante))
        self.assertIn(t + timedelta(minutes=30), bassin,
                      "une retenue visible ne ferme rien")

    def test_a_past_slot_is_not_bookable(self):
        hier = fields.Datetime.now() - timedelta(days=1)
        passee = self.env["appointment.poll.slot"].create({
            "poll_id": self.poll.id, "start": hier,
            "stop": hier + timedelta(hours=1)})
        self.assertFalse(passee.is_bookable)

    def test_a_scheduled_poll_no_longer_checks(self):
        self._fermer(self.plages[0])
        self.poll.state = "cancelled"
        self.assertTrue(all(self._frais(self.plages).mapped("is_bookable")))

    def test_scheduling_a_closed_slot_says_why(self):
        self._fermer(self.plages[0])
        self.poll.state = "closed"
        # ⚠️ En anglais exprès : sur une base en fr_CA, le refus sort traduit ;
        # l'essai suivant le lit en français.
        with self.assertRaisesRegex(UserError, "no longer be booked"):
            self.poll.with_context(lang="en_US").action_schedule(
                self._frais(self.plages)[0])
        self.assertFalse(self.poll.booking_id)

    def test_the_refusal_reads_in_french(self):
        """Les refus et l'assistant n'avaient
        pas de traduction fr_CA (ni dans le .po, ni dans le .pot, sans quoi
        le .po est ignoré)."""
        self.env["res.lang"]._activate_lang("fr_CA")
        self._fermer(self.plages[0])
        self.poll.state = "closed"
        with self.assertRaisesRegex(UserError, "ne peut plus être réservé"):
            self.poll.with_context(lang="fr_CA").action_schedule(
                self._frais(self.plages)[0])

    def test_the_default_pick_skips_a_closed_slot(self):
        """La plage la mieux votée est fermée : on fixe la suivante."""
        Vote = self.env["appointment.poll.vote"]
        Vote.create({"participant_id": self.repondante.id,
                     "slot_id": self.plages[0].id, "answer": "yes"})
        self._fermer(self.plages[0])
        self.poll.state = "closed"
        reservation = self.poll.action_schedule()
        self.assertTrue(reservation)
        self.assertNotEqual(reservation.start, self.plages[0].start)

    def test_a_closed_slot_ranks_after_the_open_ones(self):
        Vote = self.env["appointment.poll.vote"]
        Vote.create({"participant_id": self.repondante.id,
                     "slot_id": self.plages[0].id, "answer": "yes"})
        self._fermer(self.plages[0])
        rang = self._frais(self.poll)._ranked_slots()
        self.assertEqual(rang[-1], self.plages[0],
                         "la plage fermée, même la mieux votée, passe en dernier")

    def test_the_wizard_refuses_when_nothing_is_bookable(self):
        for plage in self.plages:
            self._fermer(plage)
        self.poll.state = "closed"
        with self.assertRaisesRegex(UserError, "can still be booked"):
            self.poll.with_context(lang="en_US").action_schedule_and_open()

    def test_the_wizard_preselects_a_bookable_slot(self):
        Vote = self.env["appointment.poll.vote"]
        Vote.create({"participant_id": self.repondante.id,
                     "slot_id": self.plages[0].id, "answer": "yes"})
        self._fermer(self.plages[0])
        self.poll.state = "closed"
        assistant = self.env["appointment.poll.schedule.wizard"].with_context(
            default_poll_id=self.poll.id, lang="en_US").create({})
        self.assertNotEqual(assistant.slot_id, self.plages[0])
        self.assertIn("no longer bookable", assistant.apercu)

    def test_joining_a_closed_slot_is_refused(self):
        self.poll.write({"state": "open", "slot_source": "open"})
        self._fermer(self.plages[1])
        rendu = self.poll._add_slot_from_pool(self.repondante, self.plages[1].start)
        self.assertFalse(rendu)
        self.assertFalse(self.repondante.vote_ids, "un oui posé sur une plage fermée")

    def test_joining_an_open_slot_still_works(self):
        self.poll.write({"state": "open", "slot_source": "open"})
        rendu = self.poll._add_slot_from_pool(self.repondante, self.plages[1].start)
        self.assertEqual(rendu, self.plages[1])


@tagged("bf_appointment_poll", "post_install", "-at_install")
class TestPage(_Monture, HttpCase):
    """⚠️ Lancer avec `--db-filter` (voir `TestPollSelfSignupRoutes`)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter()
        cls.poll.state = "open"
        cls.employe = new_test_user(
            cls.env, login="emp_essai", password="emp-essai-Pass!",
            groups="base.group_user", name="Employé essai")

    def _page(self):
        return "/appointment/poll/%s" % self.repondante.access_token

    def _csrf(self, html_text):
        return re.search(
            r'name="csrf_token"[^>]*value="([^"]+)"', html_text).group(1)

    def _temoin(self, tz):
        self.opener.cookies.set("tz", tz)

    def test_an_employee_opening_the_link_leaves_no_zone(self):
        """🔴 L'organisateur ouvre le lien, la page retient
        SON fuseau. Plus rien ne se retient depuis une session interne."""
        self.authenticate("emp_essai", "emp-essai-Pass!")
        self._temoin("Pacific/Auckland")
        r = self.url_open(self._page())
        self.assertEqual(r.status_code, 200)
        self.repondante.invalidate_recordset()
        self.assertFalse(self.repondante.tz, "la session interne a laissé son fuseau")

    def test_an_employee_voting_leaves_no_zone(self):
        """La garde vaut aussi pour les gestes, pas seulement pour l'ouverture."""
        self.authenticate("emp_essai", "emp-essai-Pass!")
        self._temoin("Pacific/Auckland")
        r = self.url_open(self._page())
        self.url_open(self._page() + "/vote", data={
            "csrf_token": self._csrf(r.text),
            "slot_%d" % self.plages[0].id: "yes"})
        self.assertTrue(self.repondante.vote_ids, "le vote lui-même doit passer")
        self.repondante.invalidate_recordset()
        self.assertFalse(self.repondante.tz, "le vote d'un employé a laissé son fuseau")

    def test_an_employee_menu_choice_is_for_their_eyes_only(self):
        self.authenticate("emp_essai", "emp-essai-Pass!")
        r = self.url_open(self._page() + "?tz=Europe/Paris")
        self.assertEqual(r.status_code, 200)
        self.repondante.invalidate_recordset()
        self.assertFalse(self.repondante.tz)
        self.assertFalse(self.repondante.tz_chosen)

    def test_merely_opening_retains_nothing_voting_does(self):
        self._temoin("Pacific/Auckland")
        r = self.url_open(self._page())
        self.repondante.invalidate_recordset()
        self.assertFalse(self.repondante.tz, "l'ouverture seule a retenu un fuseau")
        self.url_open(self._page() + "/vote", data={
            "csrf_token": self._csrf(r.text),
            "slot_%d" % self.plages[0].id: "yes"})
        self.repondante.invalidate_recordset()
        self.assertEqual(self.repondante.tz, "Pacific/Auckland")
        self.assertFalse(self.repondante.tz_chosen)
        self.assertEqual(self.repondante._display_tz(), "America/Toronto")

    def test_a_public_menu_choice_is_kept(self):
        self.url_open(self._page() + "?tz=Europe/Paris")
        self.repondante.invalidate_recordset()
        self.assertEqual(self.repondante.tz, "Europe/Paris")
        self.assertTrue(self.repondante.tz_chosen)

    def test_the_page_offers_the_device_zone(self):
        self._temoin("Pacific/Auckland")
        r = self.url_open(self._page())
        self.assertIn("bf-poll-tz-appareil", r.text)
        self.assertIn("?tz=Pacific/Auckland", r.text)

    def test_no_notice_when_the_device_reads_the_same_hour(self):
        self._temoin("America/Montreal")
        r = self.url_open(self._page())
        self.assertNotIn("bf-poll-tz-appareil", r.text)

    def test_a_closed_slot_is_greyed_and_takes_no_vote(self):
        self._fermer(self.plages[1])
        r = self.url_open(self._page())
        self.assertEqual(r.text.count("bf-poll-slot-ferme\""), 1)
        bloc = re.search(
            r'name="slot_%d"[^>]*>' % self.plages[1].id, r.text).group(0)
        self.assertIn("disabled", bloc)
        ouverte = re.search(
            r'name="slot_%d"[^>]*>' % self.plages[0].id, r.text).group(0)
        self.assertNotIn("disabled", ouverte)
        r = self.url_open(self._page() + "/vote", data={
            "csrf_token": self._csrf(r.text),
            "slot_%d" % self.plages[0].id: "yes",
            "slot_%d" % self.plages[1].id: "yes"})
        self.assertIn("fermees=1", r.url)
        self.assertEqual(
            self.env["appointment.poll.vote"].search([
                ("participant_id", "=", self.repondante.id)]).slot_id,
            self.plages[0])


@tagged("bf_appointment_poll", "post_install", "-at_install")
class TestIcsDemandeur(_Monture, TransactionCase):
    """L'annonce de la rencontre joignait à CHAQUE participant le .ics du
    demandeur, avec ses liens à jeton (voir, modifier, annuler) : n'importe
    quel participant pouvait déplacer ou annuler la rencontre. Désormais
    le demandeur seul les garde (c'est le seul .ics
    à jetons qu'il reçoit à la fixation), les autres reçoivent le fichier
    d'invité du parent (bf_appointment 18.0.3.3.1)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter()
        cls.autre = cls.env["appointment.poll.participant"].create({
            "poll_id": cls.poll.id,
            "email": "autre@test.invalid",
            "partner_id": cls.env["res.partner"].create({
                "name": "Autre participant essai",
                "email": "autre@test.invalid",
            }).id,
        })
        cls.troisieme = cls.env["appointment.poll.participant"].create({
            "poll_id": cls.poll.id,
            "email": "troisieme@test.invalid",
        })

    def _ics(self, participant):
        envoi = self.env["mail.mail"].search([
            ("model", "=", "appointment.poll.participant"),
            ("res_id", "=", participant.id)])
        self.assertEqual(len(envoi), 1, "une annonce par participant")
        self.assertEqual(len(envoi.attachment_ids), 1,
                         "l'annonce porte UN fichier d'agenda")
        # Déplié (RFC 5545 §3.1) : un jeton coupé en fin de ligne se recolle.
        return base64.b64decode(envoi.attachment_ids.datas).decode().replace(
            "\r\n ", "")

    def test_only_the_booker_gets_the_token_links(self):
        self.poll.state = "closed"
        reservation = self.poll.action_schedule(self.plages[0])
        jeton = reservation.access_token
        self.assertTrue(jeton)
        participants = self.poll.participant_ids
        self.assertEqual(len(participants), 3)
        demandeur = participants.filtered(
            lambda p: p.partner_id == reservation.partner_id)
        self.assertEqual(len(demandeur), 1,
                         "le demandeur de la réservation est un participant")
        lien = f"/appointment/b/{reservation.id}/{jeton}"
        ics = self._ics(demandeur)
        # Voir (suivi du saut de ligne échappé de DESCRIPTION), modifier,
        # annuler : les trois lignes de `_generate_ics_data`.
        for suffixe in ("\\n", "/schedule", "/cancel"):
            self.assertIn(lien + suffixe, ics,
                          "le demandeur a perdu un de ses liens")
        for autre in participants - demandeur:
            ics = self._ics(autre)
            self.assertIn("BEGIN:VEVENT", ics)
            self.assertNotIn(
                jeton, ics,
                f"{autre.email} a reçu les liens à jeton du demandeur")
