"""Le miroir ne relit plus au serveur un en-tête déjà lu.

Mesuré sur une vraie boîte : une INBOX de plusieurs dizaines de milliers de
messages qu'aucune ligne ne revendique. Le miroir en redemandait les en-têtes à
chaque passe, plus de trois minutes toutes les cinq minutes. Le registre des Message-ID
(``bf.email.imap.index``) garde ce qui a été lu ; seuls les UID neufs le sont.

Ce qui doit tenir, au-delà de la vitesse : une ligne née APRÈS la lecture de
son UID se rattache quand même, un changement d'UIDVALIDITY fait tout relire,
une réponse ratée du serveur ne vide ni le registre ni la boîte, le registre
d'une boîte ne sert jamais à une autre, et il disparaît avec elle.
"""
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.sql_db import db_connect
from odoo.tests import tagged

from ..models.bf_email import MIRROR_LOCK_CLASS
from .common import MobileApiCase
from .test_imap_folders_and_uid_guard import FakeImap

IMAP = "odoo.addons.bf_email_management.models.bf_email_imap"


class FakeImapUV(FakeImap):
    """Le faux serveur, qui sait aussi refuser un SEARCH ou un FETCH."""

    def __init__(self, *args, fail_search_all=False, fail_fetch=False, **kw):
        super().__init__(*args, **kw)
        self.fail_search_all = fail_search_all
        self.fail_fetch = fail_fetch

    def uid(self, command, *args):
        if command == "SEARCH" and args[1:] == ("ALL",) and self.fail_search_all:
            self.calls.append((command,) + args)
            return ("NO", [b"server busy"])
        if command == "FETCH" and self.fail_fetch and self._entete_court(args):
            self.calls.append((command,) + args)
            raise OSError("connexion coupée")
        return super().uid(command, *args)

    @staticmethod
    def _entete_court(args):
        spec = str(args[1]).upper() if len(args) > 1 else ""
        return "DATE FROM SUBJECT MESSAGE-ID" in spec

    def uids_lus(self):
        """Les UID dont on a demandé l'en-tête court du miroir."""
        out = []
        for call in self.calls:
            if call[0] == "FETCH" and self._entete_court(call[1:]):
                out.extend(str(call[1]).split(","))
        return out

    def entetes_lus(self):
        return len(self.uids_lus())


