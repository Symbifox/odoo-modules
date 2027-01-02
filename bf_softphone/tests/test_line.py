"""Ligne d'affaires : numéros bloqués, numéros masqués, heures
d'ouverture et annonce de fermeture, telles que le PBX les reçoit."""

import base64
import io
import time
import wave
from datetime import datetime
from unittest.mock import patch

import pytz

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, tagged

from odoo.addons.bf_softphone.models.phone_line import normalise_number

JETON = "jeton-essai-ligne-essai"
ROUTE = "/bf_softphone/pbx/v1/inbound"


def wav(hz=8000, canaux=1, octets=2, secondes=1):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(canaux)
        w.setsampwidth(octets)
        w.setframerate(hz)
        w.writeframes(b"\x00" * (hz * canaux * octets * secondes))
    return base64.b64encode(buf.getvalue())


@tagged("post_install", "-at_install")
class TestLigneAffaires(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("bf_softphone.pbx_wake_token", JETON)
        cls.societe = cls.env["res.company"].create({"name": "Ligne essai essai"})
        cls.autre = cls.env["res.company"].create({"name": "Autre essai essai"})
        groupes = [cls.env.ref("base.group_user").id,
                   cls.env.ref("bf_softphone.group_softphone_user").id]
        cls.u = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Poste ligne", "login": "ligne.essai@essai.invalid",
            "company_id": cls.societe.id, "company_ids": [(6, 0, [cls.societe.id])],
            "groups_id": [(6, 0, groupes)], "sip_extension": "7104"})
        cls.sans = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Sans tel", "login": "ligne.sans.essai@essai.invalid",
            "company_id": cls.societe.id, "company_ids": [(6, 0, [cls.societe.id])],
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])]})
        cls.cal = cls.env["resource.calendar"].create({
            "name": "Ligne essai", "tz": "America/Toronto", "company_id": cls.societe.id,
            "attendance_ids": [(5, 0, 0)] + [
                (0, 0, {"name": "j%d" % d, "dayofweek": str(d), "hour_from": 8,
                        "hour_to": 17, "day_period": "morning"}) for d in range(5)]})

    def setUp(self):
        super().setUp()
        # Le mode « ne pas déranger » est éteint pour ces essais, pont installé ou non.
        p = patch.object(type(self.env["res.users"]), "_softphone_dnd_active",
                         lambda self: False, create=False)
        p.start()
        self.addCleanup(p.stop)

    def demander(self, caller="5145550142", **data):
        d = {"token": JETON, "ext": "7104", "origin": "external", "caller": caller}
        d.update(data)
        r = self.url_open(ROUTE, data=d)
        return r.status_code, r.text

    @staticmethod
    def utc(y, m, d, h, mi=0):
        loc = pytz.timezone("America/Toronto").localize(datetime(y, m, d, h, mi))
        return loc.astimezone(pytz.utc).replace(tzinfo=None)

    # ----- numéros -----
    def test_normalisation(self):
        for brut in ("5145550142", "514-555-0142", "(514) 555-0142", "15145550142", "+1 514 555 0142"):
            self.assertEqual(normalise_number(brut), "+15145550142", brut)
        self.assertEqual(normalise_number("+44 20 7946 0000"), "+442079460000")
        self.assertEqual(normalise_number("+45 1234 5678 90"), "+451234567890", "pas de +1 devant un +")
        self.assertEqual(normalise_number("011 33 1 23 45 67 89"), "+33123456789")
        self.assertEqual(normalise_number("anonymous"), "")

    def test_jeton_et_formes(self):
        self.assertEqual(self.demander(token="faux"), (403, "ring"))
        self.assertEqual(self.demander(ext="7104'--"), (400, "ring"))
        self.assertEqual(self.demander(origin="mars"), (400, "ring"))
        self.assertEqual(self.demander(ext="7999"), (200, "ring"))

    # ----- blocage -----
    def test_numero_bloque_quelle_que_soit_l_ecriture(self):
        self.assertEqual(self.demander(), (200, "ring"))
        b = self.env["bf.softphone.blocked"].create({"number": "(514) 555-0142", "company_id": self.societe.id})
        self.assertEqual(b.number, "+15145550142")
        for brut in ("5145550142", "15145550142", "+15145550142"):
            self.assertEqual(self.demander(caller=brut), (200, "block"), brut)
        b.invalidate_recordset()
        self.assertEqual(b.hit_count, 3)
        self.assertTrue(b.last_hit)
        # Un collègue qui composerait d'un numéro bloqué (renvoi) sonne quand même.
        self.assertEqual(self.demander(origin="internal"), (200, "ring"))
        # Débloqué (archivé) : ça sonne.
        b.active = False
        self.assertEqual(self.demander(), (200, "ring"))

    def test_blocage_d_une_autre_societe_ne_joue_pas(self):
        self.env["bf.softphone.blocked"].create({"number": "5145550142", "company_id": self.autre.id})
        self.assertEqual(self.demander(), (200, "ring"))

    def test_societe_du_poste_pas_de_la_session(self):
        # L'usager travaille dans une autre société active : le blocage vise quand
        # même la société que le PBX consulte pour son poste.
        self.u.write({"company_ids": [(4, self.autre.id)]})
        tel = self.env["res.users"].with_user(self.u).with_company(self.autre)
        tel.softphone_block_number("5145550142")
        self.assertEqual(self.demander(), (200, "block"))

    def test_conge_global_d_une_autre_societe_ne_ferme_pas(self):
        s = self.societe
        s.softphone_hours_calendar_id = self.cal
        s.softphone_hours_mode = "auto"
        self.env["resource.calendar.leaves"].create({
            "name": "Fermeture d'ailleurs", "calendar_id": False, "resource_id": False,
            "company_id": self.autre.id, "time_type": "leave",
            "date_from": self.utc(2026, 12, 29, 0), "date_to": self.utc(2026, 12, 29, 23, 59)})
        self.assertFalse(s._softphone_is_closed(self.utc(2026, 12, 29, 10)))

    def test_pas_un_numero(self):
        with self.assertRaises(ValidationError):
            self.env["bf.softphone.blocked"].create({"number": "abc", "company_id": self.societe.id})

    def test_bloquer_depuis_le_telephone(self):
        tel = self.env["res.users"].with_user(self.u).with_company(self.societe)
        rid = tel.softphone_block_number("514-555-0142")
        self.assertEqual(self.demander(), (200, "block"))
        self.assertEqual(tel.softphone_block_number("+15145550142"), rid, "un seul blocage par numéro")
        self.assertTrue(tel.softphone_unblock_number("5145550142"))
        self.assertEqual(self.demander(), (200, "ring"))
        self.assertEqual(tel.softphone_block_number("5145550142"), rid, "le reblocage réactive la fiche")
        with self.assertRaises(AccessError):
            self.env["res.users"].with_user(self.sans).softphone_block_number("5145550142")
        # La liste se lit et se modifie par un membre du téléphone.
        self.assertEqual(self.env["bf.softphone.blocked"].with_user(self.u).search_count([("id", "=", rid)]), 1)

    def test_recents_marque_le_numero_bloque(self):
        Call = self.env["call.archive.call"].sudo()
        Call._ingest_one(phone_raw="5145550177", owner_id=self.u.id, call_type="missed",
                         date_ms=int(time.time() * 1000) - 1000, duration=0, batch_id="softphone")
        tel = self.env["res.users"].with_user(self.u).with_company(self.societe)
        tel.softphone_block_number("5145550177")
        rows = tel.softphone_recent_calls()
        r = next(r for r in rows if "5145550177" in r["number"])
        self.assertTrue(r["blocked"])

    # ----- numéros masqués -----
    def test_numeros_masques(self):
        for brut in ("", "anonymous", "Restricted"):
            self.assertEqual(self.demander(caller=brut), (200, "ring"), brut)
        self.societe.softphone_anonymous_action = "voicemail"
        self.assertEqual(self.demander(caller="anonymous"), (200, "voicemail"))
        self.societe.softphone_anonymous_action = "block"
        self.assertEqual(self.demander(caller=""), (200, "block"))
        self.assertEqual(self.demander(caller="anonymous", origin="internal"), (200, "ring"))

    # ----- heures -----
    def test_heures_calendrier(self):
        s = self.societe
        s.softphone_hours_calendar_id = self.cal
        s.softphone_hours_mode = "open"
        self.assertFalse(s._softphone_is_closed(self.utc(2026, 12, 29, 20)))
        s.softphone_hours_mode = "auto"
        self.assertFalse(s._softphone_is_closed(self.utc(2026, 12, 29, 10)))
        self.assertFalse(s._softphone_is_closed(self.utc(2026, 12, 29, 12, 30)), "pas de coupure le midi")
        self.assertTrue(s._softphone_is_closed(self.utc(2026, 12, 29, 17, 1)))
        self.assertTrue(s._softphone_is_closed(self.utc(2026, 12, 29, 7, 59)))
        self.assertTrue(s._softphone_is_closed(self.utc(2027, 1, 2, 10)), "samedi")
        # Jour férié du calendrier : fermé toute la journée.
        self.env["resource.calendar.leaves"].create({
            "name": "Férié", "calendar_id": self.cal.id, "resource_id": False, "time_type": "leave",
            "date_from": self.utc(2027, 1, 1, 0), "date_to": self.utc(2027, 1, 1, 23, 59)})
        self.assertTrue(s._softphone_is_closed(self.utc(2027, 1, 1, 10)))
        s.softphone_hours_mode = "closed"
        self.assertTrue(s._softphone_is_closed(self.utc(2026, 12, 29, 10)))

    def test_ferme_par_la_route_et_priorites(self):
        self.societe.softphone_hours_mode = "closed"
        self.assertEqual(self.demander(), (200, "closed"))
        self.assertEqual(self.demander(origin="internal"), (200, "ring"), "un collègue sonne toujours")
        self.env["bf.softphone.blocked"].create({"number": "5145550142", "company_id": self.societe.id})
        self.assertEqual(self.demander(), (200, "block"), "bloqué l'emporte sur fermé")
        with patch.object(type(self.env["res.users"]), "_softphone_dnd_active", lambda self: True):
            self.assertEqual(self.demander(caller="5145550199"), (200, "closed"), "fermé l'emporte sur ne pas déranger")
            self.societe.softphone_hours_mode = "open"
            self.assertEqual(self.demander(caller="5145550199"), (200, "voicemail"))

    def test_erreur_rend_ring(self):
        def casse(self, origin, caller):
            raise RuntimeError("boum")
        with patch.object(type(self.env["res.users"]), "_softphone_inbound_action", casse):
            self.assertEqual(self.demander(), (200, "ring"))

    # ----- annonce de fermeture -----
    def test_annonce_de_fermeture(self):
        r = self.url_open("/bf_softphone/pbx/v1/closed", data={"token": JETON, "ext": "7104"})
        self.assertEqual((r.status_code, r.text), (200, ""), "sans annonce : rien")
        for mauvais in (wav(hz=16000), wav(canaux=2), wav(secondes=91), base64.b64encode(b"pas un wav")):
            with self.assertRaises(ValidationError):
                self.societe.softphone_closed_greeting = mauvais
        self.societe.softphone_closed_greeting = wav()
        self.assertEqual(len(self.societe.softphone_closed_greeting_sha), 64)
        r = self.url_open("/bf_softphone/pbx/v1/closed", data={"token": JETON, "ext": "7104"})
        self.assertTrue(r.text.endswith(".wav"), r.text)
        self.assertEqual(self.url_open("/bf_softphone/pbx/v1/closed", data={"token": "x", "ext": "7104"}).status_code, 403)
        chemin = "/" + r.text.split("/", 3)[3]
        f = self.url_open(chemin)
        self.assertEqual(f.status_code, 200)
        self.assertEqual(f.content[:4], b"RIFF")
        faux = chemin[:-8] + "0000.wav"
        self.assertEqual(self.url_open(faux).status_code, 404)
        self.assertEqual(self.url_open("/bf_softphone/pbx/v1/closed/%d/%s.wav" % (self.autre.id, "0" * 32)).status_code, 404)
        self.societe.softphone_closed_greeting = False
        self.assertFalse(self.societe.softphone_closed_greeting_sha)

    # ----- musique d'attente -----
    def test_musique_d_attente(self):
        H = "/bf_softphone/pbx/v1/hold_music"
        r = self.url_open(H, data={"token": JETON, "ext": "7104"})
        self.assertEqual((r.status_code, r.text), (200, ""), "sans musique : rien, donc silence")
        for mauvais in (wav(hz=16000, secondes=6), wav(canaux=2, secondes=6), wav(secondes=4),
                        wav(secondes=301), base64.b64encode(b"pas un wav")):
            with self.assertRaises(ValidationError):
                self.societe.softphone_hold_music = mauvais
        self.societe.softphone_hold_music = wav(secondes=6)
        sha = self.societe.softphone_hold_music_sha
        self.assertEqual(len(sha), 64)
        # Des octets après le bloc « data » ne partent pas au PBX, et réécrire
        # le même son garde la même empreinte.
        self.societe.softphone_hold_music = base64.b64encode(base64.b64decode(wav(secondes=6)) + b"BRUIT" * 50)
        self.assertEqual(self.societe.softphone_hold_music_sha, sha)
        self.assertNotIn(b"BRUIT", base64.b64decode(self.societe.softphone_hold_music))
        self.assertFalse(self.societe.softphone_closed_greeting_sha, "chaque son a son empreinte")
        self.assertEqual(self.url_open(H, data={"token": "x", "ext": "7104"}).status_code, 403)
        self.assertEqual(self.url_open(H, data={"token": JETON, "ext": "abc"}).status_code, 400)
        r = self.url_open(H, data={"token": JETON, "ext": "7104"})
        empreinte, adresse = r.text.split(" ", 1)
        self.assertEqual(empreinte, sha, "le script de l'hôte compare l'empreinte avant de tirer")
        chemin = "/" + adresse.split("/", 3)[3]
        f = self.url_open(chemin)
        self.assertEqual((f.status_code, f.content[:4]), (200, b"RIFF"))
        self.assertEqual(self.url_open(chemin[:-8] + "0000.wav").status_code, 404)
        # Une signature de l'annonce de fermeture n'ouvre pas la musique (domaines séparés).
        self.societe.softphone_closed_greeting = wav()
        fermee = self.url_open("/bf_softphone/pbx/v1/closed", data={"token": JETON, "ext": "7104"}).text
        sig_fermee = fermee.rsplit("/", 1)[1]
        self.assertEqual(self.url_open("%s/%d/%s" % (H, self.societe.id, sig_fermee)).status_code, 404)
        self.societe.softphone_hold_music = False
        self.assertFalse(self.societe.softphone_hold_music_sha)
        self.assertEqual(self.url_open(H, data={"token": JETON, "ext": "7104"}).text, "")
