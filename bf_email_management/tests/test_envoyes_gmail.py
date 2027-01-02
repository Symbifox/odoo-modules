"""Le dossier des envoyés de Gmail est relevé aux cinq minutes.

Sur une boîte Gmail réelle, la relève vive (``_sync_account``) ne lisait
que le dossier nommé « Sent ». Gmail en français l'appelle
``[Gmail]/Messages envoy&AOk-s`` : le journal disait « folder 'Sent' not
selectable » à chaque passe, le filigrane des envoyés restait à 0, et les
envois n'entraient que par la réconciliation, aux six heures, d'un bloc.

Choix retenu : on CAPTE ces envois aux cinq minutes, avec
la bonne direction, mais leurs copies naissent « Traité ». Un envoi garde son
étiquette Gmail pour toujours : rien ne le range hors du dossier, et le
miroir ne pourrait jamais le traiter. La boîte ne prend que « Sent » par son
nom.

Les essais ne parlent jamais au réseau : ``FakeImap`` sert les SELECT, et la
recherche par UID, la recherche par date et la lecture d'un message sont
remplacées par ``_Boites``, qui tient une boîte par dossier.
"""
import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import patch

from odoo.tests import tagged

from .common import MobileApiCase
from .test_imap_folders_and_uid_guard import FakeImap

IMAP = "odoo.addons.bf_email_management.models.bf_email_imap"
GMAIL_SENT = "[Gmail]/Messages envoy&AOk-s"

CACHE_GMAIL = [
    {"name": "INBOX", "delimiter": "/", "noselect": False, "special": []},
    {"name": "[Gmail]", "delimiter": "/", "noselect": True, "special": []},
    {"name": "[Gmail]/Tous les messages", "delimiter": "/", "noselect": False,
     "special": ["\\All"]},
    {"name": GMAIL_SENT, "delimiter": "/", "noselect": False,
     "special": ["\\Sent"]},
]
CACHE_DEUX_SENT = [
    {"name": "INBOX", "delimiter": "/", "noselect": False, "special": []},
    {"name": "Sent Messages", "delimiter": "/", "noselect": False,
     "special": ["\\Sent"]},
    {"name": "Sent", "delimiter": "/", "noselect": False,
     "special": ["\\Sent"]},
]
CACHE_SENT_NON_MARQUE = [
    {"name": "INBOX", "delimiter": "/", "noselect": False, "special": []},
    {"name": "Sent", "delimiter": "/", "noselect": False, "special": []},
    {"name": "Sent Items", "delimiter": "/", "noselect": False,
     "special": ["\\Sent"]},
]
CACHE_MIGADU = [
    {"name": "INBOX", "delimiter": "/", "noselect": False, "special": []},
    {"name": "Sent", "delimiter": "/", "noselect": False,
     "special": ["\\Sent"]},
]


def _brut(message_id, expediteur="owner@test.invalid", date=None):
    # La date d'hier, jamais une date figée : passé 30 jours, la garde
    # d'ingestion retient le message et l'essai mesurerait la garde.
    date = date or format_datetime(
        datetime.now(timezone.utc) - timedelta(days=1), usegmt=True)
    return ("\r\n".join([
        f"Message-ID: {message_id}",
        f"From: {expediteur}",
        "To: client@acme.test",
        "Subject: Suivi du dossier",
        f"Date: {date}",
    ]) + "\r\n\r\nBonjour.\r\n").encode()


class _Boites:
    """Les boîtes du serveur de papier : ``{dossier: {uid: (brut, récent)}}``.

    ``récent`` dit si le message tombe dans la fenêtre d'une recherche par
    date ; c'est tout ce que le filigrane en lit.
    """

    def __init__(self, conn, boites):
        self.conn = conn
        self.boites = boites
        self.lus = []

    def _boite(self):
        return self.boites.get(self.conn.selected, {})

    def search_uids_above(self, conn, last_uid):
        return sorted(u for u in self._boite() if u > int(last_uid or 0))

    refuse = False

    def search_uids_in_range(self, conn, date_from=None, date_to=None,
                             strict=False):
        if self.refuse:
            return None if strict else []
        return sorted(u for u, (_brut_, recent) in self._boite().items()
                      if recent or not date_from)

    def fetch_rfc822(self, conn, uid):
        self.lus.append((self.conn.selected, int(uid)))
        entree = self._boite().get(int(uid))
        return entree[0] if entree else None


