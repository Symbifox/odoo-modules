from datetime import date, timedelta

from odoo import fields
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestActivityDeadlineTz(TransactionCase):
    """L'échéance d'une activité liée à un événement suit le fuseau de son
    assigné, pas celui de la personne qui écrit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, no_mail_to_attendees=True,
                                       tracking_disable=True))
        users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.user_nz = users.create({"name": "Fuseau Auckland", "login": "essai_tz_nz",
                                    "tz": "Pacific/Auckland"})
        cls.user_mtl = users.create({"name": "Fuseau Montréal", "login": "essai_tz_mtl",
                                     "tz": "America/Toronto"})
        cls.user_sans = users.create({"name": "Sans fuseau", "login": "essai_tz_sans",
                                      "tz": False})
        cls.user_mtl2 = users.create({"name": "Fuseau Montréal 2",
                                      "login": "essai_tz_mtl2",
                                      "tz": "America/Toronto"})
        cls.user_hnl = users.create({"name": "Fuseau Honolulu", "login": "essai_tz_hnl",
                                     "tz": "Pacific/Honolulu"})
        cls.partner = cls.env["res.partner"].create({"name": "Fiche liée essai fuseau"})
        cls.model_partner = cls.env["ir.model"]._get_id("res.partner")
        # Écrivain à Montréal, comme un appel par l'API (context tz America/Toronto).
        cls.Event = cls.env["calendar.event"].with_context(tz="America/Toronto")

    def _event(self, user, start="2026-12-08 19:00:00", stop="2026-12-08 19:30:00",
               **extra):
        vals = {
            "name": "Séance essai fuseau",
            "start": start,
            "stop": stop,
            "user_id": user.id,
            "res_model_id": self.model_partner,
            "res_id": self.partner.id,
            "partner_ids": [(6, 0, [])],
        }
        vals.update(extra)
        return self.Event.create(vals)

    def test_creation_jour_de_l_assignee_nz(self):
        # 8 déc. 19:00 UTC = 8 déc. 14 h à Montréal = 9 déc. 8 h à Auckland.
        event = self._event(self.user_nz)
        self.assertEqual(len(event.activity_ids), 1)
        self.assertEqual(event.activity_ids.date_deadline, date(2026, 12, 9))

    def test_creation_jour_de_l_assignee_mtl(self):
        event = self._event(self.user_mtl)
        self.assertEqual(event.activity_ids.date_deadline, date(2026, 12, 8))

    def test_assignee_sans_fuseau_garde_la_regle_d_odoo(self):
        # 03:00 UTC le 9 = le 8 à 22 h chez l'écrivain (Toronto) : la règle
        # d'Odoo (fuseau du contexte) donne le 8, UTC donnerait le 9.
        event = self._event(self.user_sans, start="2026-12-09 03:00:00",
                            stop="2026-12-09 03:30:00")
        self.assertEqual(event.activity_ids.date_deadline, date(2026, 12, 8))

    def test_deplacement_suit_l_assignee(self):
        event = self._event(self.user_nz)
        event.write({"start": "2026-12-10 19:00:00", "stop": "2026-12-10 19:30:00"})
        self.assertEqual(event.activity_ids.date_deadline, date(2026, 12, 11))

    def test_reassignation_suit_la_nouvelle_assignee(self):
        event = self._event(self.user_nz)
        event.write({"user_id": self.user_mtl.id})
        self.assertEqual(event.activity_ids.user_id, self.user_mtl)
        self.assertEqual(event.activity_ids.date_deadline, date(2026, 12, 8))

    def test_reassignation_vers_auckland(self):
        event = self._event(self.user_mtl)
        self.assertEqual(event.activity_ids.date_deadline, date(2026, 12, 8))
        event.write({"user_id": self.user_nz.id})
        self.assertEqual(event.activity_ids.date_deadline, date(2026, 12, 9))

    def test_journee_entiere_inchangee(self):
        # Odoo pose 08:00 UTC sur une journée entière : à Honolulu, la veille.
        # Sans l'exclusion des journées entières, l'échéance tomberait le 7.
        event = self._event(self.user_hnl, allday=True,
                            start_date=date(2026, 12, 8), stop_date=date(2026, 12, 8))
        self.assertEqual(event.activity_ids.date_deadline, date(2026, 12, 8))

    def test_echeance_a_la_main_reste_au_changement_d_organisateur(self):
        event = self._event(self.user_mtl)
        prep = self.env["mail.activity"].create({
            "res_model_id": self.model_partner,
            "res_id": self.partner.id,
            "user_id": self.user_mtl.id,
            "summary": "Préparer l'OdJ",
            "date_deadline": date(2026, 12, 5),
            "calendar_event_id": event.id,
        })
        suit = event.activity_ids - prep
        event.write({"user_id": self.user_nz.id})
        self.assertEqual(prep.date_deadline, date(2026, 12, 5))
        self.assertEqual(suit.date_deadline, date(2026, 12, 9))

    def test_echeance_posee_expres_a_la_creation_reste(self):
        meeting = self.env["mail.activity.type"].search(
            [("category", "=", "meeting")], limit=1
        )
        event = self._event(self.user_nz, activity_ids=[(0, 0, {
            "res_model_id": self.model_partner,
            "res_id": self.partner.id,
            "activity_type_id": meeting.id,
            "user_id": self.user_nz.id,
            "date_deadline": date(2026, 12, 20),
        })])
        self.assertEqual(event.activity_ids.date_deadline, date(2026, 12, 20))

    def test_assistant_prend_le_jour_de_l_assignee(self):
        # Par le formulaire, comme à l'écran : la vue doit porter le champ
        # technique et l'onchange doit se déclencher sur l'assignée. Dates
        # relatives à aujourd'hui pour ne jamais tomber sur « aujourd'hui ».
        start = fields.Datetime.now().replace(hour=19, minute=0, second=0,
                                              microsecond=0) + timedelta(days=10)
        jour_mtl = start.date()
        jour_nz = jour_mtl + timedelta(days=1)
        stop = start + timedelta(minutes=30)
        event = self._event(self.user_mtl, start=fields.Datetime.to_string(start),
                            stop=fields.Datetime.to_string(stop))
        form = Form(self.env["mail.activity.schedule"].with_context(
            active_model="res.partner", active_ids=self.partner.ids,
        ))
        form.activity_user_id = self.user_nz
        form.calendar_event_id = event
        self.assertEqual(form.date_deadline, jour_nz)
        # Changer d'assignée recalcule le jour rempli depuis l'événement...
        form.activity_user_id = self.user_mtl
        self.assertEqual(form.date_deadline, jour_mtl)
        # ... mais jamais une date choisie à la main.
        form.date_deadline = jour_mtl - timedelta(days=3)
        form.activity_user_id = self.user_nz
        self.assertEqual(form.date_deadline, jour_mtl - timedelta(days=3))

    def test_ecrivain_a_auckland_garde_la_date_a_la_main(self):
        # 8 déc. 21:00 UTC = 8 déc. 16 h à Montréal = 9 déc. 10 h à Auckland.
        event = self._event(self.user_mtl, start="2026-12-08 21:00:00",
                            stop="2026-12-08 21:30:00")
        suit = event.activity_ids
        compte_rendu = self.env["mail.activity"].create({
            "res_model_id": self.model_partner,
            "res_id": self.partner.id,
            "user_id": self.user_mtl.id,
            "summary": "Envoyer le compte rendu",
            "date_deadline": date(2026, 12, 9),
            "calendar_event_id": event.id,
        })
        ecrivain_nz = event.with_context(tz="Pacific/Auckland")
        ecrivain_nz.write({"user_id": self.user_mtl2.id})
        self.assertEqual(compte_rendu.date_deadline, date(2026, 12, 9))
        self.assertEqual(suit.date_deadline, date(2026, 12, 8))

    def test_bouton_prend_le_jour_de_l_usager(self):
        event = self._event(self.user_mtl)
        action = event.with_user(self.user_nz).action_create_linked_activity()
        self.assertEqual(action["context"]["default_date_deadline"], "2026-12-09")
        action = event.with_user(self.user_mtl).action_create_linked_activity()
        self.assertEqual(action["context"]["default_date_deadline"], "2026-12-08")
