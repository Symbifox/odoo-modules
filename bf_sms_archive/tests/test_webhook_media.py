"""Le webhook VOIP.ms (18.0.5.30.0).

Trois choses. Un jeton de gabarit non
remplacé (« media={MEDIA} », dans les rejeux en lot de VOIP.ms) n'est pas un
média. La poussée vers les appareils ne retient plus la réponse du webhook :
elle part après le commit, dans un fil à elle, et le bus reste immédiat. Les
messages déjà entrés comme de faux MMS sont réparés, au motif exact.
Transports simulés, aucun envoi réel, numéros fictifs (555-01xx).
"""

import contextlib
import threading
import time
import uuid
from unittest.mock import patch

import pywebpush

from odoo import sql_db
from odoo.modules.registry import DummyRLock, Registry
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.bf_sms_archive.controllers import voipms_webhook
from odoo.addons.bf_sms_archive.models import push_transport, sms_message

PNG_1PX = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA"
    "60e6kgAAAABJRU5ErkJggg=="
)
GROUPES = "base.group_user,bf_sms_archive.group_sms_user"
JOURNAL_WEBHOOK = "odoo.addons.bf_sms_archive.controllers.voipms_webhook"


def _piece_png(url, idx):
    return {"content_type": "image/png", "filename": "a.png", "data_b64": PNG_1PX}


@tagged("bf_sms_archive", "sms_webhook", "post_install", "-at_install")
class TestJetonDeGabarit(TransactionCase):
    def test_jeton_non_remplace_aucun_media(self):
        self.assertEqual(voipms_webhook._fetch_media("{MEDIA}"), [])
        self.assertEqual(voipms_webhook._fetch_media(" {MEDIA} , {MEDIA_2} "), [])
        self.assertEqual(voipms_webhook._fetch_media(""), [])

    @mute_logger(JOURNAL_WEBHOOK)
    def test_autre_valeur_gardee_en_clair(self):
        """Voulu : une adresse refusée ou une valeur inconnue reste lisible."""
        for valeur in ("http://127.0.0.1/a.png", "{media}", "MEDIA", "abc123"):
            parts = voipms_webhook._fetch_media(valeur)
            self.assertEqual(len(parts), 1, valeur)
            self.assertEqual(parts[0]["content_type"], "text/plain")
            self.assertEqual(parts[0]["text"], valeur)

    def test_vrai_media_a_cote_d_un_jeton(self):
        with (
            patch.object(voipms_webhook, "_safe_media_url", return_value=True),
            patch.object(voipms_webhook, "_download_media", _piece_png),
        ):
            parts = voipms_webhook._fetch_media("{MEDIA} https://exemple.invalid/a.png")
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["content_type"], "image/png")