@tagged("post_install", "-at_install")
class TestEnvoyesGmail(MobileApiCase):

    def setUp(self):
        super().setUp()
        self.account.sudo().write({
            "folder_cache": json.dumps(CACHE_GMAIL),
            "folder_cache_date": "2999-01-01 00:00:00",
            "last_uid_inbox": 0,
            "last_uid_sent": 0,
        })

    def _relever(self, boites, refuse=False, unselectable=("Sent",)):
        """Une passe de la relève vive sur un serveur de papier (Gmail par défaut)."""
        conn = FakeImap(unselectable=set(unselectable))
        serveur = _Boites(conn, boites)
        serveur.refuse = refuse
        with patch(f"{IMAP}.open_connection", return_value=conn), \
                patch(f"{IMAP}.search_uids_above",
                      side_effect=serveur.search_uids_above), \
                patch(f"{IMAP}.search_uids_in_range",
                      side_effect=serveur.search_uids_in_range), \
                patch(f"{IMAP}.fetch_rfc822", side_effect=serveur.fetch_rfc822):
            self.env["bf.email"]._sync_account(self.account)
        return conn, serveur

    def _lignes(self, *message_ids):
        return self.env["bf.email"].with_context(active_test=False).search(
            [("message_id_header", "in", list(message_ids))])

    # -- le dossier que la relève lit ----------------------------------
    def test_la_releve_lit_le_dossier_marque_sent(self):
        self.account.sudo().last_uid_sent = 100
        conn, _serveur = self._relever({
            GMAIL_SENT: {101: (_brut("<e1@test.invalid>"), True),
                         102: (_brut("<e2@test.invalid>"), True)},
        })
        selects = [c[1] for c in conn.commands("SELECT")]
        self.assertIn(GMAIL_SENT, selects)
        self.assertNotIn("Sent", selects,
                         "la relève cherche encore « Sent », que Gmail n'a pas")
        lignes = self._lignes("<e1@test.invalid>", "<e2@test.invalid>")
        self.assertEqual(len(lignes), 2)
        self.assertEqual(set(lignes.mapped("imap_folder")), {GMAIL_SENT})
        self.assertEqual(set(lignes.mapped("direction")), {"out"})
        self.assertEqual(self.account.last_uid_sent, 102,
                         "le filigrane des envoyés doit avancer")

    def test_le_filigrane_avance_d_une_passe_a_l_autre(self):
        self.account.sudo().last_uid_sent = 100
        boites = {GMAIL_SENT: {101: (_brut("<f1@test.invalid>"), True)}}
        self._relever(boites)
        boites[GMAIL_SENT][102] = (_brut("<f2@test.invalid>"), True)
        _conn, serveur = self._relever(boites)
        self.assertEqual(serveur.lus, [(GMAIL_SENT, 102)],
                         "la 2e passe relit ce que la 1re a déjà pris")

    def test_un_filigrane_nul_est_amorce_a_sept_jours(self):
        vieux = {u: (_brut(f"<vieux-{u}@test.invalid>"), False)
                 for u in range(1, 6)}
        recents = {6: (_brut("<recent-6@test.invalid>"), True),
                   7: (_brut("<recent-7@test.invalid>"), True)}
        _conn, serveur = self._relever({GMAIL_SENT: {**vieux, **recents}})
        self.assertEqual(serveur.lus, [(GMAIL_SENT, 6), (GMAIL_SENT, 7)],
                         "un filigrane à 0 rejoue toute l'histoire des envois")
        self.assertEqual(self.account.last_uid_sent, 7)
        self.assertFalse(self._lignes(
            *[f"<vieux-{u}@test.invalid>" for u in range(1, 6)]))

    def test_un_dossier_aux_seuls_vieux_envois_n_est_pas_relu(self):
        vieux = {u: (_brut(f"<v-{u}@test.invalid>"), False) for u in (3, 4, 5)}
        _conn, serveur = self._relever({GMAIL_SENT: vieux})
        self.assertEqual(serveur.lus, [])
        self.assertEqual(self.account.last_uid_sent, 5,
                         "l'amorce doit s'écrire, sinon elle se rejoue à "
                         "chaque passe")

    def test_une_recherche_refusee_saute_la_passe(self):
        vieux = {u: (_brut(f"<r-{u}@test.invalid>"), False) for u in (1, 2)}
        conn, serveur = self._relever({GMAIL_SENT: vieux}, refuse=True)
        self.assertIn(GMAIL_SENT, [c[1] for c in conn.commands("SELECT")],
                      "la relève n'a même pas ouvert le dossier des envois")
        self.assertEqual(serveur.lus, [],
                         "un refus lu comme « dossier vide » rejoue tout")
        self.assertEqual(self.account.last_uid_sent, 0)

    def test_l_inbox_a_zero_n_est_pas_amorcee(self):
        # Témoin : l'amorce ne vise que les envoyés. L'INBOX d'un compte
        # neuf est semée au branchement (`_semer_le_filigrane`), pas ici.
        self.account.sudo().last_uid_sent = 50
        boites = {"INBOX": {u: (_brut(f"<i-{u}@test.invalid>"), False)
                            for u in (1, 2)}}
        _conn, serveur = self._relever(boites)
        self.assertEqual(serveur.lus, [("INBOX", 1), ("INBOX", 2)])

    def test_releve_complete_chez_migadu(self):
        self.account.sudo().write({"folder_cache": json.dumps(CACHE_MIGADU),
                                   "last_uid_sent": 10})
        conn, serveur = self._relever(
            {"Sent": {11: (_brut("<m-11@test.invalid>"), True)}},
            unselectable=())
        self.assertIn("Sent", [c[1] for c in conn.commands("SELECT")])
        self.assertEqual(serveur.lus, [("Sent", 11)])
        ligne = self._lignes("<m-11@test.invalid>")
        self.assertEqual(ligne.direction, "out")
        self.assertEqual(ligne.imap_folder, "Sent")
        self.assertEqual(self.account.last_uid_sent, 11)

    def test_chez_migadu_un_filigrane_nul_est_aussi_amorce(self):
        self.account.sudo().folder_cache = json.dumps(CACHE_MIGADU)
        boites = {"Sent": {1: (_brut("<mv-1@test.invalid>"), False),
                           2: (_brut("<mr-2@test.invalid>"), True)}}
        _conn, serveur = self._relever(boites, unselectable=())
        self.assertEqual(serveur.lus, [("Sent", 2)])

    def test_deux_dossiers_marques_sent_sent_l_emporte(self):
        self.account.sudo().folder_cache = json.dumps(CACHE_DEUX_SENT)
        self.assertEqual(self.account._live_folders(), ("INBOX", "Sent"))

    def test_l_amorce_du_branchement_prend_le_dossier_de_la_releve(self):
        self.account.sudo().folder_cache = json.dumps(CACHE_SENT_NON_MARQUE)
        self.assertEqual(self.account._sent_folder_live(), "Sent Items")
        conn = FakeImap()
        serveur = _Boites(conn, {
            "Sent": {u: (b"", False) for u in range(1, 40)},
            "Sent Items": {7: (b"", False), 8: (b"", True)},
        })
        with patch(f"{IMAP}.open_connection", return_value=conn), \
                patch(f"{IMAP}.search_uids_in_range",
                      side_effect=serveur.search_uids_in_range):
            self.assertTrue(self.account._semer_le_filigrane())
        self.assertEqual(self.account.last_uid_sent, 7,
                         "semé dans l'espace de UID d'un autre dossier")

    # -- la migration ----------------------------------------------------
    def test_la_migration_remet_a_zero_les_filigranes_gmail(self):
        Compte = self.env["bf.email.account"].sudo()
        migadu = self.account.copy({"login": "migadu@test.invalid",
                                    "folder_cache": json.dumps(CACHE_MIGADU),
                                    "last_uid_sent": 500})
        sans_cache = self.account.copy({"login": "sanscache@test.invalid",
                                        "folder_cache": False,
                                        "last_uid_sent": 500})
        self.account.sudo().last_uid_sent = 500
        remis = Compte.with_context(active_test=False).search(
            [("id", "in", (self.account | migadu | sans_cache).ids)]
        )._remettre_filigranes_envoyes_jamais_avances()
        self.assertEqual(remis, self.account)
        self.assertEqual(self.account.last_uid_sent, 0)
        self.assertEqual(migadu.last_uid_sent, 500)
        self.assertEqual(sans_cache.last_uid_sent, 500)

    def test_un_dossier_d_envoyes_vide_ne_bloque_rien(self):
        conn, serveur = self._relever({GMAIL_SENT: {}})
        self.assertIn(GMAIL_SENT, [c[1] for c in conn.commands("SELECT")])
        self.assertEqual(serveur.lus, [])
        self.assertEqual(self.account.last_uid_sent, 0)

    def test_sans_cache_la_releve_lit_sent(self):
        self.account.sudo().folder_cache = False
        self.assertEqual(self.account._live_folders(), ("INBOX", "Sent"))

    def test_chez_migadu_la_releve_lit_sent(self):
        self.account.sudo().folder_cache = json.dumps(CACHE_MIGADU)
        self.assertEqual(self.account._live_folders(), ("INBOX", "Sent"))

    # -- le filigrane ---------------------------------------------------
    def test_le_filigrane_des_envoyes_vit_dans_last_uid_sent(self):
        self.assertEqual(self.account._watermark_field(GMAIL_SENT),
                         "last_uid_sent")
        self.assertEqual(self.account._watermark_field("Sent"), "last_uid_sent")
        self.assertEqual(self.account._watermark_field("INBOX"),
                         "last_uid_inbox")
        self.assertEqual(self.account._watermark_field("Archives/2026"),
                         "last_uid_archives_2026")
        self.account._set_watermark(GMAIL_SENT, 500)
        self.assertEqual(self.account.last_uid_sent, 500)
        self.assertEqual(self.account._get_watermark(GMAIL_SENT), 500)

    # -- ce que devient la copie ----------------------------------------
    def _ingerer(self, message_id, dossier, expediteur="owner@test.invalid"):
        self.env["bf.email"].with_user(self.owner)._ingest_rfc822(
            _brut(message_id, expediteur), 777, dossier, self.account)
        return self._lignes(message_id)

    def test_un_envoi_depuis_un_alias_est_sortant(self):
        ligne = self._ingerer("<alias@test.invalid>", GMAIL_SENT,
                              expediteur="direction@autre.test")
        self.assertEqual(ligne.direction, "out",
                         "un envoi fait depuis un alias, rangé aux envoyés, "
                         "est sortant")
        temoin = self._ingerer("<alias-inbox@test.invalid>", "INBOX",
                               expediteur="direction@autre.test")
        self.assertEqual(temoin.direction, "in")

    def test_une_copie_gmail_nait_traitee(self):
        ligne = self._ingerer("<nait@test.invalid>", GMAIL_SENT)
        self.assertTrue(ligne.is_handled,
                        "une copie Gmail ne sort jamais de son dossier : "
                        "elle naît « Traité »")
        self.assertFalse(ligne._is_sent_copy())

    def test_une_copie_sent_entre_encore_en_boite(self):
        self.account.sudo().folder_cache = json.dumps(CACHE_MIGADU)
        ligne = self._ingerer("<migadu@test.invalid>", "Sent")
        self.assertFalse(ligne.is_handled, "la copie « Sent » entre "
                         "en boîte, comme un envoi fait depuis Odoo")
        self.assertTrue(ligne._is_sent_copy())

    # -- les invitations -------------------------------------------------
    def test_les_envoyes_gmail_ne_sont_pas_lus_comme_des_invitations(self):
        import email
        import email.policy
        msg = email.message_from_bytes(_brut("<ics@test.invalid>"),
                                       policy=email.policy.default)
        with patch("odoo.addons.bf_email_management.models.imip"
                   ".parse_imip_events", return_value=[]) as lecture:
            self.env["bf.email"]._maybe_ingest_calendar_invite(
                msg, self.account, GMAIL_SENT)
            self.assertFalse(lecture.called,
                             "nos propres envois lus comme des invitations")
            self.env["bf.email"]._maybe_ingest_calendar_invite(
                msg, self.account, "INBOX")
            self.assertTrue(lecture.called, "témoin : l'INBOX est bien lue")

    # -- un envoi fait depuis Odoo, recopié par Gmail -----------------------
    def _message_odoo(self, message_id):
        # La garde de lien exige que le propriétaire puisse écrire au
        # document du message : un contact, ici.
        self.owner.sudo().groups_id |= self.env.ref("base.group_partner_manager")
        return self.env["mail.message"].sudo().create({
            "subject": "Suivi du dossier",
            "body": "<p>Envoyé depuis Odoo.</p>",
            "message_id": message_id,
            # Un envoi du chatter d'Odoo est un « comment » ; un « email »
            # naîtrait `source='gateway'` (voir `_prepare_email_vals`).
            "message_type": "comment",
            "model": "res.partner",
            "res_id": self.partner.id,
            "author_id": self.owner.partner_id.id,
            "email_from": "owner@test.invalid",
        })

    def test_un_envoi_d_odoo_recopie_par_gmail_suit_la_regle_du_chatter(self):
        self._message_odoo("<odoo-gmail@test.invalid>")
        ligne = self._ingerer("<odoo-gmail@test.invalid>", GMAIL_SENT)
        self.assertEqual(ligne.source, "chatter")
        self.assertFalse(ligne.is_handled,
                         "le sort d'un envoi d'Odoo dépend de l'ordre des crons")

    def test_un_envoi_d_odoo_trouve_en_archive_reste_gare(self):
        self._message_odoo("<odoo-archive@test.invalid>")
        ligne = self._ingerer("<odoo-archive@test.invalid>", "Archives/2026")
        self.assertEqual(ligne.source, "chatter")
        self.assertTrue(ligne.is_handled)


@tagged("post_install", "-at_install")
class TestRechercheStricte(MobileApiCase):
    """``search_uids_in_range`` réelle : un refus n'est pas un dossier vide."""

    class _Conn:
        def __init__(self, reponse):
            self.reponse = reponse

        def uid(self, *args):
            return self.reponse

    def test_un_refus_rend_none_en_strict(self):
        from odoo.addons.bf_email_management.models import bf_email_imap
        refus = self._Conn(("NO", [b"busy"]))
        self.assertIsNone(bf_email_imap.search_uids_in_range(refus, strict=True))
        self.assertEqual(bf_email_imap.search_uids_in_range(refus), [])

    def test_un_dossier_vide_rend_une_liste_vide(self):
        from odoo.addons.bf_email_management.models import bf_email_imap
        vide = self._Conn(("OK", [b""]))
        self.assertEqual(bf_email_imap.search_uids_in_range(vide, strict=True), [])
        self.assertEqual(bf_email_imap.search_uids_in_range(vide), [])
        plein = self._Conn(("OK", [b"3 1 2"]))
        self.assertEqual(
            bf_email_imap.search_uids_in_range(plein, strict=True), [1, 2, 3])