@tagged("post_install", "-at_install")
class TestRegistreMiroir(MobileApiCase):

    def setUp(self):
        super().setUp()
        # Une seule ligne en boîte, celle de l'UID 101.
        (self.outbound | self.with_attachment).write({
            "imap_in_inbox": False, "is_handled": True,
        })
        self.Index = self.env["bf.email.imap.index"].sudo()

    def _inbox(self, extra):
        boite = {"101": self.inbound.message_id_header}
        boite.update(extra)
        return boite

    def _mirror(self, fake, account=None):
        fake.calls.clear()
        with patch(f"{IMAP}.open_connection", return_value=fake):
            res = self.env["bf.email"]._imap_mirror_account(
                account or self.account)
        self.env.invalidate_all()
        return res

    def _inscrits(self, uidvalidity=None, account=None):
        self.env.cr.execute(
            "SELECT uid, uidvalidity, COALESCE(message_id, '') "
            "FROM bf_email_imap_index WHERE account_id = %s",
            ((account or self.account).id,))
        return {str(uid): mid for uid, uv, mid in self.env.cr.fetchall()
                if uidvalidity is None or uv == uidvalidity}

    def _ligne(self, mid, **vals):
        base = {
            "subject": "Ligne d'essai", "email_from": "client@acme.test",
            "direction": "in", "status": "new", "source": "gateway",
            "user_id": self.owner.id, "message_id_header": mid,
            "date": "2026-12-31 12:00:00",
        }
        base.update(vals)
        return self.env["bf.email"].sudo().create(base)

    # -- l'essentiel : ne pas relire -----------------------------------

    def test_second_pass_reads_no_header_already_read(self):
        etrangers = {str(u): "<autre-%s@test.invalid>" % u for u in range(200, 250)}
        etrangers["250"] = ""  # un message sans Message-ID
        fake = FakeImapUV(inbox=self._inbox(etrangers))

        self._mirror(fake)
        self.assertEqual(fake.entetes_lus(), 51)
        inscrits = self._inscrits("1")
        self.assertEqual(len(inscrits), 51)
        self.assertEqual(inscrits["250"], "",
                         "sans Message-ID, l'UID est inscrit quand même")

        self._mirror(fake)
        self.assertEqual(
            fake.entetes_lus(), 0,
            "un en-tête déjà lu ne se redemande pas au serveur")

    def test_only_new_uids_are_read(self):
        fake = FakeImapUV(inbox=self._inbox({"200": "<a@test.invalid>"}))
        self._mirror(fake)
        fake.mailboxes["INBOX"]["201"] = "<b@test.invalid>"
        self._mirror(fake)
        self.assertEqual(fake.uids_lus(), ["201"])

    # -- le comportement de la passe ne change pas ----------------------

    def test_a_row_born_after_its_uid_was_read_is_still_anchored(self):
        # La passerelle en retard sur l'IMAP : l'UID est lu avant que la
        # ligne porte son Message-ID. Un simple « déjà vu » l'aurait perdue
        # pour toujours. Le Message-ID est ÉCRIT juste avant la passe, et
        # l'ORM le tient encore en mémoire : la jointure SQL doit le voir.
        fake = FakeImapUV(inbox=self._inbox({"300": "<tard@test.invalid>"}))
        self._mirror(fake)
        tard = self._ligne("<provisoire@test.invalid>")
        self.env.flush_all()
        tard.message_id_header = "<tard@test.invalid>"
        self._mirror(fake)
        self.assertEqual(fake.entetes_lus(), 0)
        self.assertEqual(tard.imap_uid, "300")
        self.assertEqual(tard.imap_folder, "INBOX")
        self.assertTrue(tard.imap_in_inbox)

    def test_a_row_found_on_the_first_pass_is_anchored_at_once(self):
        tot = self._ligne("<tot@test.invalid>")
        self._mirror(FakeImapUV(inbox=self._inbox({"310": "<tot@test.invalid>"})))
        self.assertEqual(tot.imap_uid, "310")

    def test_a_return_to_the_inbox_is_still_seen_through_the_registry(self):
        fake = FakeImapUV(inbox=self._inbox({"400": "<revenu@test.invalid>"}))
        self._mirror(fake)
        revenu = self._ligne(
            "<revenu@test.invalid>", source="imap", status="read",
            account_id=self.account.id, imap_uid="77",
            imap_folder="Archives/2026", imap_in_inbox=False, is_handled=True)
        self._mirror(fake)
        self.assertEqual(fake.entetes_lus(), 0)
        self.assertFalse(revenu.is_handled)
        self.assertEqual(revenu.imap_uid, "400")
        self.assertTrue(revenu.imap_in_inbox)

    def test_another_account_never_reads_this_registry(self):
        # Même UID, autre boîte, autre message : le registre de l'une ne doit
        # ni épargner une lecture à l'autre, ni lui prêter un Message-ID.
        self._mirror(FakeImapUV(inbox=self._inbox({"200": "<a@test.invalid>"})))
        autre = self.env["bf.email.account"].create({
            "name": "Autre boîte", "user_id": self.stranger.id,
            "host": "imap.test.invalid", "port": 993,
            "login": "stranger@test.invalid", "password": "x",
            "state": "connected",
        })
        a_lui = self.env["bf.email"].sudo().create({
            "subject": "À l'autre", "email_from": "x@acme.test",
            "direction": "in", "status": "new", "source": "gateway",
            "user_id": self.stranger.id, "message_id_header": "<a@test.invalid>",
            "date": "2026-12-31 12:00:00",
        })
        fake = FakeImapUV(inbox={"200": "<c@test.invalid>"})
        self._mirror(fake, account=autre)
        self.assertEqual(fake.uids_lus(), ["200"])
        self.assertFalse(a_lui.imap_uid)
        self.assertEqual(self._inscrits(account=autre), {"200": "<c@test.invalid>"})
        self.assertEqual(self._inscrits()["200"], "<a@test.invalid>")

    # -- ce qui invalide le registre ------------------------------------

    def test_a_new_uidvalidity_rereads_everything(self):
        fake = FakeImapUV(inbox=self._inbox(
            {"500": "<x@test.invalid>", "501": "<y@test.invalid>"}))
        self._mirror(fake)
        fake.uidvalidity = "2"
        self._mirror(fake)
        self.assertEqual(sorted(fake.uids_lus()), ["500", "501"])
        self.assertEqual(set(self._inscrits("2")), {"500", "501"})
        self.assertFalse(self._inscrits("1"),
                         "rien ne reste d'une UIDVALIDITY périmée")

    def test_a_stale_uidvalidity_is_never_used_even_unpruned(self):
        # L'élagage peut échouer (il avale ses erreurs) : la lecture du
        # registre doit alors ignorer d'elle-même une UIDVALIDITY périmée,
        # sinon l'UID 500 d'hier prêterait son Message-ID au message neuf.
        fake = FakeImapUV(inbox=self._inbox({"500": "<hier@test.invalid>"}))
        self._mirror(fake)
        hier = self._ligne("<hier@test.invalid>")
        fake.uidvalidity = "2"
        fake.mailboxes["INBOX"]["500"] = "<aujourdhui@test.invalid>"
        Index = type(self.env["bf.email.imap.index"])
        with patch.object(Index, "_bf_elaguer", lambda *a, **k: 0):
            self._mirror(fake)
        self.assertEqual(fake.uids_lus(), ["500"])
        self.assertFalse(hier.imap_uid,
                         "le message d'hier n'est pas en boîte sous l'UID 500")

    def test_uids_gone_from_the_inbox_leave_the_registry(self):
        fake = FakeImapUV(inbox=self._inbox(
            {str(u): "<z-%s@test.invalid>" % u for u in range(600, 610)}))
        self._mirror(fake)
        del fake.mailboxes["INBOX"]["605"]
        self._mirror(fake)
        self.assertNotIn("605", self._inscrits())
        self.assertEqual(len(self._inscrits()), 9)

    def test_pointing_the_account_elsewhere_empties_its_registry(self):
        fake = FakeImapUV(inbox=self._inbox({"620": "<p@test.invalid>"}))
        self._mirror(fake)
        self.account.write({"state": "error"})
        self.assertTrue(self._inscrits(), "un champ sans rapport ne vide rien")
        self.account.login = "ailleurs@test.invalid"
        self.assertFalse(self._inscrits())

    def test_deactivating_the_account_empties_its_registry(self):
        fake = FakeImapUV(inbox=self._inbox({"630": "<q@test.invalid>"}))
        self._mirror(fake)
        self.account.active = False
        self.assertFalse(self._inscrits())

    def test_the_cron_sweeps_an_account_deactivated_behind_its_back(self):
        self._mirror(FakeImapUV(inbox=self._inbox({"640": "<r@test.invalid>"})))
        self.env.cr.execute(
            "UPDATE bf_email_account SET active = false WHERE id = %s",
            (self.account.id,))
        self.env["bf.email.imap.index"]._bf_purger_inactifs()
        self.assertFalse(self._inscrits())

    def test_the_registry_belongs_to_its_account(self):
        self._mirror(FakeImapUV(inbox=self._inbox({"900": "<u@test.invalid>"})))
        self.assertTrue(self._inscrits())
        compte = self.account.id
        self.account.unlink()
        self.env.cr.execute(
            "SELECT count(*) FROM bf_email_imap_index WHERE account_id = %s",
            (compte,))
        self.assertEqual(self.env.cr.fetchone()[0], 0,
                         "le registre part avec son compte")

    # -- les réponses ratées ----------------------------------------------

    def test_a_failed_search_empties_neither_registry_nor_inbox(self):
        fake = FakeImapUV(inbox=self._inbox(
            {str(u): "<w-%s@test.invalid>" % u for u in range(700, 705)}))
        self._mirror(fake)
        fake.fail_search_all = True
        self._mirror(fake)
        self.assertEqual(len(self._inscrits()), 5,
                         "une réponse ratée n'est pas une boîte vide")
        self.assertTrue(self.inbound.imap_in_inbox,
                        "ni une raison de tout passer à « Traité »")
        self.assertFalse(self.inbound.is_handled)

    def test_a_failed_fetch_registers_nothing_and_is_read_again(self):
        fake = FakeImapUV(inbox=self._inbox({"710": "<f@test.invalid>"}),
                          fail_fetch=True)
        self._mirror(fake)
        self.assertFalse(self._inscrits())
        fake.fail_fetch = False
        self._mirror(fake)
        self.assertEqual(fake.uids_lus(), ["710"])
        self.assertEqual(self._inscrits(), {"710": "<f@test.invalid>"})

    def test_without_uidvalidity_nothing_is_kept_and_all_is_reread(self):
        fake = FakeImapUV(inbox=self._inbox({"800": "<v@test.invalid>"}),
                          uidvalidity=None)
        self._mirror(fake)
        self._mirror(fake)
        self.assertEqual(fake.entetes_lus(), 1)
        self.assertFalse(self._inscrits())

    # -- ce que le registre refuse, sans faire tomber la passe -----------

    def test_an_uid_beyond_int4_is_read_each_time_without_breaking(self):
        tot = self._ligne("<grand@test.invalid>")
        fake = FakeImapUV(inbox=self._inbox({"3000000000": "<grand@test.invalid>",
                                             "820": "<petit@test.invalid>"}))
        self._mirror(fake)
        self.assertEqual(tot.imap_uid, "3000000000")
        self.assertEqual(set(self._inscrits()), {"820"})

    def test_an_oversized_message_id_is_not_registered(self):
        long_mid = "<%s@test.invalid>" % ("x" * 3000)
        fake = FakeImapUV(inbox=self._inbox({"830": long_mid,
                                             "831": "<court@test.invalid>"}))
        self._mirror(fake)
        self.assertEqual(set(self._inscrits()), {"831"})
        self._mirror(fake)
        self.assertEqual(fake.uids_lus(), ["830"])

    # -- la première passe d'une grosse boîte ------------------------------

    def test_a_big_mailbox_fills_in_by_chunks_newest_first(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email.mirror_max_new_uids", "3")
        fake = FakeImapUV(inbox=self._inbox(
            {str(u): "<g-%s@test.invalid>" % u for u in range(1000, 1008)}))
        self._mirror(fake)
        self.assertEqual(sorted(fake.uids_lus()), ["1005", "1006", "1007"])
        self._mirror(fake)
        self.assertEqual(sorted(fake.uids_lus()), ["1002", "1003", "1004"])
        self._mirror(fake)
        self._mirror(fake)
        self.assertEqual(fake.entetes_lus(), 0)
        self.assertEqual(len(self._inscrits()), 8)

    def test_filling_in_never_concludes_an_exit(self):
        # UIDVALIDITY neuve, le message de la ligne ancrée
        # est toujours là mais sous un UID plus vieux que les plus récents.
        # Tant que la passe 1 ne l'a pas lu, la passe 2 le croirait sorti.
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email.mirror_max_new_uids", "3")
        mid = self.inbound.message_id_header
        self._mirror(FakeImapUV(inbox={"101": mid}, uidvalidity="1"))
        boite = {"1000": mid}
        boite.update({str(u): "<n-%s@test.invalid>" % u for u in range(1001, 1011)})
        fake = FakeImapUV(inbox=boite, uidvalidity="2")
        self._mirror(fake)
        self.assertTrue(self.inbound.imap_in_inbox)
        self.assertFalse(self.inbound.is_handled,
                         "le message n'a pas quitté la boîte")
        for _passe in range(4):
            self._mirror(fake)
        self.assertEqual(self.inbound.imap_uid, "1000")
        self.assertTrue(self.inbound.imap_in_inbox)
        self.assertFalse(self.inbound.is_handled)
        del fake.mailboxes["INBOX"]["1000"]
        self._mirror(fake)
        self.assertTrue(self.inbound.is_handled,
                        "le remplissage fini, une vraie sortie se conclut")

    # -- une passe par boîte à la fois ------------------------------------

    def test_a_mailbox_already_being_mirrored_is_skipped(self):
        fake = FakeImapUV(inbox=self._inbox({"1100": "<l@test.invalid>"}))
        # Une VRAIE autre connexion : en mode d'essai, `registry.cursor()`
        # partagerait la session, et un verrou consultatif s'y reprend.
        with db_connect(self.env.cr.dbname).cursor() as autre:
            autre.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                          (MIRROR_LOCK_CLASS, self.account.id))
            self.assertEqual(self._mirror(fake), 0)
            self.assertFalse(fake.calls, "la boîte n'est même pas ouverte")
            autre.rollback()
        self._mirror(fake)
        self.assertTrue(fake.calls)

    # -- vie privée ---------------------------------------------------------

    def test_nobody_reads_the_registry_through_the_orm(self):
        admin = self.env.ref("base.user_admin")
        with self.assertRaises(AccessError):
            self.env["bf.email.imap.index"].with_user(admin).search([])
