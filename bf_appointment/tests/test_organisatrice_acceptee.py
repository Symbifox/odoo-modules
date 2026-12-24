"""La personne assignée garde sa réponse quand la réservation s'enregistre.

Le mécanisme : bf_appointment fait de la personne assignée l'ORGANISATRICE de
l'événement (`_bf_assigned_user`). Or `calendar.event.write` remet
l'organisatrice « à répondre » dès qu'un autre usager lui écrit `start` ou
`stop`, même à l'identique. La synchronisation de la réservation, qui tourne à
chaque enregistrement, réécrivait l'heure : la personne d'une combinaison
choisie à la main perdait son « accepté » de naissance (spécification 7.1 du
cœur), par « Planifier » comme par le chemin ordinaire, et toute réponse
qu'elle avait donnée s'effaçait au premier enregistrement suivant.

Ce que ces essais tiennent en place :

* combinaison choisie à la main : acceptée à la naissance, par les deux chemins ;
* une réponse donnée par la personne survit à un enregistrement sans
  déplacement ;
* attribution automatique : toujours « à répondre » (7.1, témoin) ;
* un vrai déplacement, ou un allongement au même début, écrit l'heure ; le
  déplacement remet la personne à répondre, comme Odoo le veut ;
* attribution automatique : une personne qui change à la même heure reste à
  répondre ;
* créneau de 20 min et événement hérité de 18.0.3.3.2 (fin à 19 min 48 s) :
  ni la fin ni la réponse ne bougent.
"""

import re
from datetime import datetime, timedelta

