# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
from datetime import datetime

from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_dav_server_meeting.hooks import post_init_hook
from odoo.addons.bf_dav_server_meeting.models.dav_calendar import no_followup_by_name


@tagged("post_install", "-at_install")
class TestSuivi(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, "ds_alice", groups="base.group_user")
        cls.Cal = cls.env["bf.dav.calendar"].with_user(cls.alice)
        cls.travail = cls.Cal.create({"name": "DS Travail"})
        cls.perso = cls.Cal.create({"name": "DS Agenda Personnel Alice"})

    def event(self, cal, **vals):
        vals.setdefault("name", "DS event")
        return self.env["calendar.event"].with_user(self.alice).create(dict(
            vals, start=datetime(2026, 12, 28, 15), stop=datetime(2026, 12, 28, 16),
            bf_dav_calendar_id=cal.id))

    def skips(self, event):
        event.invalidate_recordset()
        return (event.bf_skip_agenda, event.bf_skip_dashboard)

    def test_noms_reconnus(self):
        for name in ("Agenda Personnel Morgane", "Birthdays and Namedays", "Anniversaires",
                     "Personal", "Mon agenda perso"):
            self.assertTrue(no_followup_by_name(name), name)
        for name in ("Boréal", "Clinique Verval", "Vacances équipe", "Maintenance - serveur1"):
            self.assertFalse(no_followup_by_name(name), name)
        self.assertTrue(no_followup_by_name("Fêtes", "anniversaires"), "the address counts too")
        for name in ("Persona", "Personnalisé", "Superpersonal"):
            self.assertFalse(no_followup_by_name(name), "a part of a word is not the word: " + name)
        self.assertTrue(no_followup_by_name("x", "agenda-personnel-morgane"))

    def test_un_calendrier_perso_nait_eteint(self):
        self.assertFalse(self.perso.bf_meeting_followup)
        self.assertTrue(self.travail.bf_meeting_followup)
        explicite = self.Cal.create({"name": "DS Birthdays", "bf_meeting_followup": True})
        self.assertTrue(explicite.bf_meeting_followup, "a value given wins over the name")

    def test_un_evenement_cree_dans_un_calendrier_eteint_est_dispense(self):
        self.assertEqual(self.skips(self.event(self.perso)), (True, True))
        self.assertEqual(self.skips(self.event(self.travail)), (False, False))

    def test_deplacer_dispense_et_ne_rend_jamais(self):
        event = self.event(self.travail)
        event.with_user(self.alice).bf_dav_calendar_id = self.perso
        self.assertEqual(self.skips(event), (True, True))
        event.with_user(self.alice).bf_dav_calendar_id = self.travail
        self.assertEqual(self.skips(event), (True, True))

    def test_eteindre_dispense_les_evenements_deja_la(self):
        avant = self.event(self.travail)
        self.travail.bf_meeting_followup = False
        self.assertEqual(self.skips(avant), (True, True))
        self.travail.bf_meeting_followup = True
        self.assertEqual(self.skips(avant), (True, True), "switching on takes nothing back")
        self.assertEqual(self.skips(self.event(self.travail)), (False, False))

    def test_eteindre_ne_touche_pas_l_etag(self):
        """The two boxes never reach the iCalendar: the etag (write_date) must not move."""
        avant = self.event(self.travail)
        self.env.flush_all()
        self.env.cr.execute("UPDATE calendar_event SET write_date = '2020-01-01 00:00:00' WHERE id = %s",
                            [avant.id])
        avant.invalidate_recordset()
        self.travail.bf_meeting_followup = False
        self.env.flush_all()
        self.env.cr.execute("SELECT write_date, bf_skip_agenda, bf_skip_dashboard, bf_agenda_state "
                            "FROM calendar_event WHERE id = %s", [avant.id])
        write_date, agenda, dashboard, state = self.env.cr.fetchone()
        self.assertEqual(str(write_date), "2020-01-01 00:00:00")
        self.assertEqual((agenda, dashboard), (True, True))
        self.assertEqual(state, "skipped", "the stored state follows the exemption")
        # And it is what bf_meeting itself computes: recomputing changes nothing.
        avant.invalidate_recordset()
        self.env.add_to_compute(avant._fields["bf_agenda_state"], avant)
        avant._recompute_recordset(["bf_agenda_state", "bf_minutes_state"])
        self.env.flush_all()
        self.env.cr.execute("SELECT write_date, bf_agenda_state, bf_minutes_state FROM calendar_event "
                            "WHERE id = %s", [avant.id])
        self.assertEqual([str(v) for v in self.env.cr.fetchone()],
                         ["2020-01-01 00:00:00", "skipped", "skipped"])

    def test_l_installation_ne_touche_pas_l_etag(self):
        """The install hook, cold cache, many events: no write_date moves."""
        from odoo.addons.bf_dav_server_meeting.hooks import post_init_hook
        perso = self.env["bf.dav.calendar"].create({"name": "DS Sport", "owner_id": self.env.user.id})
        events = self.env["calendar.event"].create([{
            "name": f"DS {i}", "start": f"2027-03-0{1 + i % 9} 14:00:00",
            "stop": f"2027-03-0{1 + i % 9} 15:00:00", "bf_dav_calendar_id": perso.id,
        } for i in range(30)])
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE bf_dav_calendar SET name = 'DS Agenda perso', bf_meeting_followup = TRUE, is_default = FALSE "
            "WHERE id = %s",
            [perso.id])
        self.env.cr.execute(
            "UPDATE calendar_event SET write_date = '2020-01-01 00:00:00', bf_skip_agenda = FALSE, "
            "bf_skip_dashboard = FALSE, bf_agenda_state = 'none', bf_minutes_state = 'none' "
            "WHERE id = ANY(%s)", [events.ids])
        self.env.invalidate_all()
        post_init_hook(self.env)
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT count(*) FILTER (WHERE write_date <> '2020-01-01 00:00:00'), "
            "count(*) FILTER (WHERE bf_skip_agenda AND bf_skip_dashboard AND bf_agenda_state = 'skipped') "
            "FROM calendar_event WHERE id = ANY(%s)", [events.ids])
        self.assertEqual(self.env.cr.fetchone(), (0, 30))

    def test_un_agenda_par_defaut_n_est_jamais_eteint_par_son_nom(self):
        bob = new_test_user(self.env, "ds_bob", groups="base.group_user")
        Cal = self.env["bf.dav.calendar"].with_user(bob)
        Cal.sudo().search([("owner_id", "=", bob.id)]).write({"is_default": False})
        defaut = Cal.create({"name": "DS Agenda personnel par défaut", "is_default": True})
        self.assertTrue(defaut.bf_meeting_followup)
        defaut.bf_meeting_followup = True
        post_init_hook(self.env)
        self.assertTrue(defaut.bf_meeting_followup, "the hook spares a default calendar")

    def test_le_crochet_eteint_les_calendriers_perso(self):
        anniv = self.Cal.create({"name": "DS Fêtes", "slug": "anniversaires-ds", "bf_meeting_followup": True})
        event = self.event(anniv)
        self.assertEqual(self.skips(event), (False, False))
        post_init_hook(self.env)
        self.assertFalse(anniv.bf_meeting_followup)
        self.assertTrue(self.travail.bf_meeting_followup)
        self.assertEqual(self.skips(event), (True, True))
