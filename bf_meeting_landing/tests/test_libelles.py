"""The email that leaves says « Page du rendez-vous ».

Once the room becomes the page, « Visio : https://…/rencontre/<43
chars> » was a long raw address under a label that no longer said what it
opens, and « Lieu : Nextcloud Talk — <salle> » repeated it. The templates stay
as they are; the email that leaves is relabelled. What Odoo keeps does not move.
"""

import re

from markupsafe import Markup

from odoo import Command
from odoo.tests import TransactionCase, tagged

from ..models.calendar_event import PARAM_ENABLED, ROUTE
from ..models.mail_mail import label_rooms, swap_rooms
from .test_landing import ROOM, _event
from .test_outgoing import _Outbox

PAGE = "https://odoo.example.com/rencontre/TOKEN"


def _depart(body):
    return swap_rooms(label_rooms(body, {ROOM}), {ROOM}, PAGE)


@tagged("post_install", "-at_install")
class TestLibellesSansBase(TransactionCase):
    """The rewrite itself, on the shapes the templates produce."""

    def test_puce_en_francais(self):
        out = _depart(
            f'<li><strong style="c">Visio :</strong> '
            f'<a href="{ROOM}" target="_blank">{ROOM}</a></li>')
        self.assertEqual(
            out, f'<li><strong style="c">Page du rendez-vous :</strong> '
            f'<a href="{PAGE}" target="_blank">visio et documents de la rencontre</a></li>')

    def test_puce_en_anglais(self):
        out = _depart(f'<li><strong>Video call:</strong> <a href="{ROOM}">{ROOM}</a></li>')
        self.assertIn("<strong>Meeting page:</strong>", out)
        self.assertIn(">video call and meeting documents</a>", out)

    def test_ligne_de_tableau_garde_son_texte_de_bouton(self):
        out = _depart(
            f'<tr><td style="a">Vidéoconférence</td><td style="b">'
            f'<a href="{ROOM}">Rejoindre la réunion</a></td></tr>')
        self.assertIn(">Page du rendez-vous</td>", out)
        self.assertIn(f'<a href="{PAGE}">Rejoindre la réunion</a>', out)

    def test_lieu_qui_repete_la_salle_disparait(self):
        for lieu in (ROOM, f"Nextcloud Talk — {ROOM}"):
            out = _depart(
                f'<li><strong>Lieu :</strong> {lieu}</li>'
                f'<li><strong>Visio :</strong> <a href="{ROOM}">{ROOM}</a></li>')
            self.assertNotIn("Lieu", out, lieu)
            self.assertNotIn("Nextcloud Talk", out, lieu)
            self.assertIn("Page du rendez-vous", out, lieu)

    def test_lieu_avec_lien_de_carte_disparait(self):
        """bf_calendar_invite: « Where: … View map » (the map link carries the room)."""
        out = _depart(
            f'<li>\n<strong>Where:</strong>\nNextcloud Talk — {ROOM}\n'
            f'<a href="https://maps.google.com/maps?oi=map&amp;q=Nextcloud Talk — {ROOM}">'
            f'View map</a>\n</li>\n<li>\n<strong>Video call:</strong>\n'
            f'<a href="{ROOM}">{ROOM}</a>\n</li>')
        self.assertNotIn("Where", out)
        self.assertNotIn("maps.google", out)
        self.assertIn("Meeting page:", out)

    def test_ligne_de_tableau_du_lieu_disparait(self):
        out = _depart(
            f'<tr>\n<td>Lieu</td>\n<td>Nextcloud Talk — {ROOM}</td>\n</tr>'
            f'<tr><td>Vidéoconférence</td><td><a href="{ROOM}">Rejoindre</a></td></tr>')
        self.assertNotIn("Lieu", out)

    def test_une_vraie_adresse_reste(self):
        for lieu in ("123, rue King Ouest, Sherbrooke",
                     '<tr><td>Lieu</td><td>Bureau</td></tr>'):
            body = (f'<li><strong>Lieu :</strong> {lieu}</li>'
                    f'<li><strong>Visio :</strong> <a href="{ROOM}">{ROOM}</a></li>')
            self.assertIn(lieu, _depart(body))

    def test_lieu_seul_n_est_jamais_retire(self):
        """Without a room link, the place line is the only way to the meeting."""
        out = _depart(f'<li><strong>Lieu :</strong> {ROOM}</li>')
        self.assertEqual(out, f'<li><strong>Lieu :</strong> {PAGE}</li>')

    def test_autres_liens_et_libelles_intacts(self):
        for body in (
            f'<li><strong>Visio :</strong> <a href="{ROOM}/autre">{ROOM}/autre</a></li>',
            '<li><strong>Note :</strong> <a href="https://ailleurs.example.com">ici</a></li>',
            '<p>Visio : demain</p>',
        ):
            self.assertEqual(label_rooms(body, {ROOM}), body)
        # An unknown label keeps its words; only the address becomes the page.
        out = _depart(f'<li><strong>Note :</strong> <a href="{ROOM}">ici</a></li>')
        self.assertEqual(out, f'<li><strong>Note :</strong> <a href="{PAGE}">ici</a></li>')

    def test_markup_et_adresse_echappee(self):
        room = ROOM + "?a=1&b=2"
        body = Markup(
            '<li><strong>Visio :</strong> <a href="%s">%s</a></li>') % (room, room)
        out = label_rooms(body, {room})
        self.assertIsInstance(out, Markup)
        self.assertIn("Page du rendez-vous :", out)
        self.assertNotIn(">%s<" % Markup.escape(room), out)

    def test_libelle_avec_espace_insecable(self):
        out = _depart(f'<li><strong>Visio&nbsp;:</strong> <a href="{ROOM}">x</a></li>')
        self.assertIn("Page du rendez-vous", out)
        self.assertIn(":</strong>", out)