@tagged("bf_sms_archive", "sms_webhook", "post_install", "-at_install")
class TestWebhookRejeu(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, login="alice_wh", groups=GROUPES)
        cls.ligne = cls.env["sms.archive.line"].create(
            {
                "label": "Ligne fictive",
                "did": "5145550160",
                "owner_id": cls.alice.id,
                "webhook_token": "jeton-fictif-wh",
            }
        )

    def _rappel(self, ident, media, corps="Bonjour"):
        url = (
            "/bf_sms_archive/api/voipms/sms?token=jeton-fictif-wh"
            f"&to=5145550160&from=5145550161&message={corps}&id={ident}"
            f"&date=2026-12-04%2020:00:00&media={media}"
        )
        debut = time.monotonic()
        reponse = self.url_open(url, timeout=30)
        duree = time.monotonic() - debut
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse.text, "ok")
        message = (
            self.env["sms.archive.message"]
            .sudo()
            .search([("voipms_id", "=", str(ident))])
        )
        self.assertEqual(len(message), 1, "témoin : le message est entré")
        return message, duree

    def test_rejeu_avec_media_non_remplace_est_un_sms(self):
        message, _duree = self._rappel(77000001, "%7BMEDIA%7D")
        self.assertFalse(message.is_mms)
        self.assertFalse(message.mms_part_ids)
        self.assertEqual(message.body, "Bonjour")

    def test_vrai_media_est_un_mms(self):
        with (
            patch.object(voipms_webhook, "_safe_media_url", return_value=True),
            patch.object(voipms_webhook, "_download_media", _piece_png),
        ):
            message, _duree = self._rappel(77000002, "https://exemple.invalid/a.png")
        self.assertTrue(message.is_mms)
        self.assertEqual(len(message.mms_part_ids), 1)

    def test_ok_sans_attendre_un_transport_lent(self):
        """VOIP.ms coupe à 5 s. Le transport simulé en prend 6 s'il est attendu."""
        Msg = type(self.env["sms.archive.message"])
        appels = []
        verrou = threading.Event()

        def lent(self_):
            appels.append(self_.ids)
            verrou.wait(6)

        with (
            patch.object(Msg, "_push_now", lent),
            patch.object(Msg, "_push_deferred", lambda self_: True),
        ):
            _message, duree = self._rappel(77000003, "")
        self.assertLess(duree, 5, "la réponse n'attend pas la poussée")
        self.assertEqual(appels, [], "rien n'est poussé dans la requête")
        # Témoin : le même transport simulé EST sur le chemin quand la poussée
        # reste dans la requête (ce que fait le curseur d'essai par défaut).
        verrou.set()
        with patch.object(Msg, "_push_now", lent):
            message, _duree = self._rappel(77000004, "", corps="Encore")
        self.assertEqual(appels, [message.ids])


@tagged("bf_sms_archive", "sms_webhook", "post_install", "-at_install")
class TestPousseeDifferee(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, login="alice_whb", groups=GROUPES)
        cls.ligne = cls.env["sms.archive.line"].create(
            {"label": "Ligne fictive", "did": "5145550162", "owner_id": cls.alice.id}
        )
        cls.Msg = cls.env["sms.archive.message"]

    def _entrant(self, ident, direction="in"):
        message, cree = self.Msg.sudo()._ingest_one(
            phone_raw="+15145550163",
            owner_id=self.alice.id,
            direction=direction,
            body=f"Bonjour {ident}",
            date_ms=1796414400000 + ident,
            voipms_id=str(ident),
            line_id=self.ligne.id,
            is_read=False,
        )
        self.assertTrue(cree)
        return message

    def test_bus_immediat_et_poussee_inscrite_une_seule_fois(self):
        un, deux = self._entrant(78000001), self._entrant(78000002)
        Msg = type(self.Msg)
        Bus = type(self.env["bus.bus"])
        bus, pousses, fils = [], [], []
        with (
            patch.object(Msg, "_push_deferred", lambda self_: True),
            patch.object(Msg, "_push_now", lambda self_: pousses.append(self_.ids)),
            patch.object(Bus, "_sendone", lambda self_, *a, **k: bus.append(a[1])),
            patch.object(
                sms_message,
                "_start_push_thread",
                lambda dbname, ids: fils.append((dbname, list(ids))),
            ),
        ):
            # Un seul _notify_bus par message, comme le webhook : un module qui
            # s'y greffe (une veille côté serveur) refuse le même entrant deux fois. Le
            # doublon s'éprouve donc sur l'inscription elle-même.
            un._notify_bus(kind="new")
            un._push_later()
            deux._notify_bus(kind="new")
            self.assertEqual(bus, ["sms.archive/new"] * 2, "le bus n'attend pas")
            self.assertEqual(pousses, [], "rien n'est poussé dans la requête")
            self.assertEqual(fils, [], "rien ne part avant le commit")
            self.env.cr.postcommit.run()  # ce que fait le commit hors essai
        self.assertEqual(fils, [(self.env.cr.dbname, [un.id, deux.id])])
        self.assertEqual(pousses, [])

    def test_un_sortant_ne_s_inscrit_pas(self):
        entrant, sortant = self._entrant(78000003), self._entrant(78000004, "out")
        Msg = type(self.Msg)
        with patch.object(Msg, "_push_deferred", lambda self_: True):
            entrant._notify_bus(kind="out")
            sortant._notify_bus(kind="new")
            self.assertNotIn(Msg._PUSH_KEY, self.env.cr.postcommit.data)
            # Témoin : un entrant « new », lui, s'inscrit.
            entrant._notify_bus(kind="new")
            self.assertEqual(self.env.cr.postcommit.data[Msg._PUSH_KEY], entrant.ids)
            self.env.cr.postcommit.clear()

    def test_sous_essai_la_poussee_reste_dans_la_requete(self):
        message = self._entrant(78000005)
        pousses = []
        Msg = type(self.Msg)
        with patch.object(Msg, "_push_now", lambda self_: pousses.append(self_.ids)):
            message._notify_bus(kind="new")
        self.assertEqual(pousses, [message.ids])
        self.assertNotIn(Msg._PUSH_KEY, self.env.cr.postcommit.data)

    @mute_logger("odoo.addons.bf_sms_archive.models.sms_message")
    def test_le_mobile_d_abord_et_un_echec_n_arrete_pas_l_autre(self):
        message = self._entrant(78000006)
        ordre = []
        Mobile = type(self.env["sms.archive.unifiedpush"])
        Web = type(self.env["sms.archive.push.subscription"])

        def mobile(self_, msg):
            ordre.append("mobile")
            raise RuntimeError("transport simulé en panne")

        with (
            patch.object(Mobile, "_notify_new_message", mobile),
            patch.object(
                Web, "_notify_new_message", lambda self_, msg: ordre.append("web")
            ),
        ):
            message._push_now()
        self.assertEqual(ordre, ["mobile", "web"])

    def test_le_fil_de_poussee_ignore_un_message_disparu(self):
        """Son propre curseur : un id inconnu de la base ne pousse rien."""
        pousses = []
        Msg = type(self.Msg)
        with patch.object(Msg, "_push_now", lambda self_: pousses.append(self_.ids)):
            sms_message._push_in_thread(self.env.cr.dbname, [2147480000])
        self.assertEqual(pousses, [])


