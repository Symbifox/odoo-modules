"""Un texto entre deux lignes de la même instance se livre ici, sans VOIP.ms
(18.0.5.29.0).

VOIP.ms répond « success » à un envoi entre deux DID du même compte et ne le
livre jamais. Ce qui est éprouvé : le branchement
« ligne de l'instance » (et lui seul : un destinataire externe part par le
transport comme avant), le message entrant bâti par le chemin du webhook, le
corps livré, les pièces d'un MMS, deux envois identiques à la même seconde, les
cas limites (ligne visée inactive, sans SMS, la sienne), la frontière entre
personnes des deux côtés, l'échec qui ne laisse jamais un « sent » sans entrant, et le
sondeur qui n'y touche pas. Transport simulé, aucun envoi réel, numéros fictifs
(555-01xx).
"""

import base64
import re
from datetime import datetime
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

PNG_1PX = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA"
    "60e6kgAAAABJRU5ErkJggg=="
)


@tagged("bf_sms_archive", "post_install", "-at_install")
class TestLivraisonLocale(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groupes = "base.group_user,bf_sms_archive.group_sms_user"
        cls.alice = new_test_user(cls.env, login="alice_loc", groups=groupes)
        cls.bob = new_test_user(cls.env, login="bob_loc", groups=groupes)
        cls.carol = new_test_user(cls.env, login="carol_loc", groups=groupes)
        Line = cls.env["sms.archive.line"]

        def ligne(did, owner, **extra):
            vals = {"label": "Ligne fictive " + did, "did": did, "owner_id": owner.id}
            vals.update(extra)
            return Line.create(vals)

        cls.ligne_a = ligne("5145550150", cls.alice, user_ids=[(6, 0, cls.bob.ids)])
        cls.ligne_c = ligne("5145550151", cls.carol)
        cls.ligne_sans_sms = ligne("5145550152", cls.carol, sms_enabled=False)
        cls.ligne_sans_mms = ligne("5145550153", cls.carol, mms_enabled=False)
        cls.ligne_inactive = ligne("5145550154", cls.carol, active=False)
        cls.Msg = cls.env["sms.archive.message"]
        cls.Thread = cls.env["sms.archive.thread"]

    def setUp(self):
        super().setUp()
        self.envois = []
        Voipms = type(self.env["sms.archive.voipms"])

        def sms(self_, did, dst, message):
            self.envois.append(("sms", did, dst, message))
            return str(90000000 + len(self.envois))

        def mms(self_, did, dst, message, medias):
            self.envois.append(("mms", did, dst, message, len(medias)))
            return str(91000000 + len(self.envois))

        for nom, faux in (("_voipms_send_sms", sms), ("_voipms_send_mms", mms)):
            p = patch.object(Voipms, nom, faux)
            p.start()
            self.addCleanup(p.stop)

    def _envoyer(self, ligne, dst, corps, user=None, media=None, **ctx):
        Msg = self.Msg.with_user(user or ligne.owner_id).with_context(**ctx)
        return self.Msg.sudo().browse(Msg.action_send(ligne.id, dst, corps, media))

    def _entrants(self, ligne, de="+15145550150"):
        """Les messages reçus sur ``ligne`` en provenance du numéro ``de``."""
        return self.Msg.sudo().search(
            [
                ("line_id", "=", ligne.id),
                ("direction", "=", "in"),
                ("thread_id.phone_normalized", "=", de),
            ]
        )

    # ── Le branchement ─────────────────────────────────────────────

    def test_vers_une_ligne_de_l_instance_livre_ici(self):
        """Numéro tapé à la main : c'est le numéro normalisé qui est comparé."""
        sortant = self._envoyer(self.ligne_a, "(514) 555-0151", "Bonjour")
        self.assertEqual(self.envois, [], "VOIP.ms n'est pas appelé")
        self.assertEqual(sortant.delivery_state, "sent")
        self.assertFalse(sortant.error)
        self.assertEqual(sortant.thread_id.owner_id, self.alice)
        self.assertEqual(sortant.thread_id.phone_normalized, "+15145550151")
        entrant = self._entrants(self.ligne_c)
        self.assertEqual(len(entrant), 1)
        self.assertEqual(entrant.thread_id.owner_id, self.carol)
        self.assertEqual(entrant.body, "Bonjour")
        self.assertFalse(entrant.is_read)
        self.assertEqual(entrant.date_sent_ms, sortant.date_sent_ms)

    def test_destinataire_externe_part_par_voipms_comme_avant(self):
        sortant = self._envoyer(self.ligne_a, "+15145550199", "Bonjour")
        self.assertEqual(self.envois, [("sms", "5145550150", "5145550199", "Bonjour")])
        self.assertEqual(sortant.voipms_id, "90000001")
        self.assertEqual(sortant.delivery_state, "sent")
        self.assertEqual(sortant.import_batch_id, "voipms-live")
        entrants = self.Msg.sudo().search(
            [("direction", "=", "in"), ("date_sent_ms", "=", sortant.date_sent_ms)]
        )
        self.assertFalse(entrants, "rien n'est livré en local")

    def test_identifiant_local_jamais_un_id_voipms(self):
        """Un id VOIP.ms : des chiffres, des virgules quand l'envoi est segmenté."""
        sortant = self._envoyer(self.ligne_a, "+15145550151", "Bonjour")
        entrant = self._entrants(self.ligne_c)
        for ident in (sortant.voipms_id, entrant.voipms_id):
            self.assertTrue(ident.startswith("local-"))
            self.assertFalse(re.fullmatch(r"[0-9,]+", ident))
        self.assertNotEqual(sortant.voipms_id, entrant.voipms_id)

    # ── Ce qui est livré ───────────────────────────────────────────

    def test_corps_livre_est_le_corps_archive_en_un_seul_message(self):
        """Long, avec apostrophe courbe : normalisé GSM-7, plusieurs segments."""
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_sms_archive.gsm7_normalize", "1"
        )
        brut = "L’essai fictif " + "abcdefghij " * 20
        self.assertGreater(len(self.Msg._split_segments(brut)), 1)
        sortant = self._envoyer(self.ligne_a, "+15145550151", brut)
        entrant = self._entrants(self.ligne_c)
        self.assertEqual(len(entrant), 1, "les segments réunis en UN message")
        self.assertEqual(entrant.body, sortant.body)
        self.assertNotEqual(sortant.body, brut, "témoin : le corps a été normalisé")
        self.assertFalse(entrant.is_mms)
        self.assertEqual(self.envois, [])

    def test_deux_envois_identiques_a_la_meme_seconde(self):
        fige = datetime(2026, 12, 4, 20, 0, 0)  # noqa: DTZ001 (UTC naïf, comme Odoo)
        with patch.object(fields.Datetime, "now", lambda *a, **k: fige):
            un = self._envoyer(self.ligne_a, "+15145550151", "Pareil")
            deux = self._envoyer(self.ligne_a, "+15145550151", "Pareil")
        self.assertEqual(un.date_sent_ms, deux.date_sent_ms, "témoin : même seconde")
        self.assertNotEqual(un, deux)
        self.assertEqual({un.delivery_state, deux.delivery_state}, {"sent"})
        self.assertEqual(len(self._entrants(self.ligne_c)), 2)

    def test_mms_les_pieces_suivent(self):
        media = [
            {"filename": "p.png", "content_type": "image/png", "data_b64": PNG_1PX}
        ]
        sortant = self._envoyer(self.ligne_a, "+15145550151", "Photo", media=media)
        self.assertEqual(self.envois, [])
        self.assertEqual(sortant.delivery_state, "sent")
        entrant = self._entrants(self.ligne_c)
        self.assertEqual(len(entrant), 1)
        self.assertTrue(entrant.is_mms)
        self.assertEqual(len(entrant.mms_part_ids), len(sortant.mms_part_ids))
        self.assertTrue(entrant.mms_part_ids, "témoin : le sortant a des pièces")
        self.assertNotEqual(entrant.mms_part_ids, sortant.mms_part_ids)

    def test_comme_un_vrai_recu_bus_et_non_lu(self):
        pousses = []
        Msg = type(self.Msg)
        vrai = Msg._notify_bus

        def note(self_, kind="new"):
            pousses.extend((m.id, kind) for m in self_)
            return vrai(self_, kind=kind)

        with patch.object(Msg, "_notify_bus", note):
            sortant = self._envoyer(self.ligne_a, "+15145550151", "Bonjour")
        entrant = self._entrants(self.ligne_c)
        self.assertCountEqual(pousses, [(sortant.id, "out"), (entrant.id, "new")])
        self.assertIn(self.carol, entrant._notify_users())
        self.assertNotIn(self.alice, entrant._notify_users())

    # ── Cas limites ────────────────────────────────────────────────

    def test_ligne_visee_inactive_part_par_voipms(self):
        """Archivée : plus une ligne de l'instance, même si le RPC le demande."""
        self._envoyer(self.ligne_a, "+15145550154", "Bonjour")
        self._envoyer(self.ligne_a, "+15145550154", "Encore", active_test=False)
        self.assertEqual([e[0] for e in self.envois], ["sms", "sms"])
        self.assertFalse(
            self.Msg.sudo().search(
                [("line_id", "=", self.ligne_inactive.id), ("direction", "=", "in")]
            )
        )

    def test_ligne_visee_sans_sms_echoue_sans_rien_envoyer(self):
        sortant = self._envoyer(self.ligne_a, "+15145550152", "Bonjour")
        self.assertEqual(self.envois, [], "ni VOIP.ms (il l'avalerait)")
        self.assertEqual(sortant.delivery_state, "failed")
        self.assertTrue(sortant.error)
        self.assertFalse(self._entrants(self.ligne_sans_sms))

    def test_ligne_visee_sans_mms_echoue_pour_un_mms_seulement(self):
        media = [
            {"filename": "p.png", "content_type": "image/png", "data_b64": PNG_1PX}
        ]
        mms = self._envoyer(self.ligne_a, "+15145550153", "Photo", media=media)
        self.assertEqual(mms.delivery_state, "failed")
        self.assertFalse(self._entrants(self.ligne_sans_mms))
        sms = self._envoyer(self.ligne_a, "+15145550153", "Texte")
        self.assertEqual(sms.delivery_state, "sent")
        self.assertEqual(len(self._entrants(self.ligne_sans_mms)), 1)
        self.assertEqual(self.envois, [])

    def test_ligne_de_depart_sans_sms_refuse_aussi_en_local(self):
        """La livraison locale ne contourne pas le réglage de la ligne de départ."""
        sortant = self._envoyer(self.ligne_sans_sms, "+15145550151", "Bonjour")
        self.assertEqual(sortant.delivery_state, "failed")
        self.assertFalse(self._entrants(self.ligne_c, de="+15145550152"))
        self.assertEqual(self.envois, [])

    def test_deux_refus_identiques_a_la_meme_seconde(self):
        """Un refus local porte aussi son identifiant : pas d'empreinte en double."""
        fige = datetime(2026, 12, 4, 20, 0, 1)  # noqa: DTZ001 (UTC naïf, comme Odoo)
        with patch.object(fields.Datetime, "now", lambda *a, **k: fige):
            un = self._envoyer(self.ligne_a, "+15145550152", "Pareil")
            deux = self._envoyer(self.ligne_a, "+15145550152", "Pareil")
        self.assertNotEqual(un, deux)
        self.assertEqual({un.delivery_state, deux.delivery_state}, {"failed"})
        self.assertFalse(self._entrants(self.ligne_sans_sms))

    def test_texto_a_sa_propre_ligne(self):
        sortant = self._envoyer(self.ligne_a, "+15145550150", "Note à moi")
        self.assertEqual(self.envois, [])
        self.assertEqual(sortant.delivery_state, "sent")
        entrant = self._entrants(self.ligne_a)
        self.assertEqual(len(entrant), 1)
        self.assertEqual(entrant.thread_id, sortant.thread_id, "un seul fil")
        self.assertFalse(entrant.is_read)

    def test_collegue_sur_la_ligne_d_autrui_des_deux_cotes(self):
        """Bob écrit depuis la ligne d'alice vers celle de carol."""
        sortant = self._envoyer(self.ligne_a, "+15145550151", "Bonjour", user=self.bob)
        self.assertEqual(sortant.sent_by_id, self.bob)
        self.assertEqual(sortant.thread_id.owner_id, self.alice)
        entrant = self._entrants(self.ligne_c)
        self.assertEqual(len(entrant), 1)
        self.env.invalidate_all()
        for lecteur in (self.bob, self.alice):
            Fil = self.Thread.with_user(lecteur)
            Msg = self.Msg.with_user(lecteur)
            self.assertFalse(Fil.search([("id", "=", entrant.thread_id.id)]))
            self.assertFalse(Msg.search([("id", "=", entrant.id)]))
        self.assertFalse(
            self.Thread.with_user(self.carol).search(
                [("id", "=", sortant.thread_id.id)]
            )
        )
        self.assertFalse(
            self.Msg.with_user(self.carol).search([("id", "=", sortant.id)])
        )
        # Témoin : chacune lit le sien.
        self.assertTrue(
            self.Msg.with_user(self.carol).search([("id", "=", entrant.id)])
        )
        self.assertTrue(self.Msg.with_user(self.bob).search([("id", "=", sortant.id)]))

    def test_echec_de_la_livraison_ne_laisse_pas_un_sent(self):
        """Une ingestion qui casse en SQL : rien d'entrant, sortant « failed »."""
        Msg = type(self.Msg)

        def casse(self_, **kw):
            self_.env.cr.execute("SELECT 1/0")

        with (
            patch.object(Msg, "_ingest_one", casse),
            mute_logger("odoo.sql_db", "odoo.addons.bf_sms_archive.models.sms_message"),
        ):
            sortant = self._envoyer(self.ligne_a, "+15145550151", "Bonjour")
        self.env.cr.execute("SELECT 1")  # la transaction reste utilisable
        self.assertEqual(sortant.delivery_state, "failed")
        self.assertEqual(sortant.error, "Local delivery failed.")
        self.assertFalse(self._entrants(self.ligne_c))
        self.assertEqual(self.envois, [])

    def test_le_sondeur_ne_dedouble_ni_ne_repare(self):
        sortant = self._envoyer(self.ligne_a, "+15145550151", "Bonjour")
        entrant = self._entrants(self.ligne_c)
        avant = self.Msg.sudo().search_count([])
        etats = (sortant.delivery_state, entrant.delivery_state)
        Voipms = type(self.env["sms.archive.voipms"])
        vus = []

        def config(self_):
            return {
                "enabled": True,
                "username": "x",
                "password": "x",
                "public_base_url": "",
            }

        def get_sms(self_, did=None, **kw):
            vus.append(did)
            return []  # VOIP.ms n'a jamais vu ces messages : il ne rend rien

        with (
            patch.object(Voipms, "_voipms_config", config),
            patch.object(Voipms, "_voipms_get_sms", get_sms),
        ):
            self.env["sms.archive.line"]._cron_poll_voipms()
        self.assertIn("5145550150", vus, "témoin : le sondeur a bien tourné")
        self.assertEqual(self.Msg.sudo().search_count([]), avant)
        self.assertEqual((sortant.delivery_state, entrant.delivery_state), etats)
        self.assertFalse(sortant.error)

    # ── Bornes des pièces d'un MMS livré en local ──

    def _piece(self, octets=None, data_b64=None):
        if data_b64 is None:
            data_b64 = base64.b64encode(octets).decode()
        return {"filename": "p.bin", "content_type": "application/octet-stream",
                "data_b64": data_b64}

    def _refus_sans_trace(self, media, phrase):
        """Refusé avant tout archivage : ni sortant, ni entrant, ni VOIP.ms."""
        avant = self.Msg.sudo().search_count([])
        with self.assertRaisesRegex(UserError, re.escape(phrase)):
            self._envoyer(self.ligne_a, "+15145550151", "Photo", media=media)
        self.assertEqual(self.Msg.sudo().search_count([]), avant)
        self.assertEqual(self.envois, [])
        self.assertFalse(self._entrants(self.ligne_c))

    def test_mms_local_piece_vide_refuse(self):
        self._refus_sans_trace([self._piece(data_b64="")], "Empty attachment.")
        self._refus_sans_trace([self._piece(data_b64="  ")], "Empty attachment.")

    def test_mms_local_piece_illisible_refuse(self):
        self._refus_sans_trace([self._piece(data_b64="pas du base64 !")],
                               "Unreadable attachment.")

    def test_mms_local_plus_de_trois_pieces_refuse(self):
        trois = [self._piece(PNG_1PX.encode())] * 3
        self._refus_sans_trace(trois + [self._piece(b"x")], "Maximum 3 attachments.")
        sortant = self._envoyer(self.ligne_a, "+15145550151", "Trois", media=trois)
        self.assertEqual(sortant.delivery_state, "sent", "témoin : trois passent")
        self.assertEqual(len(self._entrants(self.ligne_c).mms_part_ids), 3)

    def test_mms_local_piece_de_plus_de_1_mo_refuse(self):
        self._refus_sans_trace([self._piece(b"x" * 1_000_001)],
                               "Attachment too large (max 1 MB).")
        juste = self._envoyer(self.ligne_a, "+15145550151", "Juste",
                              media=[self._piece(b"x" * 1_000_000)])
        self.assertEqual(juste.delivery_state, "sent", "témoin : 1 Mo pile passe")

    def test_mms_local_plus_de_2_mo_en_tout_refuse(self):
        self._refus_sans_trace([self._piece(b"x" * 700_000)] * 3,
                               "Attachments too large (max 2 MB in total).")

    def test_destinataire_externe_bornes_inchangees(self):
        """Hors de l'instance, c'est VOIP.ms qui borne : rien de neuf ici."""
        media = [self._piece(PNG_1PX.encode())] * 4
        sortant = self._envoyer(self.ligne_a, "+15145550199", "Photo", media=media)
        self.assertEqual(sortant.delivery_state, "sent")
        self.assertEqual(self.envois, [("mms", "5145550150", "5145550199", "Photo", 3)])
        vide = self._envoyer(self.ligne_a, "+15145550199", "Vide",
                             media=[self._piece(data_b64="")])
        self.assertEqual(vide.delivery_state, "sent")

    # ── Un numéro, une ligne ───────────────────────────────────────

    def test_meme_numero_ecrit_autrement_refuse(self):
        Line = self.env["sms.archive.line"]
        for did in ("15145550151", "+1 (514) 555-0151", "15145550154"):
            with self.subTest(did=did), self.assertRaises(IntegrityError), \
                    mute_logger("odoo.sql_db"), self.cr.savepoint():
                Line.create({"label": "Doublon", "did": did,
                             "owner_id": self.alice.id})
        autre = Line.create({"label": "Autre", "did": "15145550155",
                             "owner_id": self.alice.id})
        self.assertEqual(autre.did_normalized, "+15145550155", "témoin : un neuf passe")

    def test_mms_local_deux_mo_pile_en_tout_passe(self):
        sortant = self._envoyer(self.ligne_a, "+15145550151", "Deux",
                                media=[self._piece(b"x" * 1_000_000)] * 2)
        self.assertEqual(sortant.delivery_state, "sent")

    def test_mms_local_forme_invalide_refusee(self):
        self._refus_sans_trace({"data_b64": PNG_1PX}, "Invalid attachments.")
        self._refus_sans_trace(["pas un dict"], "Invalid attachment.")
        self._refus_sans_trace([{"data_b64": 42}], "Invalid attachment.")

    def test_synchro_retrouve_la_ligne_ecrite_autrement(self):
        """getDIDsInfo rend 10 chiffres : une ligne saisie avec le 1, ou
        archivée, est la même ligne. Avant, la synchro la recréait."""
        Line = self.env["sms.archive.line"]
        avec_un = Line.create({"label": "Saisie avec le 1", "did": "15145550160",
                               "owner_id": self.alice.id, "voipms_subaccount": False})
        rendus = [{"did": "5145550160", "routing": "sub:a"},
                  {"did": "5145550154", "routing": "sub:b"},
                  {"did": "5145550161", "routing": "sub:c"}]
        Voipms = type(self.env["sms.archive.voipms"])
        with patch.object(Voipms, "_voipms_fetch_dids", lambda self_: rendus):
            Line.action_sync_lines()
        self.assertEqual(avec_un.voipms_subaccount, "sub:a")
        self.assertFalse(self.ligne_inactive.active, "une archivée le reste")
        self.assertEqual(
            Line.with_context(active_test=False).search_count(
                [("did_normalized", "in", ["+15145550160", "+15145550154"])]), 2)
        neuf = Line.search([("did", "=", "5145550161")])
        self.assertTrue(neuf, "témoin : un neuf naît")

    def test_did_sans_chiffre_ne_bute_pas_sur_l_unicite(self):
        Line = self.env["sms.archive.line"]
        a = Line.create({"label": "À confirmer 1", "did": "à confirmer",
                         "owner_id": self.alice.id})
        b = Line.create({"label": "À confirmer 2", "did": "inconnu",
                         "owner_id": self.alice.id})
        self.assertEqual((a.did_normalized, b.did_normalized), (False, False))