from odoo import Command, fields
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestOrganisatriceAcceptee(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tz="UTC"))
        cls.calendar = cls.env["resource.calendar"].create(
            {
                "name": "24/7 essai",
                "tz": "UTC",
                "attendance_ids": [
                    Command.create(
                        {
                            "name": f"J{d}",
                            "dayofweek": str(d),
                            "hour_from": 0.0,
                            "hour_to": 24.0,
                            "day_period": "morning",
                        }
                    )
                    for d in range(7)
                ],
            }
        )
        cls.conseillere = new_test_user(
            cls.env,
            login="conseillere_essai",
            name="Conseillère essai",
            email="conseillere_essai@essai.invalid",
            groups="base.group_user",
        )
        cls.ressource = cls.env["resource.resource"].create(
            {
                "name": "Conseillère essai",
                "resource_type": "user",
                "user_id": cls.conseillere.id,
                "calendar_id": cls.calendar.id,
                "tz": "UTC",
            }
        )
        cls.combinaison = cls.env["resource.booking.combination"].create(
            {
                "resource_ids": [Command.set(cls.ressource.ids)],
            }
        )
        cls.type = cls.env["resource.booking.type"].create(
            {
                "name": "Type essai",
                "duration": 1.0,
                "slot_duration": 1.0,
                "modifications_deadline": 0.0,
                "combination_assignment": "sorted",
                "resource_calendar_id": cls.calendar.id,
                "combination_rel_ids": [
                    Command.create(
                        {"sequence": 1, "combination_id": cls.combinaison.id}
                    ),
                ],
            }
        )
        # 20 min = 0,33 h : la réservation calcule sa fin sans arrondi
        # (19 min 48 s), l'agenda la dérive de sa durée.
        cls.type_20 = cls.type.copy({"name": "Type essai 20 min"})
        cls.type_20.write({"duration": 1 / 3, "slot_duration": 1 / 3})
        # Une deuxième personne, et un type qui offre les deux (changement de
        # personne à la même heure).
        cls.conseillere_2 = new_test_user(
            cls.env,
            login="conseillere_essaib",
            name="Conseillère essai B",
            email="conseillere_essaib@essai.invalid",
            groups="base.group_user",
        )
        cls.ressource_2 = cls.env["resource.resource"].create(
            {
                "name": "Conseillère essai B",
                "resource_type": "user",
                "user_id": cls.conseillere_2.id,
                "calendar_id": cls.calendar.id,
                "tz": "UTC",
            }
        )
        cls.combinaison_2 = cls.env["resource.booking.combination"].create(
            {"resource_ids": [Command.set(cls.ressource_2.ids)]}
        )
        cls.type_deux = cls.type.copy({"name": "Type essai deux personnes"})
        cls.type_deux.combination_rel_ids = [
            Command.clear(),
            Command.create({"sequence": 1, "combination_id": cls.combinaison.id}),
            Command.create({"sequence": 2, "combination_id": cls.combinaison_2.id}),
        ]
        cls.client = cls.env["res.partner"].create(
            {
                "name": "Client essai",
                "email": "client_essai@essai.invalid",
            }
        )
        cls.debut = (fields.Datetime.now() + timedelta(days=10)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )

    def _reservation(self, a_la_main=True, debut=None, type_=None, partenaires=None):
        valeurs = {
            "type_id": (type_ or self.type).id,
            "partner_ids": [Command.set((partenaires or self.client).ids)],
            "combination_auto_assign": not a_la_main,
        }
        if a_la_main:
            valeurs["combination_id"] = self.combinaison.id
        if debut:
            valeurs["start"] = debut
        return self.env["resource.booking"].create(valeurs)

    def _etat(self, reservation):
        self.env.flush_all()
        participant = reservation.meeting_id.attendee_ids.filtered(
            lambda a: a.partner_id == self.conseillere.partner_id
        )
        self.assertEqual(len(participant), 1)
        return participant.state

    def _planifier(self, reservation, minutes=60):
        contexte = reservation.action_schedule()["context"]
        self.env["calendar.event"].with_context(**contexte).create(
            {
                "name": "Planifiée essai",
                "start": self.debut,
                "stop": self.debut + timedelta(minutes=minutes),
            }
        )
        return reservation

    def test_planifier_a_la_main_l_organisatrice_nait_acceptee(self):
        reservation = self._planifier(self._reservation())
        # Le préalable du défaut : c'est bien elle l'organisatrice, et ce
        # n'est pas elle qui écrit.
        self.assertEqual(reservation.meeting_id.user_id, self.conseillere)
        self.assertNotEqual(self.env.user, self.conseillere)
        self.assertEqual(self._etat(reservation), "accepted")

    def test_chemin_ordinaire_a_la_main_l_organisatrice_nait_acceptee(self):
        reservation = self._reservation(debut=self.debut)
        self.assertEqual(reservation.meeting_id.user_id, self.conseillere)
        self.assertEqual(self._etat(reservation), "accepted")

    def test_enregistrer_sans_deplacer_garde_sa_reponse(self):
        for chemin in ("planifier", "ordinaire"):
            with self.subTest(chemin=chemin):
                if chemin == "planifier":
                    reservation = self._planifier(self._reservation())
                else:
                    reservation = self._reservation(
                        debut=self.debut + timedelta(days=1)
                    )
                participant = reservation.meeting_id.attendee_ids.filtered(
                    lambda a: a.partner_id == self.conseillere.partner_id
                )
                # Une réponse qu'elle donne elle-même, et qui n'est pas celle
                # de naissance : on voit qu'elle est gardée, pas recalculée.
                participant.with_user(self.conseillere).do_decline()
                self.assertEqual(self._etat(reservation), "declined")
                reservation.write({"name": f"Renommée essai {chemin}"})
                self.assertEqual(
                    reservation.meeting_id.name, f"Renommée essai {chemin}"
                )
                self.assertEqual(self._etat(reservation), "declined")

    def test_attribution_automatique_reste_a_repondre(self):
        reservation = self._reservation(a_la_main=False, debut=self.debut)
        self.assertEqual(reservation.combination_id, self.combinaison)
        self.assertEqual(reservation.meeting_id.user_id, self.conseillere)
        self.assertEqual(self._etat(reservation), "needsAction")
        reservation.write({"name": "Renommée essai auto"})
        self.assertEqual(self._etat(reservation), "needsAction")

    def test_vrai_deplacement_ecrit_l_heure_et_remet_a_repondre(self):
        reservation = self._reservation(debut=self.debut)
        self.assertEqual(self._etat(reservation), "accepted")
        nouveau = self.debut + timedelta(hours=3)
        reservation.write({"start": nouveau})
        self.assertEqual(reservation.meeting_id.start, nouveau)
        self.assertEqual(reservation.meeting_id.stop, nouveau + timedelta(hours=1))
        self.assertEqual(self._etat(reservation), "needsAction")

    def test_allonger_sans_deplacer_ecrit_la_fin(self):
        """Même début, autre fin : l'heure part quand même à l'événement."""
        reservation = self._reservation(debut=self.debut)
        reservation.write({"duration": 2.0})
        self.assertEqual(reservation.meeting_id.start, self.debut)
        self.assertEqual(reservation.meeting_id.stop, self.debut + timedelta(hours=2))

    def _enregistrer_trois_fois(self, reservation, etat):
        """Trois enregistrements sans déplacement : l'événement ne bouge pas
        d'une seconde, et la personne garde son état."""
        evenement = reservation.meeting_id
        creneau = (evenement.start, evenement.stop)
        for i in range(3):
            reservation.write({"name": f"Enregistrée essai {i}"})
            self.env.flush_all()
            self.assertEqual((evenement.start, evenement.stop), creneau)
            self.assertEqual(self._etat(reservation), etat)

    def test_vingt_minutes_par_planifier(self):
        reservation = self._planifier(self._reservation(type_=self.type_20), minutes=20)
        self.assertEqual(
            reservation.meeting_id.stop, self.debut + timedelta(minutes=20)
        )
        self.assertEqual(self._etat(reservation), "accepted")
        self._enregistrer_trois_fois(reservation, "accepted")

    def test_vingt_minutes_apres_un_glissement_dans_l_agenda(self):
        reservation = self._reservation(type_=self.type_20, debut=self.debut)
        evenement = reservation.meeting_id
        # Glissé d'une heure dans l'agenda : la réservation suit l'événement,
        # avec la durée arrondie de l'agenda (0,33 h).
        evenement.write(
            {
                "start": evenement.start + timedelta(hours=1),
                "stop": evenement.stop + timedelta(hours=1),
            }
        )
        self.assertEqual(reservation.start, self.debut + timedelta(hours=1))
        participant = evenement.attendee_ids.filtered(
            lambda a: a.partner_id == self.conseillere.partner_id
        )
        participant.with_user(self.conseillere).do_accept()
        self._enregistrer_trois_fois(reservation, "accepted")

    def test_vingt_minutes_glissee_puis_delai_depasse_on_renomme_encore(self):
        """Renommer n'est pas déplacer : la garde de délai de bf_booking ne
        refuse pas un usager sans le rôle de gestionnaire."""
        agent = new_test_user(
            self.env,
            login="agent_essai",
            groups="base.group_user,bf_booking.group_user",
        )
        reservation = self._reservation(
            type_=self.type_20,
            debut=self.debut,
            partenaires=self.client | agent.partner_id,
        )
        evenement = reservation.meeting_id
        evenement.write(
            {
                "start": evenement.start + timedelta(hours=1),
                "stop": evenement.stop + timedelta(hours=1),
            }
        )
        reservation.write({"name": "Après le glissement essai"})
        self.type_20.modification_lock_hours = 1_000_000.0
        self.assertFalse(reservation.with_user(agent).is_modifiable)
        for i in range(3):
            reservation.with_user(agent).write({"name": f"Renommée essai {i}"})
            self.env.flush_all()
        self.assertEqual(reservation.meeting_id.name, "Renommée essai 2")

    def _etat_de(self, reservation, usager):
        self.env.flush_all()
        participant = reservation.meeting_id.attendee_ids.filtered(
            lambda a: a.partner_id == usager.partner_id
        )
        self.assertEqual(len(participant), 1)
        return participant.state

    def test_auto_la_personne_change_a_la_meme_heure_reste_a_repondre(self):
        reservation = self._reservation(
            a_la_main=False, debut=self.debut, type_=self.type_deux
        )
        self.assertEqual(reservation.combination_id, self.combinaison)
        reservation.write({"combination_id": self.combinaison_2.id})
        self.assertEqual(reservation.meeting_id.user_id, self.conseillere_2)
        self.assertEqual(reservation.meeting_id.start, self.debut)
        self.assertEqual(self._etat_de(reservation, self.conseillere_2), "needsAction")
        reservation.write({"name": "Renommée essai auto B"})
        self.assertEqual(self._etat_de(reservation, self.conseillere_2), "needsAction")

    def test_cocher_auto_quand_la_personne_est_absente(self):
        """Le chemin du formulaire : la personne choisie à la main devient
        absente, on coche « Attribution automatique », l'autre est choisie."""
        reservation = self._reservation(debut=self.debut, type_=self.type_deux)
        self.env["resource.calendar.leaves"].create(
            {
                "name": "Absente essai",
                "resource_id": self.ressource.id,
                "calendar_id": self.calendar.id,
                "date_from": self.debut - timedelta(hours=2),
                "date_to": self.debut + timedelta(hours=4),
            }
        )
        reservation.write({"combination_auto_assign": True})
        self.assertEqual(reservation.combination_id, self.combinaison_2)
        self.assertEqual(reservation.meeting_id.user_id, self.conseillere_2)
        self.assertEqual(self._etat_de(reservation, self.conseillere_2), "needsAction")

    def _heritee_de_3_3_2(self, partenaires=None):
        """Un « Planifier » de 20 min né en 18.0.3.3.2 : l'événement a été
        réécrit à la fin de la réservation (19 min 48 s), durée 0,33 des deux
        côtés. Les locataires en ont ; la personne a accepté depuis."""
        reservation = self._planifier(
            self._reservation(type_=self.type_20, partenaires=partenaires),
            minutes=20,
        )
        fin = self.debut + timedelta(minutes=19, seconds=48)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE calendar_event SET stop = %s, duration = 0.33 WHERE id = %s",
            (fin, reservation.meeting_id.id),
        )
        self.env.cr.execute(
            "UPDATE resource_booking SET stop = %s, duration = 0.33 WHERE id = %s",
            (fin, reservation.id),
        )
        self.env.invalidate_all()
        reservation.meeting_id.attendee_ids.filtered(
            lambda a: a.partner_id == self.conseillere.partner_id
        ).with_user(self.conseillere).do_accept()
        self.assertEqual(reservation.meeting_id.stop, fin)
        return reservation

    def test_heritee_delai_depasse_on_renomme_sans_toucher_la_fin(self):
        agent = new_test_user(
            self.env,
            login="agent_essaib",
            groups="base.group_user,bf_booking.group_user",
        )
        reservation = self._heritee_de_3_3_2(self.client | agent.partner_id)
        fin = reservation.meeting_id.stop
        self.type_20.modification_lock_hours = 1_000_000.0
        for i in range(2):
            reservation.with_user(agent).write({"name": f"Héritée essai {i}"})
            self.env.flush_all()
            self.assertEqual(reservation.meeting_id.stop, fin)
        self.assertEqual(self._etat(reservation), "accepted")

    def test_heritee_type_change_a_duree_egale_au_centieme(self):
        """Le formulaire renvoie la durée du nouveau type (1/3) : égale au
        centième à celle de l'événement (0,33), ce n'est pas un déplacement."""
        reservation = self._heritee_de_3_3_2()
        autre = self.type_20.copy({"name": "Type essai 20 min bis"})
        autre.write({"duration": 1 / 3, "slot_duration": 1 / 3})
        reservation.write({"type_id": autre.id, "duration": 1 / 3})
        self.assertEqual(self._etat(reservation), "accepted")

    # ------------------------------------------------------------------
    # 18.0.3.3.5 : la personne qui n'est plus assignée s'en va
    # ------------------------------------------------------------------

    def test_la_personne_qui_n_est_plus_assignee_quitte_l_evenement(self):
        reservation = self._reservation(debut=self.debut, type_=self.type_deux)
        self.assertEqual(self._etat(reservation), "accepted")
        reservation.write({"combination_id": self.combinaison_2.id})
        evenement = reservation.meeting_id
        self.assertNotIn(self.conseillere.partner_id, evenement.partner_ids)
        self.assertEqual(evenement.user_id, self.conseillere_2)
        self.assertEqual(self._etat_de(reservation, self.conseillere_2), "accepted")
        self.assertIn(self.client, evenement.partner_ids)

    def test_auto_la_personne_qui_part_quitte_l_evenement(self):
        reservation = self._reservation(
            a_la_main=False, debut=self.debut, type_=self.type_deux
        )
        reservation.write({"combination_id": self.combinaison_2.id})
        self.assertNotIn(
            self.conseillere.partner_id, reservation.meeting_id.partner_ids
        )

    def test_k_parmi_n_ne_compte_que_les_ressources_retenues(self):
        deux = self.env["resource.booking.combination"].create(
            {
                "resource_ids": [Command.set((self.ressource | self.ressource_2).ids)],
                "min_required": 1,
            }
        )
        type_k = self.type.copy(
            {
                "name": "Type essai K parmi N",
                "combination_rel_ids": [Command.create({"combination_id": deux.id})],
            }
        )
        reservation = self.env["resource.booking"].create(
            {
                "type_id": type_k.id,
                "partner_ids": [Command.set(self.client.ids)],
                "combination_auto_assign": False,
                "combination_id": deux.id,
                "start": self.debut,
            }
        )
        retenue = reservation.attendee_resource_ids
        # Le premier sous-ensemble libre, dans l'ordre des identifiants.
        self.assertEqual(retenue, self.ressource)
        self.assertEqual(
            reservation._bf_partenaires_des_ressources(), retenue.user_id.partner_id
        )
        evenement = reservation.meeting_id
        self.assertIn(retenue.user_id.partner_id, evenement.partner_ids)
        # Celle qui n'est pas retenue, ajoutée à la main dans l'agenda : elle
        # n'était pas engagée par la réservation, elle reste.
        evenement.partner_ids = [Command.link(self.conseillere_2.partner_id.id)]
        reservation.write({"combination_id": self.combinaison.id})
        evenement = reservation.meeting_id
        self.assertIn(self.conseillere.partner_id, evenement.partner_ids)
        self.assertIn(self.conseillere_2.partner_id, evenement.partner_ids)

    def test_vingt_minutes_la_reservation_et_l_evenement_finissent_ensemble(self):
        reservation = self._planifier(
            self._reservation(type_=self.type_20), minutes=20
        )
        fin = self.debut + timedelta(minutes=20)
        self.assertEqual(reservation.meeting_id.stop, fin)
        self.assertEqual(reservation.stop, fin)
        reservation.write({"name": "Renommée essai fin"})
        self.assertEqual(reservation.stop, fin)
        self.assertEqual(reservation.meeting_id.stop, fin)
        # Le fichier .ics du client finit lui aussi à la minute (0,33 h).
        self.assertEqual(reservation.duration, 0.33)
        ics = reservation._generate_ics_data().decode()
        debut = re.search(r"DTSTART[^:]*:(\d{8}T\d{6})", ics).group(1)
        fin_ics = re.search(r"DTEND[^:]*:(\d{8}T\d{6})", ics).group(1)
        ecart = datetime.strptime(fin_ics, "%Y%m%dT%H%M%S") - datetime.strptime(  # noqa: DTZ007
            debut, "%Y%m%dT%H%M%S"
        )
        self.assertEqual(ecart, timedelta(minutes=20))