@tagged("bf_sms_archive", "sms_webhook", "post_install", "-at_install")
class TestFilDePoussee(TransactionCase):
    """Le vrai chemin de la poussée différée : crochet d'après commit, VRAI
    fil, ses curseurs, le verrou du suivi entre deux fils.
    Le registre passe en mode d'essai : les curseurs du fil enveloppent
    celui de l'essai et voient ses données non validées. Les transports
    sont les vrais, seuls leurs appels réseau sont simulés."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, login="alice_whd", groups=GROUPES)
        cls.ligne = cls.env["sms.archive.line"].create(
            {"label": "Ligne fictive", "did": "5145550164", "owner_id": cls.alice.id}
        )
        cls.Msg = cls.env["sms.archive.message"]
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_sms_archive.push_enabled", "1"
        )
        cls.env["sms.archive.push.subscription"]._ensure_vapid_keys()

    def setUp(self):
        super().setUp()
        self.registry.enter_test_mode(self.cr)
        self.addCleanup(self.registry.leave_test_mode)
        self.dbname = self.env.cr.dbname

    def _entrant(self, ident):
        message, cree = self.Msg.sudo()._ingest_one(
            phone_raw="+15145550165",
            owner_id=self.alice.id,
            direction="in",
            body=f"Bonjour {ident}",
            date_ms=1796414400000 + ident,
            voipms_id=str(ident),
            line_id=self.ligne.id,
            is_read=False,
        )
        self.assertTrue(cree)
        self.env.flush_all()
        return message

    def _destinataires(self):
        """Trois abonnements Web Push et deux téléphones d'Alice. Un de chaque
        répond 410 (``MORTS``), un abonnement répond 500 (un échec de plus)."""
        Sub = self.env["sms.archive.push.subscription"].sudo()
        subs = {
            nom: Sub.create({
                "user_id": self.alice.id,
                "endpoint": f"https://exemple.invalid/essai/web-{nom}",
                "p256dh": "cle-fictive",
                "auth": "secret-fictif",
                "fail_count": 3,
            })
            for nom in ("vif", "mort", "echec")
        }
        devs = {}
        for nom in ("vif", "mort"):
            dev = self.env["sms.archive.mobile.device"]._issue(
                self.alice.id, name=f"Banc {nom}")
            dev.sudo().write(
                {"push_endpoint": f"https://exemple.invalid/essai/up-{nom}"})
            devs[nom] = dev.sudo()
        self.env.flush_all()
        return subs, devs

    MORTS = (
        "https://exemple.invalid/essai/web-mort",
        "https://exemple.invalid/essai/up-mort",
    )

    @contextlib.contextmanager
    def _banc(self, envois, ecrits):
        """Transports simulés (rien ne sort) : ``envois`` reçoit chaque envoi,
        ``ecrits`` chaque écriture de suivi, dans l'ordre."""

        class Reponse:
            def __init__(self, code):
                self.status_code = code
                self.text = ""

        def post(url, data=None, headers=None, **kw):
            envois.append(("mobile", url))
            return Reponse(410 if url in self.MORTS else 200)

        def webpush(subscription_info=None, **kw):
            url = subscription_info["endpoint"]
            envois.append(("web", url))
            if url in self.MORTS:
                raise pywebpush.WebPushException("parti", response=Reponse(410))
            if url.endswith("/web-echec"):
                raise pywebpush.WebPushException("refusé", response=Reponse(500))

        with contextlib.ExitStack() as pile:
            pile.enter_context(
                patch.object(push_transport, "safe_push_endpoint", return_value=True))
            pile.enter_context(patch.object(push_transport.requests, "post", post))
            pile.enter_context(patch.object(pywebpush, "webpush", webpush))
            # L'échec 500 voulu ; muet ici, il resterait au journal du serveur d'essai.
            pile.enter_context(
                mute_logger("odoo.addons.bf_sms_archive.models.sms_push_subscription"))
            for nom in ("sms.archive.push.subscription", "sms.archive.mobile.device"):
                Modele = type(self.env[nom])

                def espion(self_, resultat, valeur=None, _vrai=Modele._ecrire_suivi):
                    ecrits.append((self_._name, self_.id, resultat))
                    return _vrai(self_, resultat, valeur)

                pile.enter_context(patch.object(Modele, "_ecrire_suivi", espion))
            yield

    def _attendus(self, subs, devs):
        return {
            ("sms.archive.mobile.device", devs["mort"].id, "endpoint_mort"),
            ("sms.archive.push.subscription", subs["vif"].id, "ok"),
            ("sms.archive.push.subscription", subs["mort"].id, "mort"),
            ("sms.archive.push.subscription", subs["echec"].id, "echec"),
        }

    def _verifier_le_suivi(self, subs, devs):
        self.env.invalidate_all()
        self.assertTrue(subs["vif"].last_push)
        self.assertEqual(subs["vif"].fail_count, 0)
        self.assertFalse(subs["mort"].active, "l'abonnement mort est désactivé")
        self.assertEqual(subs["echec"].fail_count, 4, "un échec de plus")
        self.assertFalse(devs["mort"].push_endpoint, "l'endpoint mort est effacé")
        self.assertTrue(devs["vif"].push_endpoint)

    def _tenir_le_verrou(self):
        """Une AUTRE connexion prend le verrou du suivi, comme le fil d'un
        autre worker en train d'écrire le sien. Rend la fonction qui le lâche."""
        autre = sql_db.db_connect(self.dbname).cursor()
        autre.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))", (sms_message._PUSH_LOCK,)
        )

        def lacher():
            if not autre.closed:
                autre.rollback()
                autre.close()

        self.addCleanup(lacher)
        return lacher

    def _nettoyer_le_fil(self, fil, lacher=None):
        """Les nettoyages se jouent à rebours : lâcher le verrou de l'autre
        connexion, attendre le fil, PUIS seulement quitter le mode d'essai
        (``setUp``). Un fil qui survit à un essai en échec n'utilise donc pas
        la connexion d'essai après coup."""
        self.addCleanup(fil.join, 30)
        if lacher:
            self.addCleanup(lacher)

    def _noter(self, pousses, curseurs=None):
        def pousser(self_):
            pousses.append(self_.ids)
            if curseurs is not None:
                curseurs.append(self_.env.cr)

        return pousser

    def test_apres_commit_un_vrai_fil_non_demon_pousse_avec_son_curseur(self):
        message = self._entrant(79000001)
        Msg = type(self.Msg)
        pousses, curseurs, fils = [], [], []
        vrai_depart = sms_message._start_push_thread

        def depart(dbname, ids):
            fil = vrai_depart(dbname, ids)
            self._nettoyer_le_fil(fil)
            fils.append(fil)
            return fil

        with (
            patch.object(Msg, "_push_deferred", lambda self_: True),
            patch.object(Msg, "_push_now", self._noter(pousses, curseurs)),
            patch.object(sms_message, "_start_push_thread", depart),
        ):
            message._notify_bus(kind="new")
            self.assertEqual(fils, [], "rien ne part avant le commit")
            self.env.cr.postcommit.run()  # ce que fait le commit hors essai
            self.assertEqual(len(fils), 1)
            fils[0].join(30)
        self.assertFalse(fils[0].is_alive(), "le fil a fini")
        self.assertFalse(
            fils[0].daemon,
            "un worker recyclé sort par sys.exit, qui tue un fil démon en plein envoi",
        )
        self.assertEqual(pousses, [message.ids])
        self.assertIsNot(curseurs[0], self.env.cr, "le fil pousse avec SON curseur")

    def test_les_avis_partent_sans_attendre_le_verrou_le_suivi_l_attend(self):
        """Aucun envoi sous le verrou. Un
        autre fil tient le verrou du suivi ; celui-ci envoie quand même, le
        téléphone d'abord, et n'écrit son suivi qu'une fois le verrou lâché."""
        message = self._entrant(79000002)
        subs, devs = self._destinataires()
        envois, ecrits = [], []
        au_suivi = threading.Event()
        vrai_suivi = sms_message._ecrire_le_suivi

        def suivi(registre, notes):
            au_suivi.set()
            return vrai_suivi(registre, notes)

        lacher = self._tenir_le_verrou()
        with (
            self._banc(envois, ecrits),
            patch.object(sms_message, "_ecrire_le_suivi", suivi),
        ):
            fil = sms_message._start_push_thread(self.dbname, message.ids)
            self._nettoyer_le_fil(fil, lacher)
            self.assertTrue(
                au_suivi.wait(10), "les avis partent pendant que l'autre fil tient le verrou"
            )
            self.assertEqual(envois[0][0], "mobile", "le téléphone d'abord")
            self.assertEqual(
                set(envois),
                {("mobile", f"https://exemple.invalid/essai/up-{n}") for n in ("vif", "mort")}
                | {
                    ("web", f"https://exemple.invalid/essai/web-{n}")
                    for n in ("vif", "mort", "echec")
                },
            )
            fil.join(0.5)
            self.assertTrue(fil.is_alive(), "le suivi attend le verrou")
            self.assertEqual(ecrits, [], "aucun suivi écrit sans le verrou")
            lacher()
            fil.join(30)
        self.assertFalse(fil.is_alive())
        self.assertEqual(len(envois), 5, "rien n'est renvoyé")
        self.assertEqual(set(ecrits), self._attendus(subs, devs))
        self._verifier_le_suivi(subs, devs)

    def test_sans_fil_le_suivi_s_ecrit_dans_la_requete(self):
        """Sous essai (``_push_deferred()`` faux), rien ne change : envois et
        suivi dans la requête, sans verrou."""
        message = self._entrant(79000006)
        subs, devs = self._destinataires()
        envois, ecrits = [], []
        with self._banc(envois, ecrits):
            message._push_later()
        self.assertEqual(len(envois), 5)
        self.assertEqual(set(ecrits), self._attendus(subs, devs))
        self._verifier_le_suivi(subs, devs)

    def test_verrou_jamais_obtenu_les_avis_partent_et_le_suivi_le_dit(self):
        message = self._entrant(79000003)
        self._destinataires()
        envois, ecrits = [], []
        self._tenir_le_verrou()
        with (
            self._banc(envois, ecrits),
            patch.object(sms_message, "_PUSH_LOCK_TIMEOUT", 0.3),
            self.assertNoLogs("odoo.sql_db", "ERROR"),
            self.assertLogs(
                "odoo.addons.bf_sms_archive.models.sms_message", "WARNING"
            ) as journal,
        ):
            sms_message._push_in_thread(self.dbname, message.ids)
        self.assertEqual(len(envois), 5, "les avis sont partis")
        self.assertEqual(ecrits, [])
        self.assertEqual(len(journal.output), 1, journal.output)
        self.assertIn(f"message {message.id} non écrit", journal.output[0])

    def test_un_message_qui_echoue_n_empeche_pas_les_suivants(self):
        """Le premier message écrit (``is_read``, jusqu'en base) puis lève :
        son écriture est défaite, le second part quand même."""
        un, deux = self._entrant(79000004), self._entrant(79000005)
        Msg = type(self.Msg)
        pousses, vus = [], []

        def lu_en_base(cr, rid):
            cr.execute("SELECT is_read FROM sms_archive_message WHERE id = %s", (rid,))
            return cr.fetchone()[0]

        def pousser(self_):
            if self_.id == un.id:
                self_.write({"is_read": True})
                self_.env.flush_all()
                vus.append(lu_en_base(self_.env.cr, un.id))
                raise RuntimeError("échec simulé après une écriture")
            pousses.append(self_.ids)

        with (
            patch.object(Msg, "_push_now", pousser),
            mute_logger("odoo.addons.bf_sms_archive.models.sms_message"),
        ):
            sms_message._push_in_thread(self.dbname, [un.id, deux.id])
        self.assertEqual(vus, [True], "l'écriture a bien atteint la base")
        self.assertFalse(lu_en_base(self.env.cr, un.id), "puis elle est défaite")
        self.assertEqual(pousses, [deux.ids], "le second message est poussé")

    def test_chaque_message_a_son_collecteur_meme_si_l_environnement_survit(self):
        """Odoo réutilise un environnement dont le contexte est ÉGAL au
        nouveau. Le premier message ne note rien et son environnement survit
        (gardé ici) : avec une liste nue, le second retrouvait cet
        environnement, notait dans la liste du premier, et son suivi se
        perdait sans bruit."""
        un, deux = self._entrant(79000007), self._entrant(79000008)
        subs, _devs = self._destinataires()
        sub = subs["echec"]
        Msg = type(self.Msg)
        gardes, collecteurs = [], []

        def pousser(self_):
            gardes.append(self_)
            collecteurs.append(self_.env.context.get(push_transport.SUIVI_CTX))
            if self_.id == deux.id:
                push_transport.suivre(sub.with_env(self_.env), "echec")

        with patch.object(Msg, "_push_now", pousser):
            sms_message._push_in_thread(self.dbname, [un.id, deux.id])
        self.assertEqual(len(collecteurs), 2)
        self.assertIsNot(collecteurs[0], collecteurs[1], "deux collecteurs distincts")
        self.assertEqual(collecteurs[0].notes, [])
        self.assertEqual(
            collecteurs[1].notes, [("sms.archive.push.subscription", sub.id, "echec", None)]
        )
        self.env.invalidate_all()
        self.assertEqual(sub.fail_count, 4, "le suivi du second message est écrit")

    def test_une_cle_de_suivi_venue_d_ailleurs_n_empeche_pas_l_ecriture(self):
        """Un appel RPC peut passer la clé du suivi au contexte. Seul un
        ``Suivi``, que le fil seul crée, diffère le suivi : toute autre valeur
        ne lève pas et laisse le suivi s'écrire tout de suite."""
        message = self._entrant(79000009)
        subs, devs = self._destinataires()
        envois, ecrits = [], []
        with self._banc(envois, ecrits):
            message.with_context(**{push_transport.SUIVI_CTX: []})._push_later()
        self.assertEqual(len(envois), 5)
        self.assertEqual(set(ecrits), self._attendus(subs, devs))
        self._verifier_le_suivi(subs, devs)
        vif = subs["vif"]
        for valeur in ("une chaîne", {"notes": []}, 0):
            push_transport.suivre(
                vif.with_context(**{push_transport.SUIVI_CTX: valeur}), "echec"
            )
        vif.invalidate_recordset()
        self.assertEqual(vif.fail_count, 3, "trois échecs écrits tout de suite")

    def test_un_endpoint_remis_entre_l_envoi_et_le_suivi_reste(self):
        _subs, devs = self._destinataires()
        dev = devs["mort"]
        dev.write({"push_endpoint": "https://exemple.invalid/essai/up-neuf"})
        dev._ecrire_suivi("endpoint_mort", "https://exemple.invalid/essai/up-mort")
        self.assertEqual(dev.push_endpoint, "https://exemple.invalid/essai/up-neuf")
        dev._ecrire_suivi("endpoint_mort", "https://exemple.invalid/essai/up-neuf")
        self.assertFalse(dev.push_endpoint)


