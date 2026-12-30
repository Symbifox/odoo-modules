"""L'étoile du serveur (\\Flagged), dans les deux sens, et ce qui l'accompagne.

Ce qui est éprouvé ici :

* les outils IMAP lisent et écrivent ``\\Flagged`` sans changer ce que
  ``fetch_headers_bulk`` rendait ;
* un clic pose l'étoile tout de suite et la recopie au serveur par le cron,
  sur l'UID vérifié ou retrouvé par Message-ID ;
* le serveur recopie l'étoile sur les lignes (miroir de l'INBOX, passe par
  dossier de la réconciliation), sans jamais défaire un clic en attente ;
* le navigateur IMAP montre « Suivi » et « Répondu » lus au serveur ;
* « Non lus » du téléphone = celui du web, l'avis de l'extension garde sa
  clause large ;
* la carte d'invitation oublie une fin qui n'est pas après le début ;
* l'« Accepté » d'un rendez-vous pris en ligne se range seul.
"""
import email
import email.message
import imaplib
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from ..models import bf_email_imap
from .common import MobileApiCase
from .test_imap_folders_and_uid_guard import FakeImap

IMAP = "odoo.addons.bf_email_management.models.bf_email_imap"


class FakeImapEtoiles(FakeImap):
    """Le faux serveur du module, avec des drapeaux par message.

    ``flagged`` : ``{(dossier, uid)}`` des messages étoilés. ``FETCH`` rend
    leurs drapeaux, ``SEARCH FLAGGED`` les trouve, ``STORE ±FLAGS
    (\\Flagged)`` les change. ``broken_search`` fait répondre NO au
    ``SEARCH FLAGGED`` ; ``answered`` porte ``\\Answered``. ``meurt`` coupe la
    connexion comme un BYE du serveur : ``"select"`` dès la sélection,
    ``"uid"`` à la première commande UID ; tout ce qui suit lève ``abort``,
    ``NOOP`` compris.
    """

    def __init__(self, *args, flagged=(), answered=(), broken_search=False,
                 meurt=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.flagged = set(flagged)
        self.answered = set(answered)
        self.broken_search = broken_search
        self.stored = []
        self.meurt = meurt
        self.morte = False

    def _mourir(self, etape):
        if self.meurt == etape:
            self.morte = True
        if self.morte:
            raise imaplib.IMAP4.abort("socket error: EOF")

    def select(self, mailbox, readonly=True):
        self._mourir("select")
        return super().select(mailbox, readonly)

    def noop(self):
        self._mourir("noop")
        return ("OK", [b""])

    def _flags(self, uid):
        out = []
        if (self.selected, uid) in self.flagged:
            out.append("\\Flagged")
        if (self.selected, uid) in self.answered:
            out.append("\\Answered")
        return " ".join(out)

    def uid(self, command, *args):
        self._mourir("uid")
        if command == "SEARCH" and "FLAGGED" in args:
            self.calls.append((command,) + args)
            if self.broken_search:
                return ("NO", [b"search refused"])
            hits = sorted(u for (box, u) in self.flagged if box == self.selected)
            return ("OK", [" ".join(hits).encode()])
        if command == "STORE" and "(\\Flagged)" in args:
            self.calls.append((command,) + args)
            uid, op = str(args[0]), args[1]
            if uid not in self._current():
                return ("OK", [b""])
            self.stored.append((self.selected, uid, op))
            if op == "+FLAGS":
                self.flagged.add((self.selected, uid))
            else:
                self.flagged.discard((self.selected, uid))
            return ("OK", [b""])
        if command == "FETCH":
            self.calls.append((command,) + args)
            box = self._current()
            out = []
            for uid in str(args[0]).split(","):
                mid = box.get(uid)
                if mid is None:
                    continue
                body = ("Message-ID: %s\r\nSubject: Objet %s\r\n"
                        "From: Expediteur <exp@test.invalid>\r\n\r\n" % (mid, uid)).encode()
                prefix = b"1 (UID %s FLAGS (%s) BODY[HEADER] {%d}" % (
                    uid.encode(), self._flags(uid).encode(), len(body))
                out.append((prefix, body))
            if not out:
                return ("OK", [b")"])
            out.append(b")")
            return ("OK", out)
        return super().uid(command, *args)


@tagged("post_install", "-at_install")
class TestOutilsImap(MobileApiCase):

    def test_parse_flags_lowercases_and_splits(self):
        self.assertEqual(
            bf_email_imap.parse_flags(b"1 (UID 7 FLAGS (\\Seen \\FLAGGED $Label1) BODY"),
            frozenset({"\\seen", "\\flagged", "$label1"}))
        self.assertEqual(bf_email_imap.parse_flags("1 (UID 7 BODY"), frozenset())

    def test_fetch_headers_bulk_still_returns_seen(self):
        fake = FakeImapEtoiles(inbox={"5": "<a@x>", "6": "<b@x>"},
                               flagged={("INBOX", "5")})
        out = bf_email_imap.fetch_headers_bulk(fake, [5, 6])
        self.assertEqual(set(out), {5, 6})
        self.assertIs(out[5][1], False, "\\Flagged n'est pas \\Seen")
        flags = bf_email_imap.fetch_headers_bulk_flags(fake, [5, 6])
        self.assertIn("\\flagged", flags[5][1])
        self.assertNotIn("\\flagged", flags[6][1])

    def test_search_flagged_refused_is_none_not_empty(self):
        # Un ensemble vide retirerait toutes les étoiles : un refus doit se
        # distinguer d'un dossier sans étoile.
        self.assertIsNone(bf_email_imap.search_flagged_uids(
            FakeImapEtoiles(broken_search=True)))
        self.assertEqual(bf_email_imap.search_flagged_uids(FakeImapEtoiles()), set())

    def test_store_flagged_sends_plus_and_minus(self):
        fake = FakeImapEtoiles(inbox={"5": "<a@x>"})
        self.assertTrue(bf_email_imap.store_flagged(fake, "5", True))
        self.assertTrue(bf_email_imap.store_flagged(fake, "5", False))
        self.assertEqual(fake.stored, [("INBOX", "5", "+FLAGS"), ("INBOX", "5", "-FLAGS")])


@tagged("post_install", "-at_install")
class TestGesteEtRecopie(MobileApiCase):

    def _cron(self, fake):
        with patch(f"{IMAP}.open_connection", return_value=fake):
            self.env["bf.email"]._cron_imap_flag_writeback()
        self.inbound.invalidate_recordset()

    def test_click_sets_the_star_now_and_queues_the_server(self):
        self.as_owner().browse(self.inbound.id).action_flag()
        self.assertTrue(self.inbound.is_flagged)
        self.assertTrue(self.inbound.imap_flag_pending)

    def test_a_row_without_a_server_message_keeps_its_star_locally(self):
        self.inbound.account_id = False
        self.as_owner().browse(self.inbound.id).action_flag()
        self.assertTrue(self.inbound.is_flagged)
        self.assertFalse(self.inbound.imap_flag_pending)

    def test_same_value_is_a_no_op(self):
        self.as_owner().browse(self.inbound.id).action_unflag()
        self.assertFalse(self.inbound.imap_flag_pending)

    def test_cron_stores_on_the_verified_uid(self):
        self.as_owner().browse(self.inbound.id).action_flag()
        fake = FakeImapEtoiles(inbox={"101": self.inbound.message_id_header})
        self._cron(fake)
        self.assertEqual(fake.stored, [("INBOX", "101", "+FLAGS")])
        self.assertFalse(self.inbound.imap_flag_pending)
        self.assertFalse(fake.commands("COPY"), "rien n'est déplacé")
        self.assertFalse(fake.commands("EXPUNGE"))

    def test_cron_writes_the_value_of_the_row_not_of_the_click(self):
        self.as_owner().browse(self.inbound.id).action_flag()
        self.as_owner().browse(self.inbound.id).action_unflag()
        fake = FakeImapEtoiles(inbox={"101": self.inbound.message_id_header},
                               flagged={("INBOX", "101")})
        self._cron(fake)
        self.assertEqual(fake.stored, [("INBOX", "101", "-FLAGS")])

    def test_a_filed_row_is_found_by_message_id(self):
        # Après un rangement, la ligne garde l'UID d'INBOX avec le dossier
        # de destination : cet UID ne désigne rien là-bas.
        self.inbound.write({"imap_folder": "Archives/2026", "imap_in_inbox": False})
        self.as_owner().browse(self.inbound.id).action_flag()
        fake = FakeImapEtoiles(mailboxes={
            "Archives/2026": {"101": "<autre@x>", "907": self.inbound.message_id_header}})
        self._cron(fake)
        self.assertEqual(fake.stored, [("Archives/2026", "907", "+FLAGS")])

    def _vieillir(self, rec, minutes=30):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE bf_email SET write_date = now() at time zone 'UTC' - "
            "interval '%s minutes' WHERE id = %s", (minutes, rec.id))
        rec.invalidate_recordset()

    def test_a_message_nowhere_drops_the_pending_flag(self):
        self.as_owner().browse(self.inbound.id).action_flag()
        self._vieillir(self.inbound)
        fake = FakeImapEtoiles(inbox={})
        self._cron(fake)
        self.assertFalse(fake.stored)
        self.assertFalse(self.inbound.imap_flag_pending)
        self.assertTrue(self.inbound.is_flagged, "l'étoile de la ligne reste")

    def test_a_fresh_click_not_found_waits_for_the_next_pass(self):
        # « Traité » dans la même seconde : le message est en route vers son
        # dossier, la ligne ne le sait pas encore.
        self.as_owner().browse(self.inbound.id).action_flag()
        fake = FakeImapEtoiles(inbox={})
        self._cron(fake)
        self.assertTrue(self.inbound.imap_flag_pending)

    def test_a_connection_lost_at_select_keeps_it_pending(self):
        self.as_owner().browse(self.inbound.id).action_flag()
        self._vieillir(self.inbound)
        self._cron(FakeImapEtoiles(inbox={"101": self.inbound.message_id_header},
                                   meurt="select"))
        self.assertTrue(self.inbound.imap_flag_pending,
                        "une connexion morte n'est pas un dossier absent")

    def test_a_connection_lost_mid_pass_keeps_it_pending(self):
        self.as_owner().browse(self.inbound.id).action_flag()
        self._vieillir(self.inbound)
        self._cron(FakeImapEtoiles(inbox={"101": self.inbound.message_id_header},
                                   meurt="uid"))
        self.assertTrue(self.inbound.imap_flag_pending,
                        "une connexion morte n'est pas un message absent")

    def test_a_row_moved_out_elsewhere_keeps_its_star_locally(self):
        # Sortie de l'INBOX par le téléphone : le dossier dit encore INBOX,
        # le message est ailleurs, on ne sait pas où.
        self.inbound.write({"imap_folder": "INBOX", "imap_in_inbox": False})
        self.as_owner().browse(self.inbound.id).action_flag()
        self.assertTrue(self.inbound.is_flagged)
        self.assertFalse(self.inbound.imap_flag_pending)

    def test_a_reclick_during_the_pass_stays_pending(self):
        self.as_owner().browse(self.inbound.id).action_flag()
        # Le passage a écrit « sans étoile » ; la ligne dit « étoile ».
        self.env["bf.email"]._bf_suivi_lacher(self.inbound, False)
        self.assertTrue(self.inbound.imap_flag_pending)
        self.env["bf.email"]._bf_suivi_lacher(self.inbound, True)
        self.assertFalse(self.inbound.imap_flag_pending)

    def test_an_inactive_account_drops_the_pending_flag(self):
        # La base peut porter d'autres attentes (autres comptes) : seule la
        # nôtre doit être en jeu pour lire « aucune connexion ouverte ».
        self.env["bf.email"].search([("imap_flag_pending", "=", True)]).write(
            {"imap_flag_pending": False})
        self.as_owner().browse(self.inbound.id).action_flag()
        self.account.active = False
        with patch(f"{IMAP}.open_connection") as ouvrir:
            self.env["bf.email"]._cron_imap_flag_writeback()
        self.inbound.invalidate_recordset()
        self.assertFalse(ouvrir.called)
        self.assertFalse(self.inbound.imap_flag_pending)

    def test_an_unreachable_server_keeps_it_pending(self):
        self.as_owner().browse(self.inbound.id).action_flag()
        with patch(f"{IMAP}.open_connection",
                   side_effect=bf_email_imap.ImapConnectionError("refusé")):
            self.env["bf.email"]._cron_imap_flag_writeback()
        self.inbound.invalidate_recordset()
        self.assertTrue(self.inbound.imap_flag_pending)

    def test_inbox_actions_flag_and_unflag(self):
        Email = self.as_owner()
        Email.inbox_run_action("flag", [self.inbound.id])
        self.assertTrue(self.inbound.is_flagged)
        row = Email.browse(self.inbound.id)._inbox_row()
        self.assertIs(row["is_flagged"], True)
        Email.inbox_run_action("unflag", [self.inbound.id])
        self.assertFalse(self.inbound.is_flagged)

    def test_search_operator(self):
        self.inbound.is_flagged = True
        Email = self.as_owner()
        for terme in ("est:suivi", "is:starred", "est:étoile"):
            found = Email.search(Email._search_domain_from_query(terme))
            self.assertEqual(found, self.inbound, terme)

    def test_a_stranger_cannot_star_my_mail(self):
        Email = self.env["bf.email"].with_user(self.stranger)
        with self.assertRaises(AccessError):
            Email.inbox_run_action("flag", [self.inbound.id])
        self.inbound.invalidate_recordset()
        self.assertFalse(self.inbound.is_flagged)


