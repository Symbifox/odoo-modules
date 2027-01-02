"""Messagerie vocale dans Odoo.

Ce que ces essais prouvent :

* l'annonce n'est acceptée que dans le format que le PBX joue tel quel
  (WAV mono 8 kHz 16 bits, 1 à 60 s), et seulement pour soi-même ;
* le PBX obtient l'adresse de l'annonce avec le jeton, et cette adresse ne
  sert QUE cette annonce : signature fausse ou annonce remplacée = 404 ;
* un message poussé par le PBX est rangé sous l'usager du poste, une seule
  fois, rattaché au contact ; repoussé depuis « Old », il passe à écouté ;
* écouter ou retirer demande au PBX de déplacer ou d'effacer sa copie, et un
  refus du PBX reste écrit sur la fiche au lieu de se perdre ;
* un usager ne voit ni ne touche les messages d'un autre.

Aucun PBX n'est joint : les actions AMI sont remplacées par des espions.
Tous les numéros sont fictifs (555-01xx).
"""

import base64
import io
import struct
import wave
from unittest.mock import patch
from urllib.parse import urlparse

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, tagged

from ..models.voicemail import check_greeting_wav, parse_callerid

JETON = "jeton-essai-essai"


def wav_bytes(seconds=2.0, rate=8000, channels=1, width=2):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        frames = int(seconds * rate)
        w.writeframes(struct.pack("<h", 1000) * frames * channels if width == 2
                      else b"\x80" * frames * channels)
    return buf.getvalue()


def b64(data):
    return base64.b64encode(data).decode()


class _Base:

    @classmethod
    def _usagers(cls):
        groupe = cls.env.ref("bf_softphone.group_softphone_user")
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.alice = Users.create({
            "name": "Alice Essai", "login": "aliceessai", "password": "aliceessai",
            "email": "alice@example.com",
            "groups_id": [(4, groupe.id), (4, cls.env.ref("base.group_user").id)],
        })
        cls.alice.sudo().write({"sip_extension": "7101"})
        cls.bob = Users.create({
            "name": "Bob Essai", "login": "bobessai", "email": "bob@example.com",
            "groups_id": [(4, groupe.id), (4, cls.env.ref("base.group_user").id)],
        })
        cls.bob.sudo().write({"sip_extension": "7102"})
        cls.sans_groupe = Users.create({
            "name": "Sans Groupe", "login": "nogroupessai",
            "groups_id": [(4, cls.env.ref("base.group_user").id)],
        })
        cls.contact = cls.env["res.partner"].create(
            {"name": "Client Fictif", "mobile": "5145550123"})
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_softphone.pbx_wake_token", JETON)

    def _message(self, mailbox="7101", msg_id="1766000000-00000001", folder="INBOX",
                 callerid='"Client" <5145550123>'):
        return self.env["bf.softphone.voicemail"].sudo()._pbx_ingest(
            mailbox=mailbox, msg_id=msg_id, origtime=1766000000, callerid=callerid,
            duration=12, folder=folder, audio=base64.b64encode(wav_bytes(1)))