@tagged("bf_sms_archive", "sms_webhook", "post_install", "-at_install")
class TestSuiviSurVraiesConnexions(TransactionCase):
    """En mode d'essai, les curseurs du fil sont des savepoints d'UNE
    connexion : rien n'y prouve que la photo des écritures de suivi se prend
    après le verrou. Ici, de vraies connexions, hors mode d'essai. L'abonnement
    est validé par l'essai lui-même, puis effacé."""

    def setUp(self):
        super().setUp()
        self.dbname = self.env.cr.dbname
        admin = self.env.ref("base.user_admin").id
        with sql_db.db_connect(self.dbname).cursor() as cr:
            cr.execute(
                """INSERT INTO sms_archive_push_subscription
                          (user_id, endpoint, p256dh, auth, active, fail_count)
                   VALUES (%s, %s, 'cle-fictive', 'secret-fictif', true, 0)
                RETURNING id""",
                (admin, f"https://exemple.invalid/essai/{uuid.uuid4().hex}"),
            )
            self.sub_id = cr.fetchone()[0]
        self.addCleanup(self._effacer)

    def _effacer(self):
        with sql_db.db_connect(self.dbname).cursor() as cr:
            cr.execute(
                "DELETE FROM sms_archive_push_subscription WHERE id = %s", (self.sub_id,)
            )

    def _echecs(self):
        with sql_db.db_connect(self.dbname).cursor() as cr:
            cr.execute(
                "SELECT fail_count FROM sms_archive_push_subscription WHERE id = %s",
                (self.sub_id,),
            )
            return cr.fetchone()[0]

    def test_le_suivi_s_ecrit_sur_une_photo_prise_apres_le_verrou(self):
        """Un autre fil tient le verrou et vient de compter un échec, pas
        encore validé. Celui-ci attend, puis compte le sien : 2. Une photo
        prise avant le verrou ne verrait pas le premier, et l'écriture
        tomberait en conflit de sérialisation."""
        self.assertFalse(self.registry.in_test_mode(), "de vraies connexions")
        # Le chargeur d'essais tient ``Registry._lock`` pendant les essais
        # post-installation : un autre fil qui ouvre un environnement
        # l'attendrait jusqu'à la fin. Le mode d'essai le remplace par un
        # leurre ; on fait de même, SANS passer en mode d'essai. Posé avant le
        # fil : il n'est rendu qu'après l'avoir attendu.
        self.patch(Registry, "_lock", DummyRLock())
        autre = sql_db.db_connect(self.dbname).cursor()
        autre.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))", (sms_message._PUSH_LOCK,)
        )
        autre.execute(
            "UPDATE sms_archive_push_subscription SET fail_count = fail_count + 1"
            " WHERE id = %s",
            (self.sub_id,),
        )

        def lacher():
            if not autre.closed:
                autre.rollback()
                autre.close()

        rendu = []

        def ecrire():
            # Une exception (conflit de sérialisation) laisse ``rendu`` vide.
            rendu.append(sms_message._ecrire_le_suivi(
                self.registry,
                [("sms.archive.push.subscription", self.sub_id, "echec", None)],
            ))

        fil = threading.Thread(target=ecrire, name="essai-suivi")
        fil.start()
        self.addCleanup(fil.join, 30)
        self.addCleanup(lacher)
        fil.join(1.0)
        self.assertTrue(fil.is_alive(), "il attend le verrou de l'autre connexion")
        autre.commit()
        autre.close()
        fil.join(30)
        self.assertFalse(fil.is_alive())
        self.assertEqual(rendu, [True])
        self.assertEqual(self._echecs(), 2, "la photo a vu l'échec de l'autre fil")


