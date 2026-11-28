"""Le battement saute une ligne d'appareil que la requête tient verrouillée.

``_authed`` vide les écritures de la route (``flush_all``) AVANT d'appeler
``_touch_last_seen``. Une route qui a écrit la ligne d'appareil (le quota
d'envoi, /logout, /register_push) la tient donc verrouillée, dans une
transaction qui reste ouverte jusqu'à la fin de la requête. Le battement, lui,
valide sur son propre curseur : sans ``SKIP LOCKED``, ce curseur attendrait le
verrou de sa propre requête, qui attend qu'il rende la main. Sans fin.

Pourquoi aucun essai HTTP ne le voit : sous ``HttpCase``, ``registry.cursor()``
rend un ``TestCursor`` sur la connexion de l'essai, et le battement partage
alors la transaction de la requête ; il ne bute sur aucun verrou. Dans un
``TransactionCase``, ``registry.cursor()`` ouvre une VRAIE connexion (voir
``test_transitoires_proprietaire``), et c'est ce que cet essai exige.

⚠️ Il valide donc pour de vrai une ligne d'appareil, sans jeton, sur
l'administrateur. Elle porte la marque ``essai-verrou`` et ``_menage`` la
retire PUIS vérifie qu'il n'en reste rien : la base d'essai peut copier une base réelle.
Toute connexion séparée est bornée (``lock_timeout``, ``statement_timeout``) :
si ``SKIP LOCKED`` disparaît, l'essai tombe en deux secondes au lieu de pendre.
"""
import time
from datetime import timedelta
from unittest.mock import patch

import psycopg2

from odoo import SUPERUSER_ID, api, fields
from odoo.sql_db import TestCursor
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestBattementLigneVerrouillee(TransactionCase):

    MARQUE = "essai-verrou"
    BORNES = ("SET LOCAL lock_timeout = '2s'",
              "SET LOCAL statement_timeout = '5s'")

    def setUp(self):
        super().setUp()
        # Idempotent : une passe arrêtée en plein vol ne laisse pas sa ligne
        # à la suivante.
        self._menage(verifier=False)
        self.addCleanup(self._menage)
        with self.registry.cursor() as cr:
            for borne in self.BORNES:
                cr.execute(borne)
            env = api.Environment(cr, SUPERUSER_ID, {})
            appareil = env["bf.email.mobile.device"].create({
                "user_id": env.ref("base.user_admin").id,
                "name": self.MARQUE,
                "last_seen": fields.Datetime.now() - timedelta(minutes=5),
            })
            self.device_id = appareil.id
        self.vu_avant = self._lire_en_base()[0]

    def _menage(self, verifier=True):
        with self.registry.cursor() as cr:
            for borne in self.BORNES:
                cr.execute(borne)
            cr.execute("DELETE FROM bf_email_mobile_device WHERE name = %s",
                       (self.MARQUE,))
            if verifier:
                cr.execute("SELECT count(*) FROM bf_email_mobile_device "
                           "WHERE name = %s", (self.MARQUE,))
                reste = cr.fetchone()[0]
                # Pas d'`assert` : il saute sous `python3 -O`.
                if reste:
                    raise AssertionError(
                        "%s appareil(s) d'essai laissé(s) en base" % reste)

    def _lire_en_base(self):
        """Ce que la table porte vraiment, lu depuis une connexion neuve."""
        with self.registry.cursor() as cr:
            for borne in self.BORNES:
                cr.execute(borne)
            cr.execute("SELECT last_seen, app_version FROM bf_email_mobile_device "
                       "WHERE id = %s", (self.device_id,))
            return cr.fetchone()

    def _curseur_borne(self, ouverts, erreurs):
        """Enveloppe ``registry.cursor`` : le curseur du battement reste une
        vraie connexion, mais bornée, et ses erreurs SQL sont notées avant
        que ``_touch_last_seen`` les avale (il tait ``OperationalError``,
        dont le délai de verrou est une sorte)."""
        vrai_curseur = self.registry.cursor

        def curseur(*args, **kwargs):
            cr = vrai_curseur(*args, **kwargs)
            ouverts.append(cr)
            for borne in self.BORNES:
                cr.execute(borne)
            vrai_execute = cr.execute

            def execute(query, params=None, log_exceptions=True):
                try:
                    return vrai_execute(query, params, log_exceptions)
                except psycopg2.Error as exc:
                    erreurs.append(exc.pgcode)
                    raise

            cr.execute = execute
            return cr
        return curseur

    def _battre(self, device):
        ouverts, erreurs = [], []
        debut = time.monotonic()
        with patch.object(self.registry, "cursor",
                          self._curseur_borne(ouverts, erreurs)):
            ecrit = device._touch_last_seen()
        return ecrit, time.monotonic() - debut, ouverts, erreurs

    def test_le_battement_saute_la_ligne_que_la_requete_a_ecrite(self):
        # La transaction de la requête : une vraie connexion, comme en
        # production, qui écrit la ligne d'appareil et la vide sans valider.
        requete = self.registry.cursor()
        try:
            self.assertNotIsInstance(
                requete, TestCursor,
                "curseur partagé : l'essai ne mesurerait aucun verrou")
            for borne in self.BORNES:
                requete.execute(borne)
            env = api.Environment(requete, SUPERUSER_ID, {})
            device = env["bf.email.mobile.device"].browse(self.device_id)
            device.write({"app_version": "essai-requete"})
            env.flush_all()

            ecrit, duree, ouverts, erreurs = self._battre(device)

            self.assertEqual(len(ouverts), 1, "le battement n'a pas ouvert son curseur")
            self.assertNotIsInstance(
                ouverts[0], TestCursor,
                "le battement a partagé la connexion de la requête")
            self.assertEqual(
                erreurs, [],
                "le battement a attendu le verrou de sa propre requête "
                "(SKIP LOCKED retiré ?)")
            self.assertFalse(ecrit, "le battement a écrit une ligne verrouillée")
            self.assertLess(duree, 1.0, "le battement a attendu %.2f s" % duree)
        finally:
            requete.rollback()
            requete.close()

        # Rien n'a été écrit : ni par la requête (annulée), ni par le
        # battement (il a sauté).
        self.assertEqual(self._lire_en_base(), (self.vu_avant, None))

        # Le témoin : la même ligne, libérée, est bien vue et écrite par le
        # curseur séparé. Sans lui, un saut pourrait venir d'une ligne
        # invisible plutôt que d'un verrou.
        with self.registry.cursor() as cr:
            device = api.Environment(cr, SUPERUSER_ID, {})[
                "bf.email.mobile.device"].browse(self.device_id)
            ecrit, duree, ouverts, erreurs = self._battre(device)
        self.assertEqual(erreurs, [])
        self.assertTrue(ecrit, "le battement n'écrit pas une ligne libre")
        self.assertGreater(self._lire_en_base()[0], self.vu_avant)
