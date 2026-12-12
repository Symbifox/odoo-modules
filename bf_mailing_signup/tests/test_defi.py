# -*- coding: utf-8 -*-
"""Défi anti-robots par preuve de travail du formulaire d'infolettre."""

import hmac
import time
from hashlib import sha256
from unittest.mock import patch

from odoo.addons.base.models.ir_mail_server import IrMailServer
from odoo.tests import tagged
from odoo.tests.common import HttpCase
from odoo.tools import mute_logger

from ..controllers import main as ctl

LOGGER = "odoo.addons.bf_mailing_signup.controllers.main"


@tagged("post_install", "-at_install")
class TestDefi(HttpCase):

    def setUp(self):
        super().setUp()
        ctl._bucket_data.clear()
        self.envois = []
        correctif = patch.object(
            IrMailServer, "send_email",
            lambda serveur, message, *a, **kw: self.envois.append(message) or "essai")
        correctif.start()
        self.addCleanup(correctif.stop)
        icp = self.env["ir.config_parameter"].sudo()
        liste = self.env["mailing.list"].create({"name": "Essai défi"})
        icp.set_param(ctl.ICP_LIST, str(liste.id))
        icp.set_param(ctl.ICP_BASE_URL, "https://site.example")
        # Petit espace de recherche : l'essai résout le défi en quelques millisecondes.
        icp.set_param(ctl.ICP_DEFI_MAX, "2000")
        icp.set_param(ctl.ICP_NOTIFY, "")
        # Même raison que test_signup : sans domaine d'alias, rien ne part.
        domaine = self.env["mail.alias.domain"].search([], limit=1)
        if not domaine:
            domaine = self.env["mail.alias.domain"].create({
                "name": "example.com", "bounce_alias": "bounce",
                "catchall_alias": "catchall", "default_from": "notifications"})
        self.env.company.alias_domain_id = domaine
        self.adresse = "defi@example.com"

    # ------------------------------------------------------------ outils

    def _defi(self):
        r = self.url_open("/infolettre/defi")
        self.assertEqual(r.status_code, 200)
        return r, r.json()

    def _resoudre(self, d):
        for n in range(d["maxnumber"] + 1):
            if sha256(f"{d['salt']}{n}".encode()).hexdigest() == d["challenge"]:
                return n
        self.fail("défi insoluble")

    def _champs(self, d=None, **surcharges):
        d = d or self._defi()[1]
        champs = {"courriel": self.adresse, "lang": "fr",
                  "defi_sel": d["salt"], "defi_signature": d["signature"],
                  "defi_defi": d["challenge"], "defi_nombre": str(self._resoudre(d))}
        champs.update(surcharges)
        return {k: v for k, v in champs.items() if v is not None}

    def _poster(self, champs):
        return self.url_open("/infolettre", data=champs, allow_redirects=False)

    def _confirmations(self):
        return [m for m in self.envois if self.adresse in str(m.get("To"))]

    def _refus_silencieux(self, champs):
        with self.assertLogs(LOGGER, level="WARNING") as journal:
            r = self._poster(champs)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["Location"].endswith("/infolettre-merci.html"))
        self.assertFalse(self._confirmations(), "aucun courriel ne doit partir")
        # Le journal ne nomme pas l'adresse.
        self.assertNotIn(self.adresse, "\n".join(journal.output))

    # ------------------------------------------------------------ GET

    def test_get_bien_forme(self):
        r, d = self._defi()
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        self.assertEqual(set(d), {"algorithm", "challenge", "salt", "signature", "maxnumber"})
        self.assertEqual(d["algorithm"], "SHA-256")
        self.assertEqual(d["maxnumber"], 2000)
        self.assertRegex(d["salt"], r"^[0-9a-f]{32}\?expires=[0-9]+$")
        expire = int(d["salt"].split("=", 1)[1])
        self.assertTrue(time.time() < expire <= time.time() + ctl._DEFI_DUREE + 5)
        self.assertRegex(d["challenge"], r"^[0-9a-f]{64}$")
        self.assertEqual(d["signature"], ctl._signer_defi(self.env, d["challenge"]))
        self._resoudre(d)

    def test_get_borne_par_ip(self):
        for _i in range(ctl._DEFI_SEAU_MAX):
            self.assertEqual(self.url_open("/infolettre/defi").status_code, 200)
        with mute_logger(LOGGER):
            r = self.url_open("/infolettre/defi")
        self.assertEqual(r.status_code, 429)

    # ------------------------------------------------------------ POST

    def test_defi_valide_accepte(self):
        # Compté par écart : la base d'essai peut déjà porter des défis consommés.
        Defi = self.env["bf.mailing.signup.defi"]
        avant = Defi.search_count([])
        r = self._poster(self._champs())
        self.assertEqual(r.status_code, 303)
        self.assertEqual(len(self._confirmations()), 1)
        self.assertEqual(Defi.search_count([]), avant + 1)

    def test_rejoue_refuse(self):
        champs = self._champs()
        self._poster(champs)
        self.assertEqual(len(self._confirmations()), 1)
        self.envois.clear()
        self._refus_silencieux(dict(champs, courriel="autre@example.com"))
        self.assertFalse(self.envois)

    def test_expire_refuse(self):
        # Un défi en tout point valide (signé par nous, résolu), mais échu.
        sel = f"{'c' * 32}?expires={int(time.time()) - 1}"
        defi = sha256(f"{sel}42".encode()).hexdigest()
        self._refus_silencieux({"courriel": self.adresse, "defi_sel": sel,
                                "defi_defi": defi, "defi_nombre": "42",
                                "defi_signature": ctl._signer_defi(self.env, defi)})

    def test_signature_falsifiee_refusee(self):
        d = self._defi()[1]
        fausse = ("0" if d["signature"][0] != "0" else "1") + d["signature"][1:]
        self._refus_silencieux(self._champs(d, defi_signature=fausse))

    def test_defi_fabrique_refuse(self):
        # Un défi forgé par le robot (sel et nombre à lui) sans notre signature.
        sel = f"{'a' * 32}?expires={int(time.time()) + 300}"
        defi = sha256(f"{sel}7".encode()).hexdigest()
        self._refus_silencieux({"courriel": self.adresse, "defi_sel": sel,
                                "defi_defi": defi, "defi_nombre": "7",
                                "defi_signature": "f" * 64})

    def test_nombre_faux_refuse(self):
        d = self._defi()[1]
        n = self._resoudre(d)
        self._refus_silencieux(self._champs(d, defi_nombre=str(n + 1)))

    def test_champs_absents_refuses(self):
        d = self._defi()[1]
        for champ in ("defi_sel", "defi_signature", "defi_defi", "defi_nombre"):
            ctl._bucket_data.clear()
            self._refus_silencieux(self._champs(d, **{champ: None}))
        ctl._bucket_data.clear()
        self._refus_silencieux({"courriel": self.adresse, "lang": "fr"})

    def test_valeurs_non_ascii_refusees(self):
        d = self._defi()[1]
        self._refus_silencieux(self._champs(d, defi_signature="é" * 64))

    def _ecritures(self):
        """Lignes insérées, modifiées ou effacées dans la transaction courante.

        Le serveur d'essai partage le curseur de l'essai : ce que la requête écrit
        (même dans un point de reprise annulé) se compte ici.
        """
        self.env.flush_all()
        self.env.cr.execute("""SELECT COALESCE(SUM(n_tup_ins + n_tup_upd + n_tup_del), 0)
                                 FROM pg_stat_xact_all_tables""")
        return self.env.cr.fetchone()[0]

    def _signe(self, sel, nombre, base=None):
        """Défi résolu et signé comme le ferait le serveur de la base `base`."""
        defi = sha256(f"{sel}{nombre}".encode()).hexdigest()
        base = base or self.env.cr.dbname
        signature = hmac.new(ctl._secret(self.env),
                             f"bf_mailing_signup:defi:{base}:{defi}".encode(),
                             sha256).hexdigest()
        return {"courriel": self.adresse, "defi_sel": sel, "defi_defi": defi,
                "defi_nombre": str(nombre), "defi_signature": signature}

    def test_signature_porte_la_base(self):
        # Contrôle de l'outil : signé pour notre base, le défi passe.
        sel = f"{'d' * 32}?expires={int(time.time()) + 300}"
        self.assertTrue(ctl._defi_valide(self.env, self._signe(sel, 5)))

    def test_autre_base_refusee(self):
        # Même secret, défi résolu, mais signé par le serveur d'une autre base.
        sel = f"{'d' * 32}?expires={int(time.time()) + 300}"
        self._refus_silencieux(self._signe(sel, 5, base=self.env.cr.dbname + "_copie"))

    def test_echeance_trop_lointaine_refusee(self):
        # Signé par nous et résolu, mais l'échéance dépasse la durée d'un défi.
        sel = f"{'e' * 32}?expires={int(time.time()) + ctl._DEFI_DUREE + 3600}"
        self._refus_silencieux(self._signe(sel, 9))

    def test_chiffres_non_ascii_refuses(self):
        # « ١٢٣ » passe isdigit() et int() : les filtres doivent exiger l'ASCII.
        d = self._defi()[1]
        self._refus_silencieux(self._champs(d, defi_nombre="١٢٣"))
        ctl._bucket_data.clear()
        prefixe, expire = d["salt"].split("?expires=")
        arabe = expire.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
        self._refus_silencieux(self._champs(d, defi_sel=f"{prefixe}?expires={arabe}"))
        ctl._bucket_data.clear()
        sel = f"{'١' * 32}?expires={int(time.time()) + 300}"
        self._refus_silencieux(self._signe(sel, 3))

    def test_get_n_ecrit_rien_ni_temoin(self):
        avant = self._ecritures()
        r, _d = self._defi()
        self.assertEqual(self._ecritures(), avant, "le GET du défi ne doit rien écrire")
        self.assertNotIn("Set-Cookie", r.headers)
        self.assertFalse(self.opener.cookies.get("session_id"))

    def test_post_sans_temoin(self):
        r = self._poster(self._champs())
        self.assertEqual(r.status_code, 303)
        self.assertEqual(len(self._confirmations()), 1)
        self.assertNotIn("Set-Cookie", r.headers)
        # Refus aussi : même réponse, toujours sans témoin.
        ctl._bucket_data.clear()
        with mute_logger(LOGGER):
            r = self._poster({"courriel": "autre@example.com", "lang": "fr"})
        self.assertEqual(r.status_code, 303)
        self.assertNotIn("Set-Cookie", r.headers)

    def test_elagage(self):
        Defi = self.env["bf.mailing.signup.defi"]
        maintenant = Defi.create({"signature": "a" * 64, "expires": "2020-01-01 00:00:00"})
        frais = Defi.create({"signature": "b" * 64, "expires": "2999-01-01 00:00:00"})
        self.env["bf.mailing.signup.tracking"]._cron_purger()
        self.assertFalse(maintenant.exists())
        self.assertTrue(frais.exists())