@tagged("post_install", "-at_install")
class TestServeurVersOdoo(MobileApiCase):

    def setUp(self):
        super().setUp()
        (self.outbound | self.with_attachment).write({
            "imap_in_inbox": False, "is_handled": True})

    def _mirror(self, fake):
        with patch(f"{IMAP}.open_connection", return_value=fake):
            self.env["bf.email"]._cron_imap_mirror()
        self.inbound.invalidate_recordset()

    def test_mirror_copies_a_server_star(self):
        self._mirror(FakeImapEtoiles(inbox={"101": self.inbound.message_id_header},
                                     flagged={("INBOX", "101")}))
        self.assertTrue(self.inbound.is_flagged)

    def test_mirror_copies_a_removed_star(self):
        self.inbound.is_flagged = True
        self._mirror(FakeImapEtoiles(inbox={"101": self.inbound.message_id_header}))
        self.assertFalse(self.inbound.is_flagged)

    def test_mirror_never_undoes_a_pending_click(self):
        self.as_owner().browse(self.inbound.id).action_flag()
        self._mirror(FakeImapEtoiles(inbox={"101": self.inbound.message_id_header}))
        self.assertTrue(self.inbound.is_flagged,
                        "le serveur n'a pas encore reçu le clic : il ne décide pas")

    def test_mirror_without_an_answer_changes_nothing(self):
        self.inbound.is_flagged = True
        self._mirror(FakeImapEtoiles(inbox={"101": self.inbound.message_id_header},
                                     broken_search=True))
        self.assertTrue(self.inbound.is_flagged)
        self.assertTrue(self.inbound.imap_in_inbox, "le reste du miroir a tourné")

    def _passe_dossier(self, fake, folder):
        fake.select(folder)
        self.env["bf.email"]._bf_suivi_dossier(fake, self.account, folder)
        self.inbound.invalidate_recordset()

    def test_folder_pass_stars_by_message_id(self):
        self.inbound.write({"imap_folder": "Archives/2026", "imap_in_inbox": False})
        fake = FakeImapEtoiles(
            mailboxes={"Archives/2026": {"907": self.inbound.message_id_header}},
            flagged={("Archives/2026", "907")})
        self._passe_dossier(fake, "Archives/2026")
        self.assertTrue(self.inbound.is_flagged)

    def test_folder_pass_removes_a_star_gone_from_the_server(self):
        self.inbound.write({"imap_folder": "Archives/2026", "imap_in_inbox": False,
                            "is_flagged": True})
        fake = FakeImapEtoiles(
            mailboxes={"Archives/2026": {"907": self.inbound.message_id_header}})
        self._passe_dossier(fake, "Archives/2026")
        self.assertFalse(self.inbound.is_flagged)

    def test_folder_pass_leaves_rows_of_other_folders(self):
        # Une copie étoilée AILLEURS ne décide pas pour une ligne rangée ici.
        self.inbound.write({"imap_folder": "Archives/2026", "imap_in_inbox": False})
        fake = FakeImapEtoiles(
            mailboxes={"Autre": {"1": self.inbound.message_id_header}},
            flagged={("Autre", "1")})
        self._passe_dossier(fake, "Autre")
        self.assertFalse(self.inbound.is_flagged)

    def test_folder_pass_does_not_unstar_when_a_header_is_unreadable(self):
        self.inbound.write({"imap_folder": "Archives/2026", "imap_in_inbox": False,
                            "is_flagged": True})
        fake = FakeImapEtoiles(
            mailboxes={"Archives/2026": {"907": "<autre@x>"}},
            # Un UID étoilé que FETCH ne rend pas : la liste est incomplète.
            flagged={("Archives/2026", "907"), ("Archives/2026", "999")})
        self._passe_dossier(fake, "Archives/2026")
        self.assertTrue(self.inbound.is_flagged)

    def test_inbox_pass_leaves_rows_that_left_the_inbox(self):
        # Archivée au téléphone, encore étoilée dans Archive : l'INBOX ne la
        # voit plus, ça ne veut pas dire que l'étoile est partie.
        self.inbound.write({"imap_folder": "INBOX", "imap_in_inbox": False,
                            "is_flagged": True})
        fake = FakeImapEtoiles(inbox={"5": "<autre@x>"})
        self._passe_dossier(fake, "INBOX")
        self.assertTrue(self.inbound.is_flagged)

    def test_inbox_pass_still_unstars_rows_in_the_inbox(self):
        self.inbound.write({"imap_folder": "INBOX", "imap_in_inbox": True,
                            "is_flagged": True})
        fake = FakeImapEtoiles(inbox={"101": self.inbound.message_id_header})
        self._passe_dossier(fake, "INBOX")
        self.assertFalse(self.inbound.is_flagged)

    def test_folder_pass_skips_pending_rows(self):
        self.inbound.write({"imap_folder": "Archives/2026", "imap_in_inbox": False})
        self.as_owner().browse(self.inbound.id).action_flag()
        fake = FakeImapEtoiles(
            mailboxes={"Archives/2026": {"907": self.inbound.message_id_header}})
        self._passe_dossier(fake, "Archives/2026")
        self.assertTrue(self.inbound.is_flagged)

    def test_reconcile_runs_the_folder_pass(self):
        self.inbound.write({"imap_folder": "Archives/2026", "imap_in_inbox": False})
        fake = FakeImapEtoiles(
            mailboxes={"Archives/2026": {"907": self.inbound.message_id_header}},
            flagged={("Archives/2026", "907")})
        with patch(f"{IMAP}.open_connection", return_value=fake):
            self.env["bf.email"]._cron_imap_reconcile(folders=["Archives/2026"])
        self.inbound.invalidate_recordset()
        self.assertTrue(self.inbound.is_flagged)


