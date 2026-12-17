"""Une rencontre annulée reste dans l'agenda du téléphone, et le
téléphone sait qu'elle l'est (le bureau la barre).

L'annulation passe par le vrai geste de `bf_calendar_invite` (`_bf_cancel`),
pas par une écriture du champ : c'est lui qui rend aussi le créneau
(`show_as = free`), et un essai qui écrirait le statut seul ne prouverait rien
de ce que le téléphone reçoit après une vraie annulation.
"""

from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "bf_calendar_mobile")
class TestStatutAnnule(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = cls.env["res.users"].create({
            "name": "Essai Annulation",
            "login": "essai.agenda.annulation",
            "email": "essai.agenda.annulation@example.org",
            "tz": "America/Toronto",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        debut = fields.Datetime.now().replace(microsecond=0) + timedelta(days=2)
        Event = cls.env["calendar.event"].with_context(
            mail_create_nosubscribe=True, no_mail_to_attendees=True)
        cls.annulee = Event.create({
            "name": "Statutaire annulée",
            "start": debut,
            "stop": debut + timedelta(hours=1),
            "user_id": cls.user.id,
            "partner_ids": [(6, 0, cls.user.partner_id.ids)],
        })
        cls.maintenue = Event.create({
            "name": "Statutaire maintenue",
            "start": debut + timedelta(hours=2),
            "stop": debut + timedelta(hours=3),
            "user_id": cls.user.id,
            "partner_ids": [(6, 0, cls.user.partner_id.ids)],
        })
        cls.fenetre = (
            fields.Datetime.to_string(debut - timedelta(days=1)),
            fields.Datetime.to_string(debut + timedelta(days=1)),
        )

    def _charges(self):
        Ev = self.env["calendar.event"].with_user(self.user)
        return {e["id"]: e for e in Ev.mobile_range(*self.fenetre)["events"]}

    def test_annulee_reste_dans_la_liste_avec_son_statut(self):
        if "bf_event_status" not in self.env["calendar.event"]._fields:
            self.skipTest("bf_calendar_invite absent")
        self.annulee._bf_cancel(reason="Report en janvier", notify=False)
        charges = self._charges()
        self.assertIn(self.annulee.id, charges, "une rencontre annulée reste dans l'agenda")
        self.assertEqual(charges[self.annulee.id]["status"], "cancelled")
        self.assertEqual(charges[self.annulee.id]["show_as"], "free")
        self.assertNotEqual(charges[self.maintenue.id]["status"], "cancelled")

    def test_fiche_porte_la_raison(self):
        if "bf_event_status" not in self.env["calendar.event"]._fields:
            self.skipTest("bf_calendar_invite absent")
        self.annulee._bf_cancel(reason="Report en janvier", notify=False)
        fiche = self.annulee.with_user(self.user).mobile_detail()
        self.assertEqual(fiche["status"], "cancelled")
        self.assertEqual(fiche["cancellation_reason"], "Report en janvier")
        fiche2 = self.maintenue.with_user(self.user).mobile_detail()
        self.assertEqual(fiche2["cancellation_reason"], "")

    def test_statut_toujours_une_chaine(self):
        # Le téléphone lit une chaîne : jamais `False`, qu'un champ vide rendrait.
        # Une rencontre peut n'avoir aucun statut (elle précède
        # `bf_calendar_invite` ou vient d'une synchro).
        if "bf_event_status" in self.env["calendar.event"]._fields:
            self.env.cr.execute(
                "UPDATE calendar_event SET bf_event_status = NULL WHERE id = %s",
                [self.maintenue.id])
            self.maintenue.invalidate_recordset(["bf_event_status"])
        charges = self._charges()
        self.assertEqual(charges[self.maintenue.id]["status"], "")
        for charge in charges.values():
            self.assertIsInstance(charge["status"], str)
