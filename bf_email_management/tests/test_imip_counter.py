"""La « nouvelle heure proposée » : COUNTER reçu, DECLINECOUNTER reçu, COUNTER envoyé.

Un invité propose dans Google une autre heure pour une rencontre. Google envoie
un vrai ``METHOD:COUNTER`` ; bf_email le jetait (``ACTIONABLE_METHODS``), et
l'organisateur glissait la rencontre à la main, en deux gestes, avant d'envoyer
l'avis.

Les fichiers de ces essais reprennent la forme exacte de celui de Google (UID de
série scindée, ``RECURRENCE-ID`` à fuseau, ``PARTSTAT`` de l'invité).
"""
import base64
import html
import email
import email.policy
import unittest
from datetime import datetime, timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

OWNER = "proprietaire.essai@example.com"
GUEST = "invite@ailleurs.test"
STRANGER = "inconnu.essai@ailleurs.test"
ORGANIZER = "organisatrice.essai@ailleurs.test"


@tagged("post_install", "-at_install")
class ImipCounterCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Event = cls.env["calendar.event"].sudo().with_context(
            no_mail_to_attendees=True, mail_create_nolog=True, skip_nc_sync=True,
            skip_google_sync=True)
        for name in ("x_nc_uid", "bf_ics_uid", "bf_hold_proposed_by_id"):
            if name not in cls.Event._fields:
                raise unittest.SkipTest("%s absent : bf_calendar_hold et ses "
                                        "dépendances sont requis" % name)
        ICP = cls.env["ir.config_parameter"].sudo()
        ICP.set_param("bf_email.auto_add_calendar_invites", "1")
        ICP.set_param("bf_email.apply_calendar_replies", "1")
        cls.owner = cls.env["res.users"].create({
            "name": "Propriétaire essai",
            "login": OWNER,
            "email": OWNER,
            "tz": "America/Toronto",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.account = cls.env["bf.email.account"].sudo().create({
            "name": "Épreuve essai",
            "user_id": cls.owner.id,
            "host": "imap.example.com",
            "port": 993,
            "login": OWNER,
            "password": "x",
        })
        cls.guest = cls.env["res.partner"].create({"name": "Personne Invitée", "email": GUEST})
        cls.BfEmail = cls.env["bf.email"]
        cls._n = 0
        # Une date à venir, à l'heure de Toronto, pour que la rencontre ne soit
        # jamais « passée » quel que soit le jour où l'essai tourne.
        jour = fields.Date.today() + timedelta(days=30)
        cls.debut = datetime.combine(jour, datetime.min.time()).replace(hour=21)

    # -- outillage -----------------------------------------------------
    @classmethod
    def _uid(cls):
        cls._n += 1
        return "contre-%s@odoo.example.test" % cls._n

    def _meeting(self, partners=None, **extra):
        uid = self._uid()
        partners = partners or [self.owner.partner_id, self.guest]
        vals = {
            "name": "Statutaire %s" % uid,
            "start": self.debut,
            "stop": self.debut + timedelta(hours=1),
            "user_id": self.owner.id,
            "partner_ids": [(6, 0, [p.id for p in partners])],
            "x_nc_uid": uid,
        }
        vals.update(extra)
        return self.Event.create(vals), uid

    @staticmethod
    def _z(dt):
        return dt.strftime("%Y%m%dT%H%M%SZ")

    def _counter(self, uid, start, stop, sender=GUEST, partstat="ACCEPTED",
                 organizer=OWNER, dtstamp=None, recurrence_id=None, comment=None,
                 method="COUNTER"):
        lines = [
            "BEGIN:VCALENDAR", "PRODID:-//Google Inc//Google Calendar 70.9054//EN",
            "VERSION:2.0", "METHOD:%s" % method,
            "BEGIN:VEVENT",
            "DTSTART:%s" % self._z(start), "DTEND:%s" % self._z(stop),
            "DTSTAMP:%s" % (dtstamp or self._z(datetime.utcnow())),
            "ORGANIZER;CN=Organisateur:mailto:%s" % organizer,
            "UID:%s" % uid,
            "ATTENDEE;CUTYPE=INDIVIDUAL;ROLE=REQ-PARTICIPANT;PARTSTAT=%s;"
            "X-NUM-GUESTS=0:mailto:%s" % (partstat, sender),
        ]
        if recurrence_id:
            lines.append("RECURRENCE-ID:%s" % recurrence_id)
        if comment:
            lines.append("COMMENT:%s" % comment)
        lines += ["SEQUENCE:5", "STATUS:CONFIRMED", "SUMMARY:Statutaire",
                  "END:VEVENT", "END:VCALENDAR"]
        return "\r\n".join(lines)

    def _deliver(self, sender, ics_body, headers=(), method="COUNTER"):
        self.__class__._n += 1
        raw = (
            "%sFrom: %s\r\nTo: %s\r\nSubject: Proposed new time: Statutaire\r\n"
            "Message-ID: <contre-%s@example.test>\r\nMIME-Version: 1.0\r\n"
            "Content-Type: text/calendar; charset=utf-8; method=%s\r\n"
            "Content-Transfer-Encoding: 8bit\r\n\r\n%s"
            % ("".join("%s\r\n" % h for h in headers), sender, OWNER, self._n,
               method, ics_body))
        msg = email.message_from_bytes(raw.encode("utf-8"), policy=email.policy.default)
        self.BfEmail._maybe_ingest_calendar_invite(msg, self.account, "INBOX")

    def _proposal(self, event):
        return event.bf_hold_ids.filtered("bf_hold_proposed_by_id")

    # -- le flux de Google ---------------------------------------------
    def test_la_proposition_devient_une_plage(self):
        event, uid = self._meeting()
        start = self.debut + timedelta(days=1, minutes=-30)
        stop = start + timedelta(hours=2)
        mails_avant = self.env["mail.mail"].sudo().search_count([])
        self._deliver(GUEST, self._counter(uid, start, stop, comment="Mardi plutôt"))
        plage = self._proposal(event)
        self.assertEqual(len(plage), 1)
        self.assertEqual(plage.bf_hold_proposed_by_id, self.guest)
        # L'heure ET la durée proposées (deux heures pour une rencontre d'une).
        self.assertEqual(plage.start, start)
        self.assertEqual(plage.stop, stop)
        self.assertEqual(plage.bf_hold_proposal_note, "Mardi plutôt")
        self.assertEqual(plage.with_context(active_test=False).partner_ids,
                         self.owner.partner_id, "une plage n'invite personne")
        # La rencontre n'a pas bougé : la décision est à l'organisateur.
        self.assertEqual(event.start, self.debut)
        # La réponse que porte la proposition s'applique, comme un REPLY.
        ligne = event.attendee_ids.filtered(lambda a: a.partner_id == self.guest)
        self.assertEqual(ligne.state, "accepted")
        # Une activité pour l'organisateur, et aucun courriel.
        acts = self.env["mail.activity"].sudo().search([
            ("res_model", "=", "calendar.event"), ("res_id", "=", event.id)])
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts.user_id, self.owner)
        self.assertEqual(self.env["mail.mail"].sudo().search_count([]), mails_avant,
                         "recevoir une proposition n'écrit à personne")

    def test_relire_le_meme_courriel_ne_repose_rien(self):
        event, uid = self._meeting()
        start = self.debut + timedelta(days=1)
        corps = self._counter(uid, start, start + timedelta(hours=1),
                              dtstamp=self._z(datetime.utcnow() - timedelta(minutes=5)))
        self._deliver(GUEST, corps)
        plage = self._proposal(event)
        plage._bf_proposal_decline("non")
        self.assertFalse(self._proposal(event))
        self._deliver(GUEST, corps)
        self.assertFalse(self._proposal(event),
                         "une proposition déjà tranchée ne revient pas à la relecture")

    def test_une_seconde_proposition_remplace_la_premiere(self):
        event, uid = self._meeting()
        a = self.debut + timedelta(days=1)
        b = self.debut + timedelta(days=2)
        self._deliver(GUEST, self._counter(uid, a, a + timedelta(hours=1),
                                           dtstamp=self._z(datetime.utcnow() - timedelta(minutes=10))))
        self._deliver(GUEST, self._counter(uid, b, b + timedelta(hours=1),
                                           dtstamp=self._z(datetime.utcnow() - timedelta(minutes=5))))
        plage = self._proposal(event)
        self.assertEqual(len(plage), 1)
        self.assertEqual(plage.start, b)

    def test_occurrence_d_une_serie_scindee_par_google(self):
        """La forme exacte du 2026-12-04 : UID ``_R`` et RECURRENCE-ID."""
        jour = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][self.debut.weekday()]
        event, uid = self._meeting(recurrency=True, rrule_type="weekly", interval=1,
                                   end_type="count", count=3, **{jour: True})
        occurrences = event.recurrence_id.calendar_event_ids.sorted("start")
        visee = occurrences[1]
        rid = self._z(visee.start)
        start = visee.start + timedelta(days=1)
        self._deliver(GUEST, self._counter(uid, start, start + timedelta(hours=2),
                                           recurrence_id=rid))
        self.assertTrue(self._proposal(visee))
        self.assertFalse(self._proposal(occurrences[0]))
        self.assertFalse(self._proposal(occurrences[2]))

    # -- les gardes ----------------------------------------------------
    def test_echec_dmarc_rien(self):
        event, uid = self._meeting()
        start = self.debut + timedelta(days=1)
        self._deliver(GUEST, self._counter(uid, start, start + timedelta(hours=1)),
                      headers=["Authentication-Results: mx.example; dmarc=fail"])
        self.assertFalse(self._proposal(event))

    def test_un_inconnu_ne_propose_rien(self):
        event, uid = self._meeting()
        start = self.debut + timedelta(days=1)
        self._deliver(STRANGER, self._counter(uid, start, start + timedelta(hours=1),
                                              sender=STRANGER))
        self.assertFalse(self._proposal(event))

    def test_expediteur_qui_parle_pour_un_autre(self):
        event, uid = self._meeting()
        start = self.debut + timedelta(days=1)
        self._deliver(STRANGER, self._counter(uid, start, start + timedelta(hours=1),
                                              sender=GUEST))
        self.assertFalse(self._proposal(event))

    def test_rencontre_que_la_boite_n_organise_pas(self):
        autre = self.env["res.users"].create({
            "name": "Autre essai", "login": "autre.essai@example.com",
            "email": "autre.essai@example.com"})
        event, uid = self._meeting(user_id=autre.id)
        start = self.debut + timedelta(days=1)
        self._deliver(GUEST, self._counter(uid, start, start + timedelta(hours=1)))
        self.assertFalse(self._proposal(event))

    def test_heure_proposee_passee(self):
        event, uid = self._meeting()
        start = datetime.utcnow() - timedelta(days=2)
        self._deliver(GUEST, self._counter(uid, start, start + timedelta(hours=1)))
        self.assertFalse(self._proposal(event))

    def test_interrupteur_coupe(self):
        self.env["ir.config_parameter"].sudo().set_param("bf_email.apply_calendar_replies", "0")
        self.env["ir.config_parameter"].sudo().set_param("bf_email.auto_add_calendar_invites", "1")
        event, uid = self._meeting()
        start = self.debut + timedelta(days=1)
        self._deliver(GUEST, self._counter(uid, start, start + timedelta(hours=1)))
        self.assertFalse(self._proposal(event))

    # -- côté invité : proposer, puis se faire refuser ------------------
    def _invitation_recue(self, recurrence_id=None, rrule=None, invitee=OWNER):
        """Une invitation reçue d'une organisatrice externe, avec son .ics gardé."""
        uid = "recue-%s@ailleurs.test" % self._uid()
        lignes = [
            "BEGIN:VCALENDAR", "PRODID:-//Ailleurs//FR", "VERSION:2.0", "METHOD:REQUEST",
            "BEGIN:VEVENT", "UID:%s" % uid,
            "DTSTART:%s" % self._z(self.debut), "DTEND:%s" % self._z(self.debut + timedelta(hours=1)),
            "DTSTAMP:20300101T000000Z", "SEQUENCE:3",
            "ORGANIZER;CN=Organisatrice:mailto:%s" % ORGANIZER,
            "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:%s" % invitee,
            "ATTENDEE;PARTSTAT=ACCEPTED:mailto:%s" % ORGANIZER,
            "SUMMARY:Rencontre reçue",
        ]
        if recurrence_id:
            lignes.append("RECURRENCE-ID:%s" % recurrence_id)
        if rrule:
            lignes.append("RRULE:%s" % rrule)
        lignes += ["BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-PT10M", "END:VALARM",
                   "END:VEVENT", "END:VCALENDAR"]
        ics = "\r\n".join(lignes)
        self._deliver(ORGANIZER, ics, method="REQUEST")
        event = self.Event.search([("x_imip_uid", "=", uid)], limit=1)
        self.assertTrue(event, "l'invitation reçue crée l'événement")
        return event, uid

    def _wizard(self, event, **vals):
        start = self.debut + timedelta(days=1)
        valeurs = {"event_id": event.id, "start": start,
                   "stop": start + timedelta(hours=1), "partstat": "TENTATIVE",
                   "note": "Mercredi m'irait mieux"}
        valeurs.update(vals)
        return self.env["bf.email.imip.counter"].with_user(self.owner).create(valeurs)

    def _ics_de(self, mail):
        piece = mail.attachment_ids.filtered(lambda a: a.mimetype == "text/calendar")
        self.assertEqual(len(piece), 1)
        return base64.b64decode(piece.datas).decode()

    def test_proposer_une_autre_heure_envoie_un_counter(self):
        event, uid = self._invitation_recue(recurrence_id="20300107T140000Z")
        avant = self.env["mail.mail"].sudo().search([]).ids
        wiz = self._wizard(event)
        wiz.action_send()
        mails = self.env["mail.mail"].sudo().search([("id", "not in", avant)])
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails.email_to, ORGANIZER)
        self.assertIn(OWNER, mails.email_from)
        self.assertIn(OWNER, mails.reply_to or "", "la réponse écrite revient à l'invitée")
        ics = self._ics_de(mails).replace("\r\n ", "")
        self.assertIn("METHOD:COUNTER", ics)
        self.assertIn("UID:%s" % uid, ics)
        self.assertIn("RECURRENCE-ID", ics, "l'occurrence visée reste nommée")
        self.assertIn("SEQUENCE:3", ics, "la révision de l'organisatrice est gardée")
        self.assertIn("DTSTART:%s" % self._z(wiz.start), ics)
        self.assertIn("PARTSTAT=TENTATIVE", ics)
        self.assertIn("mailto:%s" % OWNER, ics)
        self.assertNotIn("mailto:%s\r\n" % ORGANIZER.upper(), ics)
        self.assertNotIn("VALARM", ics)
        self.assertIn("COMMENT:Mercredi m'irait mieux", ics)
        # Le courriel brandé de bf_calendar_hold (1.1.3), rattaché à la rencontre.
        self.assertEqual((mails.model, mails.res_id), ("calendar.event", event.id))
        corps = html.unescape(mails.body_html)
        self.assertIn("Organisatrice", corps, "le nom lu dans l'invitation reçue")
        self.assertIn("Mercredi m'irait mieux", corps)
        self.assertIn("(America/Toronto)", corps, "le fuseau est nommé")
        self.assertIn("border-left-color:#", corps, "au gabarit de la marque")
        # La plage de l'heure proposée, chez moi.
        plage = event.bf_hold_ids.filtered("bf_hold_proposal_out")
        self.assertEqual(len(plage), 1)
        self.assertEqual(plage.start, wiz.start)
        mien = event.attendee_ids.filtered(lambda a: a.partner_id == self.owner.partner_id)
        self.assertEqual(mien.state, "tentative")

    def test_une_serie_recue_ne_propose_qu_une_occurrence(self):
        event, uid = self._invitation_recue(rrule="FREQ=WEEKLY;COUNT=5")
        avant = self.env["mail.mail"].sudo().search([]).ids
        self._wizard(event).action_send()
        mail = self.env["mail.mail"].sudo().search([("id", "not in", avant)])
        ics = self._ics_de(mail).replace("\r\n ", "")
        self.assertNotIn("RRULE", ics)
        self.assertIn("RECURRENCE-ID:%s" % self._z(self.debut), ics)

    def test_repond_sous_l_adresse_invitee(self):
        alias = "alias.essai@example.com"
        self.env["bf.email.account"].sudo().create({
            "name": "Alias essai", "user_id": self.owner.id, "host": "imap.example.com",
            "port": 993, "login": alias, "password": "x"})
        event, uid = self._invitation_recue(invitee=alias)
        avant = self.env["mail.mail"].sudo().search([]).ids
        self._wizard(event).action_send()
        mail = self.env["mail.mail"].sudo().search([("id", "not in", avant)])
        ics = self._ics_de(mail).replace("\r\n ", "")
        self.assertIn("mailto:%s" % alias, ics)
        self.assertIn(alias, mail.email_from)

    def test_sans_gabarit_le_courriel_nu_part_quand_meme(self):
        event, uid = self._invitation_recue()
        self.env.ref("bf_calendar_hold.mail_template_counter_sent").unlink()
        avant = self.env["mail.mail"].sudo().search([]).ids
        self._wizard(event).action_send()
        mail = self.env["mail.mail"].sudo().search([("id", "not in", avant)])
        self.assertEqual(len(mail), 1)
        self.assertEqual(mail.email_to, ORGANIZER)
        self.assertIn(OWNER, mail.reply_to or "")
        self.assertIn("METHOD:COUNTER", self._ics_de(mail))
        self.assertIn("(America/Toronto)", mail.body_html)
        self.assertTrue(event.bf_hold_ids.filtered("bf_hold_proposal_out"))

    def test_sans_fichier_recu_rien_ne_part(self):
        event, _uid = self._invitation_recue()
        self.env["ir.attachment"].sudo().search([
            ("res_model", "=", "calendar.event"), ("res_id", "=", event.id),
            ("mimetype", "=", "text/calendar")]).unlink()
        avant = self.env["mail.mail"].sudo().search_count([])
        with self.assertRaises(UserError):
            self._wizard(event).action_send()
        self.assertEqual(self.env["mail.mail"].sudo().search_count([]), avant)

    def test_seule_la_personne_invitee_propose(self):
        event, _uid = self._invitation_recue()
        intrus = self.env["res.users"].create({
            "name": "Intrus essai", "login": "intrus.essai@example.com",
            "email": "intrus.essai@example.com",
            "groups_id": [(6, 0, [self.env.ref("base.group_system").id])]})
        wiz = self.env["bf.email.imip.counter"].with_user(intrus).create({
            "event_id": event.id, "start": self.debut + timedelta(days=1),
            "stop": self.debut + timedelta(days=1, hours=1)})
        with self.assertRaises(UserError):
            wiz.action_send()

    def test_le_refus_de_l_organisatrice_libere_la_plage(self):
        event, uid = self._invitation_recue()
        self._wizard(event).action_send()
        self.assertTrue(event.bf_hold_ids.filtered("bf_hold_proposal_out"))
        refus = self._counter(uid, self.debut, self.debut + timedelta(hours=1),
                              sender=OWNER, organizer=ORGANIZER, method="DECLINECOUNTER",
                              comment="Pas possible")
        # Un tiers qui se dit organisatrice ne libère rien.
        self._deliver(STRANGER, refus.replace("mailto:%s" % ORGANIZER, "mailto:%s" % STRANGER),
                      method="DECLINECOUNTER")
        self.assertTrue(event.bf_hold_ids.filtered("bf_hold_proposal_out"))
        self._deliver(ORGANIZER, refus, method="DECLINECOUNTER")
        self.assertFalse(event.bf_hold_ids.filtered("bf_hold_proposal_out"))

    def test_l_organisatrice_accepte_en_deplacant(self):
        """Elle accepte en renvoyant l'invitation à la nouvelle heure : la plage tombe."""
        event, uid = self._invitation_recue()
        wiz = self._wizard(event)
        wiz.action_send()
        nouvelle = (
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\n"
            "UID:%s\r\nDTSTART:%s\r\nDTEND:%s\r\nDTSTAMP:20300102T000000Z\r\n"
            "SEQUENCE:4\r\nORGANIZER:mailto:%s\r\nATTENDEE:mailto:%s\r\n"
            "SUMMARY:Rencontre reçue\r\nEND:VEVENT\r\nEND:VCALENDAR"
            % (uid, self._z(wiz.start), self._z(wiz.stop), ORGANIZER, OWNER))
        self._deliver(ORGANIZER, nouvelle, method="REQUEST")
        self.assertEqual(event.start, wiz.start)
        self.assertFalse(event.bf_hold_ids.filtered("bf_hold_proposal_out"))