@tagged("post_install", "-at_install")
class TestNavigateurImap(MobileApiCase):

    def test_browser_shows_starred_and_answered(self):
        fake = FakeImapEtoiles(inbox={"1": "<un@x>", "2": "<deux@x>", "3": "<trois@x>"},
                               flagged={("INBOX", "1")}, answered={("INBOX", "2")})
        with patch(f"{IMAP}.open_connection", return_value=fake):
            res = self.as_owner().imap_browser_get_messages("INBOX")
        par_uid = {m["uid"]: m for m in res["messages"]}
        self.assertTrue(par_uid["1"]["is_flagged"])
        self.assertFalse(par_uid["2"]["is_flagged"])
        self.assertTrue(par_uid["2"]["is_replied"], "\\Answered du serveur")
        self.assertFalse(par_uid["3"]["is_replied"])
        self.assertFalse(fake.commands("STORE"), "le navigateur ne fait que lire")


@tagged("post_install", "-at_install")
class TestNonLusDuTelephone(MobileApiCase):

    def _ids(self, sql_params):
        where, params = sql_params
        self.env.flush_all()
        self.env.cr.execute("SELECT id FROM bf_email WHERE user_id = %s AND "
                            + where, [self.owner.id] + list(params))
        return {r[0] for r in self.env.cr.fetchall()}

    def test_unread_is_the_inbox_unread(self):
        Email = self.as_owner()
        self.inbound.is_muted = True
        self.with_attachment.write({"imap_in_inbox": False,
                                    "imap_folder": "Clients/Acme"})
        self.assertEqual(self._ids(Email._mobile_filter_sql("unread")),
                         self._ids(Email._mobile_filter_sql("inbox_unread")))
        self.assertNotIn(self.inbound.id, self._ids(Email._mobile_filter_sql("unread")))
        self.assertNotIn(self.with_attachment.id,
                         self._ids(Email._mobile_filter_sql("unread")))

    def test_the_extension_still_announces_mail_filed_by_a_rule(self):
        # L'avis de l'extension annonce aussi ce qu'une règle range dans un
        # dossier suivi : sa clause « neuf » ne suit PAS le « Non lus » de la
        # boîte.
        self.with_attachment.write({"imap_in_inbox": False,
                                    "imap_folder": "Clients/Acme"})
        neuf, _reveil = self.as_owner()._navigateur_filtres()
        self.assertIn(self.with_attachment.id, self._ids(neuf))