@tagged("bf_sms_archive", "sms_webhook", "post_install", "-at_install")
class TestReparationMedia(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, login="alice_whc", groups=GROUPES)
        cls.fil = (
            cls.env["sms.archive.thread"]
            .sudo()
            .create({"phone_normalized": "+15145550164", "owner_id": cls.alice.id})
        )
        cls.n = 0

    def _message(self, pieces, lot="voipms-webhook", is_mms=True):
        type(self).n += 1
        message = (
            self.env["sms.archive.message"]
            .sudo()
            .create(
                {
                    "thread_id": self.fil.id,
                    "message_hash": f"h-essai-{self.n}",
                    "direction": "in",
                    "body": f"Corps {self.n}",
                    "date_sent": "2026-12-04 20:00:00",
                    "is_mms": is_mms,
                    "import_batch_id": lot,
                }
            )
        )
        for seq, piece in enumerate(pieces):
            vals = {
                "message_id": message.id,
                "sequence": seq,
                "content_type": "text/plain",
                "filename": f"media-{seq}.txt",
            }
            vals.update(piece)
            self.env["sms.archive.mms.part"].sudo().create(vals)
        return message

    def test_reparation_au_motif_exact(self):
        jeton = {"text_content": "{MEDIA}"}
        piece_jointe = (
            self.env["ir.attachment"].sudo().create({"name": "a.txt", "raw": b"fictif"})
        )
        faux = self._message([jeton])
        intacts = {
            "pièce texte légitime": self._message(
                [{"text_content": "https://exemple.invalid/a.png"}]
            ),
            "autre lot": self._message([jeton], lot="voipms-poll"),
            "deux pièces": self._message([jeton, {"text_content": "autre"}]),
            "deux jetons": self._message([jeton, jeton]),
            "pas du texte": self._message([dict(jeton, content_type="image/png")]),
            "avec fichier": self._message([dict(jeton, attachment_id=piece_jointe.id)]),
            "jeton en minuscules": self._message([{"text_content": "{media}"}]),
        }
        avant = faux.write_date
        corps = faux.body
        Msg = self.env["sms.archive.message"]
        self.assertEqual(Msg._repair_unfilled_media_token(), 1)
        self.assertFalse(faux.is_mms)
        self.assertFalse(faux.mms_part_ids)
        self.assertEqual((faux.body, faux.write_date), (corps, avant), "rien d'autre")
        for cas, message in intacts.items():
            self.assertTrue(message.is_mms, cas)
            self.assertTrue(message.mms_part_ids, cas)
        self.assertEqual(len(intacts["deux pièces"].mms_part_ids), 2)
        self.assertEqual(Msg._repair_unfilled_media_token(), 0, "second passage")
