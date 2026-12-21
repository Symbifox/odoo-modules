"""La page du rendez-vous dans l'OdJ et le compte rendu."""

from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged

from ..models.calendar_event import PARAM_ENABLED, ROUTE

ROOM = "https://nextcloud.example.com/call/pageessai"


@tagged("post_install", "-at_install")
class TestPageDansLOdj(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, "True")
        start = fields.Datetime.now() + timedelta(days=3)
        self.event = self.env["calendar.event"].with_context(
            no_mail_to_attendees=True, mail_notrack=True).create({
                "name": "Rencontre essai", "start": start,
                "stop": start + timedelta(hours=1), "videocall_location": ROOM,
            })
        self.project = self.env["project.project"].create({"name": "Projet essai"})
        self.odj = self.env["meeting.agenda"].with_context(skip_auto_refine=True).create({
            "name": "OdJ essai", "project_id": self.project.id, "date": start,
            "calendar_event_id": self.event.id,
            "location": f"Nextcloud Talk — {ROOM}",
        })

    def test_le_champ_porte_la_page_de_la_rencontre(self):
        url = self.odj.meeting_page_url
        self.assertTrue(url and url.endswith(ROUTE + self.event.bf_landing_token), url)
        self.assertEqual(self.odj.videocall_location, ROOM, "la salle reste au lien de visio")

    def test_le_compte_rendu_porte_la_meme_page(self):
        cr = self.env["meeting.record"].create({
            "name": "CR essai", "project_id": self.project.id,
            "date": fields.Datetime.now(), "calendar_event_id": self.event.id,
        })
        self.assertEqual(cr.meeting_page_url, self.odj.meeting_page_url)

    def test_sans_rencontre_ni_salle_ni_interrupteur(self):
        seul = self.env["meeting.agenda"].with_context(skip_auto_refine=True).create({
            "name": "OdJ sans rencontre", "project_id": self.project.id,
            "date": fields.Datetime.now()})
        self.assertFalse(seul.meeting_page_url)
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, False)
        self.odj.invalidate_recordset(["meeting_page_url"])
        self.assertFalse(self.odj.meeting_page_url)

    def test_courriel_d_odj_un_seul_lien_vers_la_page(self):
        template = self.env.ref("bf_meeting.meeting_agenda_mail_template")
        corps = str(template.with_context(lang="en_US")._render_field(
            "body_html", self.odj.ids)[self.odj.id])
        page = self.odj.meeting_page_url
        self.assertEqual(corps.count(page), 1)
        self.assertIn(">Meeting page</a>", corps)
        self.assertNotIn(ROOM, corps)
        self.assertNotIn("Video link", corps)

    def test_lu_par_un_membre_du_projet(self):
        """Qui lit l'OdJ lit la page, sans droit sur l'événement."""
        membre = self.env["res.users"].create({
            "name": "Membre essai", "login": "membre.essai@example.com",
            "groups_id": [fields.Command.set([
                self.env.ref("base.group_user").id,
                self.env.ref("bf_meeting.group_meeting_user").id])],
        })
        self.project.message_subscribe(partner_ids=membre.partner_id.ids)
        lu = self.odj.with_user(membre).read(["meeting_page_url"])[0]
        self.assertEqual(lu["meeting_page_url"], self.odj.meeting_page_url)