@tagged("post_install", "-at_install")
class TestCarteFinAvantDebut(MobileApiCase):

    def test_an_end_before_the_start_is_forgotten(self):
        Email = self.env["bf.email"]
        ev = {"start": "2027-01-12 19:00:00", "stop": "2027-01-12 18:00:00"}
        debut, fin = Email._bf_instants(ev)
        self.assertTrue(debut)
        self.assertIsNone(fin)
        tz = __import__("pytz").timezone("America/Montreal")
        self.assertNotIn("–", Email._bf_quand(ev, debut, fin, tz))

    def test_an_equal_end_is_forgotten_too(self):
        ev = {"start": "2027-01-12 19:00:00", "stop": "2027-01-12 19:00:00"}
        self.assertIsNone(self.env["bf.email"]._bf_instants(ev)[1])

    def test_a_normal_end_is_kept(self):
        ev = {"start": "2027-01-12 19:00:00", "stop": "2027-01-12 19:30:00"}
        self.assertTrue(self.env["bf.email"]._bf_instants(ev)[1])


@tagged("post_install", "-at_install")
class TestAccepteDeRendezVous(MobileApiCase):
    """Un « Accepté » de réservation se range ; le reste garde l'avis."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if ("resource.booking" not in cls.env
                or not hasattr(cls.env["resource.booking"], "_bf_ics_uid")):
            cls.booking = None
            return
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        calendar = cls.env["resource.calendar"].create({
            "name": "24/7 essai", "tz": "UTC",
            "attendance_ids": [Command.create({
                "name": "J%s" % d, "dayofweek": str(d), "hour_from": 0.0,
                "hour_to": 24.0, "day_period": "morning"}) for d in range(7)],
        })
        resource = cls.env["resource.resource"].create({
            "name": "Salle essai", "calendar_id": calendar.id,
            "resource_type": "material", "tz": "UTC"})
        combination = cls.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([resource.id])]})
        booking_type = cls.env["resource.booking.type"].create({
            "name": "Type essai", "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": calendar.id,
            "combination_rel_ids": [Command.create({
                "sequence": 0, "combination_id": combination.id})],
        })
        cls.invite = cls.env["res.partner"].create({
            "name": "Invitée", "email": "invitee@client.test"})
        cls.booking = cls.env["resource.booking"].create({
            "type_id": booking_type.id,
            "partner_ids": [Command.set([cls.invite.id])],
            "combination_id": combination.id,
            "combination_auto_assign": False,
            "user_id": cls.owner.id,
            "start": (fields.Datetime.now() + timedelta(days=5)).replace(
                minute=0, second=0, microsecond=0),
            "duration": 1.0,
        })

    def setUp(self):
        super().setUp()
        if not self.booking:
            self.skipTest("bf_appointment absent")

    def _ev(self, partstat="ACCEPTED", uid=None, sender="invitee@client.test",
            organizer="notifications@ailleurs.test"):
        return {"method": "REPLY", "uid": uid or self.booking._bf_ics_uid(),
                "organizer": organizer, "partstats": {sender: partstat}}

    def _range(self, ev, sender="invitee@client.test", owner=None, dmarc=False):
        Email = self.env["bf.email"]
        owner = owner or self.owner
        return Email._imip_reponse_en_place(
            ev, owner, sender, Email._get_self_addresses(owner), dmarc_failed=dmarc)

    def test_accepted_by_the_guest_is_filed(self):
        # L'ORGANIZER de la réponse ne nous désigne pas (vide ou l'adresse
        # générale) : la fiche décide.
        self.assertTrue(self._range(self._ev()))
        self.assertTrue(self._range(self._ev(organizer="")))

    def test_declined_or_tentative_stays(self):
        self.assertFalse(self._range(self._ev("DECLINED")))
        self.assertFalse(self._range(self._ev("TENTATIVE")))

    def test_someone_else_than_the_guest_stays(self):
        ev = self._ev(sender="collegue@client.test")
        self.assertFalse(self._range(ev, sender="collegue@client.test"))

    def test_another_instance_uid_stays(self):
        uid = "bf-appointment-%s@autre-instance.test" % self.booking.id
        self.assertFalse(self._range(self._ev(uid=uid)))

    def test_someone_elses_booking_stays(self):
        self.assertFalse(self._range(self._ev(), owner=self.stranger))

    def test_a_dmarc_failure_stays(self):
        self.assertFalse(self._range(self._ev(), dmarc=True))

    def test_the_ingest_files_the_notice(self):
        """De bout en bout : la relève range l'avis « Accepté » à l'arrivée."""
        msg = email.message.EmailMessage()
        msg["From"] = "Invitée <invitee@client.test>"
        msg["To"] = "owner@test.invalid"
        msg["Subject"] = "Accepté : Rendez-vous"
        msg["Message-ID"] = "<rdv-essai@client.test>"
        msg["Date"] = "Mon, 28 Dec 2026 10:00:00 -0500"
        msg.set_content("")
        ics = ("BEGIN:VCALENDAR\r\nMETHOD:REPLY\r\nPRODID:-//Google Inc//Google Calendar//EN\r\n"
               "VERSION:2.0\r\nBEGIN:VEVENT\r\nUID:%s\r\nDTSTAMP:20261228T150000Z\r\n"
               "DTSTART:20270105T150000Z\r\nDTEND:20270105T160000Z\r\n"
               "ATTENDEE;PARTSTAT=ACCEPTED:mailto:invitee@client.test\r\n"
               "SUMMARY:Rendez-vous\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
               % self.booking._bf_ics_uid())
        msg.add_attachment(ics.encode(), maintype="text", subtype="calendar",
                           params={"method": "REPLY"}, filename="invite.ics")
        Email = self.env["bf.email"].with_user(self.owner)
        Email._ingest_rfc822(msg.as_bytes(), 555, "INBOX", self.account)
        row = self.env["bf.email"].search(
            [("message_id_header", "=", "<rdv-essai@client.test>")])
        self.assertTrue(row)
        self.assertTrue(row.is_handled, "l'« Accepté » d'un rendez-vous se range seul")