@tagged("post_install", "-at_install")
class ConstruireCounterCase(TransactionCase):
    """Le texte du COUNTER, sans base."""

    def _source(self, *vevents):
        return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Essai//FR",
                              "METHOD:REQUEST", *[l for v in vevents for l in v],
                              "END:VCALENDAR"])

    def _vevent(self, *lignes):
        return ["BEGIN:VEVENT", "UID:serie.essai@ailleurs.test", "DTSTAMP:20300101T000000Z",
                "SEQUENCE:2", "ORGANIZER:mailto:%s" % ORGANIZER, *lignes, "END:VEVENT"]

    def test_l_exception_listee_d_abord_ne_detourne_pas_le_counter(self):
        from odoo.addons.bf_email_management.wizard.bf_email_imip_counter import construire_counter
        source = self._source(
            self._vevent("RECURRENCE-ID;VALUE=DATE:20301216", "DTSTART;VALUE=DATE:20301217",
                         "DTEND;VALUE=DATE:20301218"),
            self._vevent("DTSTART;VALUE=DATE:20301209", "DTEND;VALUE=DATE:20301210",
                         "RRULE:FREQ=WEEKLY;COUNT=4"))
        ics = construire_counter(
            source, "serie.essai@ailleurs.test", OWNER, "Moi", "TENTATIVE",
            datetime(2030, 12, 10), datetime(2030, 12, 11), "", affiche=datetime(2030, 12, 9, 8))
        ics = ics.replace("\r\n ", "")
        self.assertIn("RECURRENCE-ID;VALUE=DATE:20301209", ics)
        self.assertNotIn("20301216", ics)
        self.assertIn("DTSTART;VALUE=DATE:20301210", ics, "une date, comme le RECURRENCE-ID")
        self.assertIn("DTEND;VALUE=DATE:20301211", ics)
        self.assertNotIn("RRULE", ics)

    def test_un_evenement_deplace_depuis_la_reception_vise_le_maitre(self):
        from odoo.addons.bf_email_management.wizard.bf_email_imip_counter import construire_counter
        source = self._source(
            self._vevent("RECURRENCE-ID:20301216T150000Z", "DTSTART:20301217T150000Z",
                         "DTEND:20301217T160000Z"),
            self._vevent("DTSTART:20301209T150000Z", "DTEND:20301209T160000Z",
                         "RRULE:FREQ=WEEKLY;COUNT=4"))
        ics = construire_counter(
            source, "serie.essai@ailleurs.test", OWNER, "Moi", "TENTATIVE",
            datetime(2030, 12, 10, 15), datetime(2030, 12, 10, 16), "",
            affiche=datetime(2030, 12, 9, 18))
        ics = ics.replace("\r\n ", "")
        self.assertIn("RECURRENCE-ID:20301209T150000Z", ics)
        self.assertNotIn("20301216", ics)
        self.assertIn("DTSTART:20301210T150000Z", ics)
