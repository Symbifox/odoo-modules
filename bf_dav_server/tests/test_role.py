"""Le rôle d'un invité passe par le CalDAV.

Le champ `bf_role` vient de bf_meeting : sans lui, ces essais se taisent et
le serveur écrit REQ-PARTICIPANT pour tous, comme avant.
"""
import datetime
import uuid

from odoo.tests import tagged

from .test_dav_server import DavCase, vcal, vevent


@tagged("post_install", "-at_install")
class TestDavRole(DavCase):

    def setUp(self):
        super().setUp()
        if "bf_role" not in self.env["calendar.attendee"]._fields:
            self.skipTest("bf_meeting absent : pas de rôle à échanger")

    def _guests(self, role_guest="OPT-PARTICIPANT"):
        return ("ORGANIZER:mailto:dav.owner@example.com\r\nATTENDEE:mailto:dav.owner@example.com\r\n"
                "ATTENDEE;ROLE=%s;PARTSTAT=NEEDS-ACTION:mailto:dav.colleague@example.com\r\n" % role_guest)

    def test_le_role_ecrit_par_l_agenda_arrive_dans_odoo_et_en_ressort(self):
        uid = "role-%s" % uuid.uuid4()
        stop = self.start + datetime.timedelta(hours=1)
        self.assertEqual(self.put(uid, vcal(vevent(uid, self.start, stop, extra=self._guests())))[0], 201)
        att = self.event(uid).attendee_ids.filtered(lambda a: a.partner_id == self.other.partner_id)
        self.assertEqual(att.bf_role, "opt")
        att.bf_role = "info"
        data = self.get(uid)[2].decode()
        line = next(ln for ln in data.replace("\r\n ", "").splitlines() if "dav.colleague" in ln)
        self.assertIn("ROLE=NON-PARTICIPANT", line)
        self.assertNotIn("RSVP=TRUE", line, "pour information : aucune réponse attendue")

    def test_un_client_sans_role_ne_change_rien(self):
        uid = "role-%s" % uuid.uuid4()
        stop = self.start + datetime.timedelta(hours=1)
        self.put(uid, vcal(vevent(uid, self.start, stop, extra=self._guests())))
        sans = self._guests().replace("ROLE=OPT-PARTICIPANT;", "")
        self.put(uid, vcal(vevent(uid, self.start, stop, summary="Renommée", extra=sans)))
        att = self.event(uid).attendee_ids.filtered(lambda a: a.partner_id == self.other.partner_id)
        self.assertEqual(att.bf_role, "opt")

    def test_un_invite_ne_change_pas_les_roles(self):
        uid = "role-%s" % uuid.uuid4()
        stop = self.start + datetime.timedelta(hours=1)
        self.put(uid, vcal(vevent(uid, self.start, stop, extra=self._guests())))
        self.get(uid, user=self.other)
        reponse = self._guests("REQ-PARTICIPANT").replace("PARTSTAT=NEEDS-ACTION", "PARTSTAT=ACCEPTED")
        self.assertEqual(self.put(uid, vcal(vevent(uid, self.start, stop, extra=reponse)), user=self.other)[0], 204)
        att = self.event(uid).attendee_ids.filtered(lambda a: a.partner_id == self.other.partner_id)
        self.assertEqual(att.state, "accepted")
        self.assertEqual(att.bf_role, "opt", "seul l'organisateur fixe les rôles")

    def test_le_role_d_une_occurrence_survit_au_retour_de_la_serie(self):
        # Un rôle changé sur UNE occurrence était
        # servi avec le ROLE de l'occurrence modèle, et la PUT suivante de
        # l'organisatrice (une alarme acquittée suffit) l'écrasait.
        uid = "role-s-%s" % uuid.uuid4()
        master = ("BEGIN:VEVENT\r\nUID:%s\r\nSUMMARY:Hebdo\r\nDTSTART;TZID=America/Toronto:20270105T110000\r\n"
                  "DTEND;TZID=America/Toronto:20270105T120000\r\nRRULE:FREQ=WEEKLY;BYDAY=TU;COUNT=4\r\n"
                  "%sEND:VEVENT\r\n" % (uid, self._guests("REQ-PARTICIPANT")))
        self.assertEqual(self.put(uid, vcal(master, tz=True))[0], 201)
        _rec, events = self.series(uid)
        self.assertEqual(len(events), 4)
        cible = events.sorted("start")[1]
        att = cible.attendee_ids.filtered(lambda a: a.partner_id == self.other.partner_id)
        att.bf_role = "info"
        status, headers, data = self.get(uid)
        self.assertEqual(status, 200)
        self.assertIn(b"ROLE=NON-PARTICIPANT", data.replace(b"\r\n ", b""),
                      "l'occurrence doit sortir en exception, avec son rôle")
        self.assertEqual(self.put(uid, data, **{"If-Match": headers["ETag"]})[0], 204)
        _rec, events = self.series(uid)
        roles = {e.start.date(): e.attendee_ids.filtered(lambda a: a.partner_id == self.other.partner_id).bf_role
                 for e in events}
        self.assertEqual(roles[cible.start.date()], "info")
        self.assertEqual(sorted(roles.values()), ["info", "req", "req", "req"])