@tagged("post_install", "-at_install")
class TestVoicemailModele(_Base, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._usagers()

    # ── callerid ──────────────────────────────────────────────────────
    def test_callerid(self):
        self.assertEqual(parse_callerid('"Client" <5145550123>'), ("Client", "5145550123"))
        self.assertEqual(parse_callerid("<5145550123>"), ("", "5145550123"))
        self.assertEqual(parse_callerid("5145550123"), ("", "5145550123"))
        self.assertEqual(parse_callerid('"Unknown" <Unknown>'), ("Unknown", ""))
        self.assertEqual(parse_callerid(""), ("", ""))

    # ── format de l'annonce ───────────────────────────────────────────
    def test_annonce_format_accepte(self):
        self.assertAlmostEqual(check_greeting_wav(self.env, wav_bytes(2)), 2.0, places=2)

    def test_annonce_formats_refuses(self):
        for data in (wav_bytes(2, rate=16000), wav_bytes(2, channels=2),
                     wav_bytes(2, width=1), wav_bytes(0.5), wav_bytes(61),
                     b"pas un wav", b""):
            with self.assertRaises(UserError):
                check_greeting_wav(self.env, data)

    def test_annonce_posee_par_soi(self):
        r = self.env["res.users"].with_user(self.alice).softphone_set_greeting(b64(wav_bytes(3)))
        self.assertTrue(r["ok"])
        self.assertTrue(self.alice.sudo().softphone_greeting_sha)
        self.assertFalse(self.bob.sudo().softphone_greeting_sha)
        etat = self.env["res.users"].with_user(self.alice).softphone_voicemail_state()
        self.assertTrue(etat["has_greeting"])
        self.env["res.users"].with_user(self.alice).softphone_clear_greeting()
        self.assertFalse(self.alice.sudo().softphone_greeting_sha)

    def test_annonce_sans_charge_cachee(self):
        """``wave`` s'arrête au bloc data : ce qui suit ne doit être ni gardé ni
        servi en public."""
        son = wav_bytes(3)
        self.env["res.users"].with_user(self.alice).softphone_set_greeting(
            b64(son + b"<html>charge</html>" * 5000))
        garde = base64.b64decode(self.alice.sudo().softphone_greeting)
        self.assertEqual(garde, son)

    def test_annonce_refusee_hors_groupe(self):
        with self.assertRaises(AccessError):
            self.env["res.users"].with_user(self.sans_groupe).softphone_set_greeting(
                b64(wav_bytes(3)))

    def test_annonce_illisible_par_un_autre(self):
        """Le champ est réservé au gestionnaire : un usager ne lit pas l'annonce
        d'un autre par /web/content ni par read()."""
        self.env["res.users"].with_user(self.alice).softphone_set_greeting(b64(wav_bytes(3)))
        with self.assertRaises(AccessError):
            self.alice.with_user(self.bob).read(["softphone_greeting"])

    # ── arrivée d'un message ──────────────────────────────────────────
    def test_message_range_sous_l_usager_du_poste(self):
        rec, cree = self._message()
        self.assertTrue(cree)
        self.assertEqual(rec.user_id, self.alice)
        self.assertEqual(rec.caller_number, "5145550123")
        self.assertEqual(rec.partner_id, self.contact)
        self.assertFalse(rec.heard)
        self.assertEqual(rec.pbx_folder, "INBOX")
        self.assertEqual(rec.date.year, 2025)
        etat = self.env["res.users"].with_user(self.alice).softphone_voicemail_state()
        self.assertEqual(etat["unheard"], 1)

    def test_message_sans_usager_refuse(self):
        """Une boîte qu'aucun usager actif ne porte : refus, le message reste au
        PBX (le script de l'hôte prévient)."""
        with self.assertRaises(UserError):
            self._message(mailbox="7199")
        with self.assertRaises(UserError):
            self._message(mailbox="\u0667\u0661\u0660\u0661")

    def test_duree_mal_formee(self):
        Vm = self.env["bf.softphone.voicemail"].sudo()
        for brut, attendu in (("1.5", 1), ("99999999999", 86400), ("abc", 0), ("-4", 0)):
            rec, _cree = Vm._pbx_ingest(
                mailbox="7101", msg_id="duree-%s" % abs(hash(brut)), origtime=1766000000,
                callerid="<5145550123>", duration=brut, folder="INBOX",
                audio=base64.b64encode(wav_bytes(1)))
            self.assertEqual(rec.duration, attendu, brut)

    def test_message_une_seule_fois(self):
        rec, _cree = self._message()
        rec2, cree2 = self._message()
        self.assertFalse(cree2)
        self.assertEqual(rec, rec2)
        self.assertEqual(self.env["bf.softphone.voicemail"].sudo().search_count(
            [("msg_id", "=", rec.msg_id)]), 1)

    def test_message_ecoute_au_97_passe_a_ecoute(self):
        rec, _cree = self._message()
        self._message(folder="Old")
        self.assertTrue(rec.heard)
        self.assertEqual(rec.pbx_folder, "Old")

    def test_message_refuse_sans_wav(self):
        with self.assertRaises(UserError):
            self.env["bf.softphone.voicemail"].sudo()._pbx_ingest(
                mailbox="7101", msg_id="x1", origtime=1766000000,
                audio=base64.b64encode(b"ID3 pas un wav du tout"))
        with self.assertRaises(UserError):
            self.env["bf.softphone.voicemail"].sudo()._pbx_ingest(
                mailbox="7101", msg_id="../x", origtime=1766000000,
                audio=base64.b64encode(wav_bytes(1)))

    def test_message_avise_le_navigateur(self):
        with patch.object(type(self.env["bus.bus"]), "_sendone") as espion:
            self._message()
        canaux = [c.args[1] for c in espion.call_args_list]
        self.assertIn("bf_softphone/voicemail", canaux)
        self.assertEqual(espion.call_args_list[-1].args[2], {"unheard": 1})

    # ── gestes de l'usager ────────────────────────────────────────────
    def test_ecouter_deplace_la_copie_du_pbx(self):
        rec, _cree = self._message()
        Ami = type(self.env["bf.softphone.ami"])
        with patch.object(Ami, "voicemail_move", return_value=(True, "")) as espion:
            self.env["res.users"].with_user(self.alice).softphone_voicemail_mark_heard(rec.id)
        espion.assert_called_once()
        self.assertEqual(espion.call_args.kwargs["to_folder"], "Old")
        self.assertEqual(espion.call_args.kwargs["msg_id"], rec.msg_id)
        self.assertTrue(rec.heard)
        self.assertEqual(rec.pbx_folder, "Old")
        self.assertFalse(rec.pbx_sync_error)

    def test_refus_du_pbx_reste_ecrit(self):
        rec, _cree = self._message()
        Ami = type(self.env["bf.softphone.ami"])
        with patch.object(Ami, "voicemail_move", return_value=(False, "Permission denied")):
            self.env["res.users"].with_user(self.alice).softphone_voicemail_mark_heard(rec.id)
        self.assertTrue(rec.heard, "l'écoute compte même si le PBX refuse")
        self.assertEqual(rec.pbx_folder, "INBOX")
        self.assertEqual(rec.pbx_sync_error, "Permission denied")

    def test_retirer_efface_sur_le_pbx_et_archive(self):
        rec, _cree = self._message()
        Ami = type(self.env["bf.softphone.ami"])
        with patch.object(Ami, "voicemail_remove", return_value=(True, "")) as espion:
            self.env["res.users"].with_user(self.alice).softphone_voicemail_discard(rec.id)
        espion.assert_called_once()
        self.assertFalse(rec.active)
        self.assertFalse(rec.pbx_folder)
        etat = self.env["res.users"].with_user(self.alice).softphone_voicemail_state()
        self.assertEqual(etat["unheard"], 0)

    def test_cloison_entre_usagers(self):
        rec, _cree = self._message()
        Vm = self.env["bf.softphone.voicemail"]
        self.assertFalse(Vm.with_user(self.bob).search([("id", "=", rec.id)]))
        self.assertEqual(Vm.with_user(self.alice).search([("id", "=", rec.id)]), rec)
        # Refus NEUTRE (« message inconnu ») : une erreur d'accès dirait à Bob
        # que le numéro existe chez quelqu'un d'autre.
        for geste in ("softphone_voicemail_mark_heard", "softphone_voicemail_discard"):
            with self.assertRaises(UserError) as refus:
                getattr(self.env["res.users"].with_user(self.bob), geste)(rec.id)
            self.assertNotIsInstance(refus.exception, AccessError, geste)
        with self.assertRaises(AccessError):
            rec.with_user(self.bob).action_mark_heard()
        self.assertFalse(rec.heard)
        self.assertEqual(self.env["res.users"].with_user(self.bob).softphone_voicemail_list(), [])


@tagged("post_install", "-at_install")
class TestVoicemailRoutes(_Base, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._usagers()

    def _chemin(self, url):
        return urlparse(url).path

    def test_adresse_de_l_annonce(self):
        base = "/bf_softphone/pbx/v1/greeting"
        r = self.url_open(base, data={"token": "faux", "ext": "7101"})
        self.assertEqual(r.status_code, 403)
        r = self.url_open(base, data={"token": JETON, "ext": "7101"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.text, "", "sans annonce, le PBX joue la sienne")

        son = wav_bytes(2)
        self.env["res.users"].with_user(self.alice).softphone_set_greeting(b64(son))
        r = self.url_open(base, data={"token": JETON, "ext": "7101"})
        self.assertTrue(r.text.startswith("http"))
        self.assertTrue(r.text.endswith(".wav"))
        chemin = self._chemin(r.text)
        fichier = self.url_open(chemin)
        self.assertEqual(fichier.status_code, 200)
        self.assertEqual(fichier.content, son)
        self.assertEqual(fichier.headers["Content-Type"], "audio/wav")

        faux = chemin[:-8] + "0000.wav"
        self.assertEqual(self.url_open(faux).status_code, 404)
        # Signature non ASCII : 404 comme les autres, pas 500 (oracle des postes).
        self.assertEqual(self.url_open(chemin.rsplit("/", 1)[0] + "/%C3%A9.wav").status_code, 404)
        # Une nouvelle annonce change d'adresse : l'ancienne ne sert plus rien.
        self.env["res.users"].with_user(self.alice).softphone_set_greeting(b64(wav_bytes(3)))
        self.assertEqual(self.url_open(chemin).status_code, 404)
        # Le poste d'un autre n'a pas d'annonce.
        r = self.url_open(base, data={"token": JETON, "ext": "7102"})
        self.assertEqual(r.text, "")

    def test_reception_d_un_message(self):
        route = "/bf_softphone/pbx/v1/voicemail"
        champs = {"token": JETON, "mailbox": "7101", "msg_id": "1766000000-00000009",
                  "origtime": "1766000000", "callerid": '"Client" <5145550123>',
                  "duration": "8", "folder": "INBOX"}
        fichiers = {"audio": ("msg0000.wav", wav_bytes(1), "audio/wav")}
        r = self.url_open(route, data=dict(champs, token="faux"), files=fichiers)
        self.assertEqual(r.status_code, 403)
        r = self.url_open(route, data=champs, files=fichiers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["created"])
        r = self.url_open(route, data=champs, files=fichiers)
        self.assertFalse(r.json()["created"])
        rec = self.env["bf.softphone.voicemail"].sudo().search(
            [("msg_id", "=", "1766000000-00000009")])
        self.assertEqual(rec.user_id, self.alice)
        r = self.url_open(route, data=dict(champs, msg_id="autre"),
                          files={"audio": ("x.mp3", b"ID3 pas un wav", "audio/mpeg")})
        self.assertEqual(r.status_code, 400)

    def test_ecoute_de_sa_propre_annonce(self):
        son = wav_bytes(2)
        self.env["res.users"].with_user(self.alice).softphone_set_greeting(b64(son))
        self.authenticate("aliceessai", "aliceessai")
        r = self.url_open("/bf_softphone/greeting/me")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, son)
