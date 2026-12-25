# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Time off booked in the calendar sets the absence."""

import re
from datetime import date, datetime

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_calendar_leave.hooks import post_init_hook


@tagged("post_install", "-at_install")
class TestConges(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # English messages whatever the base speaks: the notes are read in the tests.
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, lang="en_US",
                                       no_mail_to_attendees=True, skip_nc_sync=True))
        cls.alice = new_test_user(cls.env, login="cg_alice", groups="base.group_user",
                                  tz="America/Toronto", lang="en_US")
        cls.bob = new_test_user(cls.env, login="cg_bob", groups="base.group_user",
                                tz="America/Toronto", lang="en_US")
        cls.conge = cls.env.ref("bf_calendar_leave.event_type_leave")
        cls.chef = new_test_user(
            cls.env, login="cg_chef", tz="America/Toronto", lang="en_US",
            groups="base.group_user,bf_email_management.group_email_admin")
        cls.autre = cls.env["calendar.event.type"].create({"name": "CG other"})

    def leave(self, user=None, first=date(2027, 7, 5), last=date(2027, 7, 16), **vals):
        user = user or self.alice
        return self.env["calendar.event"].with_user(user).create(dict({
            "name": "CG vacation", "allday": True, "start_date": first, "stop_date": last,
            "user_id": user.id, "partner_ids": [(6, 0, user.partner_id.ids)],
            "categ_ids": [(6, 0, self.conge.ids)]}, **vals))

    def absences(self, user=None):
        user = user or self.alice
        return self.env["bf.partner.absence"].sudo().with_context(active_test=False).search(
            [("partner_id", "=", user.partner_id.id)])

    def test_l_etiquette_existe_et_marque_le_conge(self):
        self.assertTrue(self.conge.bf_is_leave)
        post_init_hook(self.env)  # a second run changes nothing
        self.assertEqual(self.env.ref("bf_calendar_leave.event_type_leave"), self.conge)

    def test_un_conge_pose_l_absence_et_arme_le_repondeur(self):
        event = self.leave()
        absence = event.sudo().bf_leave_absence_id
        self.assertTrue(absence.active)
        self.assertEqual((absence.date_from, absence.date_to), (date(2027, 7, 5), date(2027, 7, 16)))
        self.assertEqual((absence.nature, absence.autoreply, absence.autoreply_decline_meetings),
                         ("vacation", True, True))
        self.assertTrue(absence.email_absence_id.active, "the out-of-office reply is armed")
        self.assertTrue(absence.email_absence_id.decline_meetings)
        self.assertEqual(event.show_as, "busy")

    def test_deplacer_le_conge_deplace_l_absence(self):
        event = self.leave()
        event.with_user(self.alice).write({"start_date": date(2027, 8, 2), "stop_date": date(2027, 8, 6)})
        absence = event.sudo().bf_leave_absence_id
        self.assertEqual((absence.date_from, absence.date_to), (date(2027, 8, 2), date(2027, 8, 6)))
        self.assertEqual(len(self.absences()), 1)

    def test_archiver_puis_restaurer(self):
        event = self.leave()
        absence = event.sudo().bf_leave_absence_id
        repondeur = absence.email_absence_id
        event.with_user(self.alice).write({"active": False})
        self.assertFalse(absence.active)
        self.assertFalse(repondeur.active, "the reply is switched off")
        event.with_user(self.alice).write({"active": True})
        self.assertTrue(absence.active)
        self.assertEqual(len(self.absences()), 1)

    def test_supprimer_archive_l_absence(self):
        event = self.leave()
        absence = event.sudo().bf_leave_absence_id
        event.with_user(self.alice).unlink()
        self.assertTrue(absence.exists())
        self.assertFalse(absence.active)

    def test_retirer_l_etiquette_retire_l_absence(self):
        event = self.leave()
        absence = event.sudo().bf_leave_absence_id
        event.with_user(self.alice).write({"categ_ids": [(6, 0, self.autre.ids)]})
        self.assertFalse(event.bf_is_leave)
        self.assertFalse(absence.active)

    def test_un_conge_a_l_heure_ne_pose_pas_d_absence(self):
        event = self.leave(allday=False, start=datetime(2027, 7, 5, 17), stop=datetime(2027, 7, 5, 21),
                           show_as="free")
        self.assertFalse(event.sudo().bf_leave_absence_id)
        self.assertEqual(event.show_as, "busy", "time off always closes the booking pages")

    def test_une_recurrence_ne_pose_pas_d_absence(self):
        event = self.leave(first=date(2027, 7, 2), last=date(2027, 7, 2), recurrency=True,
                           rrule_type="weekly", interval=1, count=3, fri=True)
        self.assertFalse(self.absences())
        self.assertTrue(event.recurrence_id)

    def test_un_collegue_n_arme_pas_le_repondeur_d_un_autre(self):
        event = self.env["calendar.event"].with_user(self.bob).create({
            "name": "CG not mine", "allday": True, "start_date": date(2027, 7, 5),
            "stop_date": date(2027, 7, 9), "user_id": self.alice.id,
            "partner_ids": [(6, 0, self.alice.partner_id.ids)],
            "categ_ids": [(6, 0, self.conge.ids)]})
        self.assertTrue(event.exists(), "the event is saved")
        self.assertFalse(self.absences().email_absence_id)
        self.assertFalse(event.sudo().bf_leave_absence_id)
        self.assertIn("does not set your absence", event.sudo().message_ids[:1].body)

    def test_une_absence_deja_la_ne_bloque_pas_le_conge(self):
        self.env["bf.partner.absence"].with_user(self.alice).create({
            "partner_id": self.alice.partner_id.id, "date_from": date(2027, 7, 1),
            "date_to": date(2027, 7, 8), "nature": "training"})
        event = self.leave()
        self.assertTrue(event.exists())
        self.assertFalse(event.sudo().bf_leave_absence_id)
        self.assertIn("does not set your absence", event.sudo().message_ids[:1].body)

    def test_le_contexte_ecarte_les_conges_des_recherches(self):
        event = self.leave()
        Event = self.env["calendar.event"].sudo()
        self.assertIn(event, Event.search([("id", "=", event.id)]))
        self.assertFalse(Event.with_context(bf_exclude_leave=(self.alice.id,)).search([("id", "=", event.id)]))
        # Only the time off of the users named: someone else's stays busy.
        self.assertIn(event, Event.with_context(bf_exclude_leave=(self.bob.id,)).search(
            [("id", "=", event.id)]))

    # ---------------------------------------------------------------- edge cases

    def test_le_superutilisateur_n_arme_pas_mais_desarme(self):
        """A calendar pull runs as superuser: it never sets someone's reply."""
        event = self.env["calendar.event"].create({
            "name": "CG pulled", "allday": True, "start_date": date(2027, 7, 5),
            "stop_date": date(2027, 7, 9), "user_id": self.alice.id,
            "partner_ids": [(6, 0, self.alice.partner_id.ids)],
            "categ_ids": [(6, 0, self.conge.ids)]})
        self.assertTrue(self.env.su)
        self.assertFalse(event.bf_leave_absence_id)
        self.assertIn("may set their out-of-office", event.message_ids[:1].body)
        armed = self.leave().with_env(self.env)
        absence = armed.bf_leave_absence_id
        armed.write({"categ_ids": [(6, 0, self.autre.ids)]})
        self.assertFalse(absence.active, "switching off stays open to anyone")

    def test_le_superutilisateur_ne_deplace_pas_le_repondeur(self):
        event = self.leave().with_env(self.env)
        absence = event.bf_leave_absence_id
        event.write({"start_date": date(2027, 9, 6), "stop_date": date(2027, 9, 10)})
        self.assertEqual((absence.date_from, absence.date_to), (date(2027, 7, 5), date(2027, 7, 16)))
        self.assertIn("may set their out-of-office", event.message_ids[:1].body)

    def test_un_administrateur_courriel_arme_pour_autrui(self):
        event = self.env["calendar.event"].with_user(self.chef).create({
            "name": "CG for Alice", "allday": True, "start_date": date(2027, 7, 5),
            "stop_date": date(2027, 7, 9), "user_id": self.alice.id,
            "partner_ids": [(6, 0, self.alice.partner_id.ids)],
            "categ_ids": [(6, 0, self.conge.ids)]})
        absence = event.sudo().bf_leave_absence_id
        self.assertTrue(absence.email_absence_id.active)
        # Her own time off is hers, accepted: never declined by her absence.
        mien = event.sudo().attendee_ids.filtered(lambda a: a.partner_id == self.alice.partner_id)
        self.assertEqual(mien.state, "accepted")
        self.env["bf.email.absence"].sudo()._cron_decline_meetings()
        self.assertEqual(mien.state, "accepted")

    def test_changer_d_organisateur_eteint_l_ancien_repondeur(self):
        event = self.leave()
        ancienne = event.sudo().bf_leave_absence_id
        event.with_user(self.chef).write({"user_id": self.bob.id,
                                          "partner_ids": [(6, 0, self.bob.partner_id.ids)]})
        self.assertFalse(ancienne.active)
        self.assertFalse(ancienne.email_absence_id.active)
        self.assertEqual(event.sudo().bf_leave_absence_id.partner_id, self.bob.partner_id)

    def test_un_conge_trop_long_n_arme_rien(self):
        event = self.leave(first=date(2027, 1, 4), last=date(2027, 6, 30))
        self.assertFalse(event.sudo().bf_leave_absence_id)
        self.assertIn("more than", event.sudo().message_ids[:1].body)

    def test_libre_redevient_occupe(self):
        event = self.leave()
        event.with_user(self.alice).write({"show_as": "free"})
        self.assertEqual(event.show_as, "busy")

    def test_aucun_rappel_sur_sa_propre_fiche(self):
        absence = self.leave().sudo().bf_leave_absence_id
        self.assertFalse(absence.reminder)
        self.assertFalse(self.env["mail.activity"].sudo().search([
            ("res_model", "=", "res.partner"), ("res_id", "=", self.alice.partner_id.id)]))

    def test_la_detection_par_titre_reste_quand_le_conge_ne_tient_rien(self):
        Absence = self.env["bf.email.absence"]
        pattern = re.compile("(?i)vacances")
        tenu = self.leave(name="Vacances")
        self.assertFalse(Absence._calendar_event_arms(self.alice, tenu, pattern))
        refuse = self.env["calendar.event"].with_user(self.bob).create({
            "name": "Vacances", "allday": True, "start_date": date(2027, 9, 6),
            "stop_date": date(2027, 9, 9), "user_id": self.alice.id,
            "partner_ids": [(6, 0, self.alice.partner_id.ids)],
            "categ_ids": [(6, 0, self.conge.ids)]})
        self.assertTrue(Absence._calendar_event_arms(self.alice, refuse, pattern))

    def test_l_absence_par_titre_cede_la_place(self):
        event = self.env["calendar.event"].with_user(self.alice).create({
            "name": "CG by title", "allday": True, "start_date": date(2027, 7, 5),
            "stop_date": date(2027, 7, 9), "user_id": self.alice.id,
            "partner_ids": [(6, 0, self.alice.partner_id.ids)]})
        titre = self.env["bf.email.absence"].sudo().create({
            "name": "CG title", "user_id": self.alice.id, "source": "calendar", "calendar_event_id": event.id,
            "date_from": datetime(2027, 7, 5), "date_to": datetime(2027, 7, 9, 23, 59)})
        event.with_user(self.alice).write({"categ_ids": [(6, 0, self.conge.ids)]})
        self.assertFalse(titre.active)
        self.assertTrue(event.sudo().bf_leave_absence_id.email_absence_id.active)

    def test_la_case_d_une_etiquette_en_usage_ne_bascule_pas(self):
        self.leave()
        with self.assertRaises(UserError):
            self.conge.write({"bf_is_leave": False})
        neuve = self.env["calendar.event"].create({"name": "CG plain", "start": datetime(2027, 7, 5, 14),
                                                   "stop": datetime(2027, 7, 5, 15),
                                                   "categ_ids": [(6, 0, self.autre.ids)]})
        with self.assertRaises(UserError):
            self.autre.write({"bf_is_leave": True})
        self.assertFalse(neuve.bf_is_leave)

    def test_supprimer_l_etiquette_eteint_les_conges(self):
        tag = self.env["calendar.event.type"].create({"name": "CG leave 2", "bf_is_leave": True})
        event = self.leave(categ_ids=[(6, 0, tag.ids)])
        absence = event.sudo().bf_leave_absence_id
        self.assertTrue(absence.active)
        tag.unlink()
        self.assertFalse(absence.active)