@tagged("post_install", "-at_install")
class TestLibellesAuDepart(_Outbox, TransactionCase):
    """The real templates, through the real queue."""

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, "True")
        if not self.env["res.lang"]._lang_get("fr_CA"):
            self.env["res.lang"]._activate_lang("fr_CA")
        # A fresh database has the language without its words: the templates
        # would render in English for a French guest.
        modules = self.env["ir.module.module"].search([
            ("name", "in", ["calendar", "bf_calendar_invite", "bf_meeting_landing"]),
            ("state", "=", "installed")]).mapped("name")
        self.env["ir.module.module"]._load_module_terms(modules, ["fr_CA"])
        self.guest = self.env["res.partner"].create({
            "name": "Invitée libellés", "email": "invitee-libelles@essai.test",
            "lang": "fr_CA"})

    def _gabarit_a_libelles(self, xmlid):
        """The labels are read in the template's markup (README, known
        limits): Odoo's stock invitation writes « Lieu : » as plain text, so
        these checks hold on a restyled template only."""
        body = str(self.env.ref(xmlid).with_context(lang="fr_CA").body_html or "")
        if not re.search(r"<(?:strong|b)\b[^>]*>\s*(?:Visio|Vidéo|Video|Où|Where)",
                         body, re.I):
            self.skipTest(f"{xmlid}: stock template, no label in its markup")

    def _au_depart(self):
        sent = [s for s in self.sent if "invitee-libelles@essai.test" in s["to"]]
        self.assertTrue(sent, "nothing left for the guest")
        return sent

    def _verifier(self, email, landing):
        body = email["body"]
        self.assertIn(landing, body)
        self.assertIn("Page du rendez-vous", body)
        self.assertNotIn(ROOM, body)
        self.assertNotIn("Nextcloud Talk", body)
        self.assertNotIn(f">{landing}<", body, "the page's address shows as text")
        self.assertIn("Page du rendez-vous", email["plain"])
        # The inbox preview (hidden text at the top) is rebuilt too.
        preview = body.split('<div style="display: none;', 1)[1].split("</div>", 1)[0]
        self.assertNotIn("Lieu", preview)
        self.assertNotIn("Visio", preview)

    def test_invitation(self):
        self._gabarit_a_libelles("calendar.calendar_template_meeting_invitation")
        marks = self._marks()
        with self._spy():
            event = _event(self.env, location=f"Nextcloud Talk — {ROOM}").with_context(
                no_mail_to_attendees=False)
            event.partner_ids = [Command.link(self.guest.id)]
            event.attendee_ids._send_invitation_emails()
            self._flush(marks)
        for email in self._au_depart():
            self._verifier(email, event._bf_landing_url())
        body, _ics, _messages = self._kept(marks, "calendar.event", event.id)
        self.assertNotIn("Page du rendez-vous", body)
        self.assertNotIn(ROUTE, body)

    def test_mise_a_jour(self):
        event = _event(self.env, location=ROOM)
        template = self.env.ref("calendar.calendar_template_meeting_update")
        self._gabarit_a_libelles("calendar.calendar_template_meeting_update")
        marks = self._marks()
        with self._spy():
            composer = self.env["mail.compose.message"].with_context(
                default_model="calendar.event", default_res_ids=event.ids,
                default_template_id=template.id, default_composition_mode="comment",
                lang="fr_CA",
            ).create({"partner_ids": [Command.set([self.guest.id])]})
            composer._action_send_mail()
            self._flush(marks)
        for email in self._au_depart():
            self._verifier(email, event._bf_landing_url())
        body, _ics, _messages = self._kept(marks, "calendar.event", event.id)
        self.assertIn(ROOM, body)
        self.assertNotIn("Page du rendez-vous", body)

    def test_interrupteur_coupe(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ENABLED, False)
        marks = self._marks()
        with self._spy():
            event = _event(self.env).with_context(no_mail_to_attendees=False)
            event.partner_ids = [Command.link(self.guest.id)]
            event.attendee_ids._send_invitation_emails()
            self._flush(marks)
        for email in self._au_depart():
            self.assertIn(ROOM, email["body"])
            self.assertNotIn("Page du rendez-vous", email["body"])
