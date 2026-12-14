"""La société sur les SMS (18.0.5.33.0).

Une ligne appartient à une société (par
défaut la société principale de son propriétaire) ; fils, messages, pièces MMS
et rattachements prennent celle de leur ligne ; un fil importé SANS ligne reste
sans société, visible quelle que soit la société cochée. Le sélecteur de
société filtre la Messagerie, gestionnaire compris ; l'appli mobile et XML-RPC,
sans contexte de sociétés, voient toutes les sociétés de l'usager.

Un message prend la société de SA ligne seulement (sans ligne, sans société,
même dans un fil ouvert sur une ligne) ; un fil est visible si l'un de ses
messages l'est (fil sans société, société du fil cochée, ou un message d'une
société cochée), et compteurs, badges, résumé, « marquer lu » ne touchent que
le visible ; le tableau de bord suit les sociétés cochées. Aussi : import sous
toutes les sociétés de l'usager, société jamais écrite hors mode sudo, défaut
de ligne sous le sélecteur et message clair, aperçu qui dépend des sociétés
cochées.

La Messagerie suit les règles du fil, gestionnaire compris ; le tableau de
bord ne compte un message que dans un fil visible ; un fil ne se pose que sur
une ligne que son propriétaire peut employer ; une ligne dans une société
qu'on n'a pas le dit.

Ce qui est éprouvé : les défauts, la propagation d'un changement de société, le
filtrage par sociétés cochées (gestionnaire, usager à deux sociétés, usager à
une seule), les compteurs et « tout marquer lu », les lignes offertes, le
partage refusé à qui n'a pas la société, l'envoi refusé depuis une société
qu'on n'a pas, la livraison locale entre deux sociétés, le webhook, l'API
mobile et XML-RPC sans contexte, le pont des carnets, et la pré-migration sur
des données semées. Transport simulé, aucun envoi réel, numéros fictifs
(555-097x, 555-098x et 555-099x, hors de ceux des autres essais).
"""

import base64

import importlib.util
import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

GROUPES = "base.group_user,bf_sms_archive.group_sms_user"
GESTION = "base.group_user,bf_sms_archive.group_sms_manager"
MIGRATION = Path(__file__).resolve().parent.parent / "migrations" / "18.0.5.33.0" / "pre-migrate.py"
BASE = "/bf_sms_archive/mobile/v1"
PNG_1PX = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA"
    "60e6kgAAAABJRU5ErkJggg=="
)
DATE_MS = 1796000000000  # une date fixe, fictive


def _semer(cls):
    """Deux sociétés, trois usagers SMS, trois lignes, quatre fils."""
    env = cls.env
    cls.soc_a = env["res.company"].create({"name": "Société fictive A"})
    cls.soc_b = env["res.company"].create({"name": "Société fictive B"})
    a, b = cls.soc_a, cls.soc_b

    def usager(login, groupes, principale, societes):
        return new_test_user(
            env, login=login, groups=groupes, company_id=principale.id,
            company_ids=[(6, 0, societes.ids)])

    cls.duo = usager("duo_societe", GROUPES, a, a | b)
    cls.mono = usager("mono_societe", GROUPES, b, b)
    cls.gest = usager("gest_societe", GESTION, a, a | b)
    cls.gest_a = usager("gesta_societe", GESTION, a, a)
    Line = env["sms.archive.line"]
    # Sociétés données : la semence ne dépend pas du défaut, que
    # test_ligne_prend_la_societe_principale_du_proprietaire éprouve seul.
    cls.ligne_a = Line.create({"label": "Ligne fictive A", "did": "5145550970",
                               "owner_id": cls.duo.id, "company_id": a.id})
    cls.ligne_b = Line.create({"label": "Ligne fictive B", "did": "5145550971",
                               "owner_id": cls.duo.id, "company_id": b.id,
                               "webhook_token": "jeton-fictif-societe"})
    cls.ligne_m = Line.create({"label": "Ligne fictive M", "did": "5145550972",
                               "owner_id": cls.mono.id, "company_id": b.id})
    cls.Msg = env["sms.archive.message"]
    cls.Thread = env["sms.archive.thread"]
    cls.m_a = cls._recu(cls.ligne_a, "+15145550980", "Bonjour A")
    cls.m_b = cls._recu(cls.ligne_b, "+15145550981", "Bonjour B", mms=True)
    cls.m_m = cls._recu(cls.ligne_m, "+15145550982", "Bonjour M")
    cls.m_sans = cls._recu(None, "+15145550983", "Archive", owner=cls.duo)
    cls.fil_a, cls.fil_b = cls.m_a.thread_id, cls.m_b.thread_id
    cls.fil_m, cls.fil_sans = cls.m_m.thread_id, cls.m_sans.thread_id
    cls.partenaire = env["res.partner"].create({"name": "Fiche fictive"})
    Link = env["sms.archive.link"].sudo()
    cls.lien_a = Link.create({"message_id": cls.m_a.id, "res_model": "res.partner",
                              "res_id": cls.partenaire.id})
    cls.lien_b = Link.create({"message_id": cls.m_b.id, "res_model": "res.partner",
                              "res_id": cls.partenaire.id})


class _Semis:
    _n = 0

    @classmethod
    def _recu(cls, ligne, de, corps, mms=False, owner=None):
        """Un texto reçu par le chemin du webhook (sudo) ; sans ligne : un import."""
        _Semis._n += 1
        parts = None
        if mms:
            parts = [{"content_type": "image/png", "filename": "a.png", "data_b64": PNG_1PX}]
        rec, created = cls.env["sms.archive.message"].sudo()._ingest_one(
            phone_raw=de,
            owner_id=(owner or ligne.owner_id).id,
            direction="in",
            body=corps,
            date_ms=DATE_MS + _Semis._n,
            is_mms=mms,
            parts=parts,
            batch_id="essai-societe" if ligne else "import-societe",
            line_id=ligne.id if ligne else None,
            is_read=False,
        )
        assert created
        return rec


@tagged("bf_sms_archive", "sms_societe", "post_install", "-at_install")
class TestSocieteSms(_Semis, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _semer(cls)

    def setUp(self):
        super().setUp()
        self.envois = []
        Voipms = type(self.env["sms.archive.voipms"])

        def sms(self_, did, dst, message):
            self.envois.append(("sms", did, dst))
            return str(97000000 + len(self.envois))

        p = patch.object(Voipms, "_voipms_send_sms", sms)
        p.start()
        self.addCleanup(p.stop)

    # ── Outils ──────────────────────────────────────────────────────

    def _vus(self, modele, usager, societes, enregistrements):
        """Ce que ``usager`` voit de ``enregistrements`` ; ``societes`` None : sans contexte."""
        Model = self.env[modele].with_user(usager).with_context(active_test=False)
        if societes is not None:
            Model = Model.with_context(allowed_company_ids=societes.ids)
        return set(Model.search([("id", "in", enregistrements.ids)]).ids)

    def _en_base(self, table, ident):
        """La société RELUE en base, après écriture : le champ est bien stocké."""
        self.env.flush_all()
        self.env.cr.execute(f"SELECT company_id FROM {table} WHERE id = %s", (ident,))
        return self.env.cr.fetchone()[0]

    def _fils(self, usager, societes=None, **kw):
        Thread = self.Thread.with_user(usager)
        if societes is not None:
            Thread = Thread.with_context(allowed_company_ids=societes.ids)
        return {t["id"] for t in Thread.get_messenger_threads(**kw)}

    def _thread(self, usager, societes=None):
        Thread = self.Thread.with_user(usager)
        if societes is not None:
            Thread = Thread.with_context(allowed_company_ids=societes.ids)
        return Thread

    # ── Les défauts ─────────────────────────────────────────────────

    def test_ligne_prend_la_societe_principale_du_proprietaire(self):
        """Créées sous l'administrateur, dont la société courante n'est ni A ni B."""
        Line = self.env["sms.archive.line"]
        self.assertNotIn(self.env.company, self.soc_a | self.soc_b, "témoin : société courante tierce")
        duo = Line.create({"label": "Ligne fictive D", "did": "5145550974", "owner_id": self.duo.id})
        self.assertEqual(duo.company_id, self.soc_a)
        mono = Line.create({"label": "Ligne fictive E", "did": "5145550975", "owner_id": self.mono.id})
        self.assertEqual(mono.company_id, self.soc_b, "usager à une seule société")
        self.assertEqual(self.ligne_b.company_id, self.soc_b, "une société donnée est gardée")
        neuve = self.env["sms.archive.line"].with_user(self.gest).create(
            {"label": "Ligne fictive neuve", "did": "5145550973"})
        self.assertEqual(neuve.owner_id, self.gest)
        self.assertEqual(neuve.company_id, self.soc_a)

    def test_changer_de_proprietaire_garde_la_societe(self):
        self.ligne_b.owner_id = self.gest
        self.assertEqual(self.ligne_b.company_id, self.soc_b)
        self.assertEqual(self.fil_b.company_id, self.soc_b)

    def test_fil_message_piece_rattachement_prennent_la_societe_de_la_ligne(self):
        self.assertEqual(self.fil_a.company_id, self.soc_a)
        self.assertEqual(self.m_a.company_id, self.soc_a)
        self.assertEqual(self.lien_a.company_id, self.soc_a)
        self.assertEqual(self.fil_b.company_id, self.soc_b)
        self.assertEqual(self.m_b.company_id, self.soc_b)
        self.assertTrue(self.m_b.mms_part_ids, "témoin : le MMS a sa pièce")
        self.assertEqual(self.m_b.mms_part_ids.company_id, self.soc_b)
        self.assertEqual(self.lien_b.company_id, self.soc_b)
        self.assertEqual(self.fil_m.company_id, self.soc_b)
        self.assertEqual(self._en_base("sms_archive_message", self.m_b.id), self.soc_b.id)
        self.assertEqual(self._en_base("sms_archive_mms_part", self.m_b.mms_part_ids.id), self.soc_b.id)

    def test_fil_sans_ligne_reste_sans_societe(self):
        self.assertFalse(self.fil_sans.line_id)
        self.assertFalse(self.fil_sans.company_id)
        self.assertFalse(self.m_sans.company_id)
        self.assertIsNone(self._en_base("sms_archive_message", self.m_sans.id))

    def test_message_sans_ligne_reste_sans_societe(self):
        """Une archive importée dans un fil ouvert sur une ligne garde
        « sans société » ; elle se lit comme message sous toute sélection, mais
        ne rend pas visible le fil d'une société décochée."""
        archive = self._recu(None, "+15145550981", "Archive dans le fil B", owner=self.duo)
        self.assertEqual(archive.thread_id, self.fil_b)
        self.assertFalse(archive.line_id)
        self.assertFalse(archive.company_id)
        self.assertIsNone(self._en_base("sms_archive_message", archive.id))
        self.assertEqual(self.fil_b.company_id, self.soc_b, "témoin : le fil garde la sienne")

    def test_fil_importe_qui_recoit_une_ligne_garde_son_archive_sans_societe(self):
        """Le premier texto en direct donne une ligne (donc une société) au
        fil importé ; ses vieux messages ne bougent pas."""
        direct = self._recu(self.ligne_a, "+15145550983", "En direct sur A")
        self.assertEqual(direct.thread_id, self.fil_sans)
        self.assertEqual(self.fil_sans.line_id, self.ligne_a, "témoin : le fil a reçu la ligne")
        self.assertEqual(self._en_base("sms_archive_thread", self.fil_sans.id), self.soc_a.id)
        self.assertEqual(direct.company_id, self.soc_a)
        self.assertIsNone(self._en_base("sms_archive_message", self.m_sans.id))
        # Sous B : l'archive se lit toujours comme message ; le fil (société A, aucun
        # message de B) ne paraît plus.
        self.assertIn(self.m_sans.id, self._vus("sms.archive.message", self.duo, self.soc_b, self.m_sans))
        self.assertNotIn(self.fil_sans.id, self._fils(self.duo, self.soc_b))

    def test_message_porte_la_societe_de_sa_ligne_pas_celle_du_fil(self):
        """Un fil mêle les lignes (unique par numéro et propriétaire) : le même
        correspondant écrit à la ligne B dans le fil ouvert sur la ligne A."""
        croise = self._recu(self.ligne_b, "+15145550980", "Sur la ligne B", mms=True)
        self.assertEqual(croise.thread_id, self.fil_a)
        self.assertEqual(self.fil_a.company_id, self.soc_a)
        self.assertEqual(croise.company_id, self.soc_b)
        self.assertEqual(croise.mms_part_ids.company_id, self.soc_b)
        lien = self.env["sms.archive.link"].sudo().create(
            {"message_id": croise.id, "res_model": "res.partner", "res_id": self.partenaire.id})
        self.assertEqual(lien.company_id, self.soc_b)
        conv = self._thread(self.duo, self.soc_a).get_conversation(self.fil_a.id)
        self.assertEqual([m["id"] for m in conv["messages"]], self.m_a.ids, "B cochée seule le montre")
        # Sous B, le fil de A paraît (il porte un message de B), avec ce seul message.
        conv = self._thread(self.duo, self.soc_b).get_conversation(self.fil_a.id)
        self.assertEqual([m["id"] for m in conv["messages"]], croise.ids)

    def test_rattachement_d_un_appel_sans_societe(self):
        appel = self.env["call.archive.call"].sudo().create({
            "thread_id": self.fil_b.id, "call_hash": "appel-fictif-societe",
            "call_type": "incoming", "date": "2026-12-08 12:00:00"})
        lien = self.env["sms.archive.link"].sudo().create(
            {"call_id": appel.id, "res_model": "res.partner", "res_id": self.partenaire.id})
        self.assertFalse(lien.company_id)

    # ── La propagation ──────────────────────────────────────────────

    def test_changement_de_societe_d_une_ligne_propage(self):
        self.ligne_b.with_user(self.gest).company_id = self.soc_a
        self.assertEqual(self._en_base("sms_archive_thread", self.fil_b.id), self.soc_a.id)
        self.assertEqual(self._en_base("sms_archive_message", self.m_b.id), self.soc_a.id)
        self.assertEqual(self._en_base("sms_archive_mms_part", self.m_b.mms_part_ids.id), self.soc_a.id)
        self.assertEqual(self._en_base("sms_archive_link", self.lien_b.id), self.soc_a.id)
        # Témoins : les autres lignes n'ont pas bougé.
        self.assertEqual(self._en_base("sms_archive_thread", self.fil_m.id), self.soc_b.id)
        self.assertIsNone(self._en_base("sms_archive_thread", self.fil_sans.id))
        self.ligne_b.with_user(self.gest).company_id = self.soc_b
        self.assertEqual(self._en_base("sms_archive_message", self.m_b.id), self.soc_b.id)

    # ── Le sélecteur de société ─────────────────────────────────────

    def test_gestionnaire_filtre_par_societes_cochees(self):
        a, b = self.soc_a, self.soc_b
        fils = self.fil_a | self.fil_b | self.fil_m | self.fil_sans
        msgs = self.m_a | self.m_b | self.m_m | self.m_sans
        lignes = self.ligne_a | self.ligne_b | self.ligne_m
        liens = self.lien_a | self.lien_b
        gest = self.gest
        self.assertEqual(self._vus("sms.archive.thread", gest, a, fils), {self.fil_a.id, self.fil_sans.id})
        self.assertEqual(self._vus("sms.archive.thread", gest, b, fils),
                         {self.fil_b.id, self.fil_m.id, self.fil_sans.id})
        self.assertEqual(self._vus("sms.archive.thread", gest, a | b, fils), set(fils.ids))
        self.assertEqual(self._vus("sms.archive.message", gest, a, msgs), {self.m_a.id, self.m_sans.id})
        self.assertEqual(self._vus("sms.archive.message", gest, b, msgs),
                         {self.m_b.id, self.m_m.id, self.m_sans.id})
        self.assertEqual(self._vus("sms.archive.line", gest, a, lignes), {self.ligne_a.id})
        self.assertEqual(self._vus("sms.archive.line", gest, b, lignes), {self.ligne_b.id, self.ligne_m.id})
        self.assertEqual(self._vus("sms.archive.mms.part", gest, a, self.m_b.mms_part_ids), set())
        self.assertEqual(self._vus("sms.archive.mms.part", gest, b, self.m_b.mms_part_ids),
                         set(self.m_b.mms_part_ids.ids))
        self.assertEqual(self._vus("sms.archive.link", gest, a, liens), {self.lien_a.id})
        self.assertEqual(self._vus("sms.archive.link", gest, b, liens), {self.lien_b.id})
        # Sans contexte de sociétés (XML-RPC, appli) : toutes celles de l'usager.
        self.assertEqual(self._vus("sms.archive.thread", gest, None, fils), set(fils.ids))
        # Un gestionnaire qui n'a que A ne voit jamais B.
        self.assertEqual(self._vus("sms.archive.thread", self.gest_a, None, fils),
                         {self.fil_a.id, self.fil_sans.id})

    def test_messagerie_suit_les_societes_cochees(self):
        a, b = self.soc_a, self.soc_b
        self.assertEqual(self._fils(self.duo, a), {self.fil_a.id, self.fil_sans.id})
        self.assertEqual(self._fils(self.duo, b), {self.fil_b.id, self.fil_sans.id})
        self.assertEqual(self._fils(self.duo), {self.fil_a.id, self.fil_b.id, self.fil_sans.id})
        conv = self._thread(self.duo, b).get_conversation(self.fil_b.id)
        self.assertEqual([m["id"] for m in conv["messages"]], self.m_b.ids)

    def test_compteurs_suivent_les_societes_cochees(self):
        a, b = self.soc_a, self.soc_b
        resume = self._thread(self.duo, a).get_unread_summary()
        self.assertEqual(resume["total"], 2)
        self.assertEqual({t["id"] for t in resume["threads"]}, {self.fil_a.id, self.fil_sans.id})
        resume = self._thread(self.duo, b).get_unread_summary()
        self.assertEqual({t["id"] for t in resume["threads"]}, {self.fil_b.id, self.fil_sans.id})
        self.assertEqual(self._thread(self.duo).get_unread_summary()["total"], 3)

    def test_lignes_offertes_suivent_les_societes_cochees(self):
        a, b = self.soc_a, self.soc_b
        self.assertEqual({ln["id"] for ln in self._thread(self.duo, a).get_lines()}, {self.ligne_a.id})
        self.assertEqual({ln["id"] for ln in self._thread(self.duo, b).get_lines()}, {self.ligne_b.id})
        self.assertEqual({ln["id"] for ln in self._thread(self.duo).get_lines()},
                         {self.ligne_a.id, self.ligne_b.id})

    def test_tout_marquer_lu_respecte_les_societes_cochees(self):
        # Un message de B dans le fil de A (visible sous A) n'est pas marqué lu sous A.
        croise = self._recu(self.ligne_b, "+15145550980", "Sur la ligne B")
        self._thread(self.duo, self.soc_a).mark_all_read()
        self.env.invalidate_all()
        self.assertTrue(self.m_a.is_read)
        self.assertFalse(croise.is_read, "message de B dans un fil visible sous A : intouché")
        self.assertTrue(self.m_sans.is_read, "sans société : marqué lu partout")
        self.assertFalse(self.m_b.is_read, "la société cachée garde son non-lu")
        self.assertEqual(self._thread(self.duo, self.soc_b).get_unread_summary()["total"], 2)

    def test_fils_sans_ligne_visibles_quelle_que_soit_la_societe(self):
        for societes in (self.soc_a, self.soc_b, self.soc_a | self.soc_b, None):
            self.assertIn(self.fil_sans.id, self._fils(self.duo, societes))
            self.assertIn(self.m_sans.id, self._vus("sms.archive.message", self.duo, societes, self.m_sans))
        # Toujours sous les règles de propriétaire.
        self.assertFalse(self._vus("sms.archive.thread", self.mono, None, self.fil_sans))

    def test_usager_mono_societe_voit_toute_sa_ligne(self):
        mono = self.mono
        for societes in (None, self.soc_b):
            self.assertEqual(self._fils(mono, societes), {self.fil_m.id})
            Thread = self._thread(mono, societes)
            self.assertEqual(Thread.get_unread_summary()["total"], 1)
            self.assertEqual([ln["id"] for ln in Thread.get_lines()], [self.ligne_m.id])
        for societes in (None, self.soc_b):
            conv = self._thread(mono, societes).get_conversation(self.fil_m.id)
            self.assertEqual([m["id"] for m in conv["messages"]], self.m_m.ids)
        envoi = self.Msg.with_user(mono).action_send(self.ligne_m.id, "+15145550986", "Réponse")
        self.assertEqual(self.Msg.browse(envoi).company_id, self.soc_b)

    # ── Le partage et l'envoi ───────────────────────────────────────

    def test_partage_avec_un_usager_sans_la_societe_refuse(self):
        with self.assertRaises(ValidationError):
            self.ligne_a.write({"user_ids": [(4, self.mono.id)]})
        self.ligne_b.write({"user_ids": [(4, self.mono.id)]})
        self.assertIn(self.fil_b.id, self._fils(self.mono), "témoin : le partage valable montre le fil")
        with self.assertRaises(ValidationError):
            self.ligne_b.write({"company_id": self.soc_a.id})
        with self.assertRaises(ValidationError):
            self.ligne_b.write({"owner_id": self.gest_a.id})
        with self.assertRaises(ValidationError):
            self.env["sms.archive.line"].create({"label": "Ligne fictive refusée", "did": "5145550974",
                                                 "owner_id": self.mono.id, "company_id": self.soc_a.id})

    def test_envoi_refuse_depuis_une_societe_qu_on_n_a_pas(self):
        Msg = self.Msg.with_user(self.gest_a)
        with self.assertRaises(UserError):
            Msg.action_send(self.ligne_b.id, "+15145550987", "Depuis B")
        self.assertFalse(self.ligne_b._is_usable_by(self.gest_a))
        self.assertTrue(self.ligne_a._is_usable_by(self.gest_a), "témoin : sa société")
        self.assertTrue(self.ligne_b._is_usable_by(self.gest))

    # ── Les chemins hors de l'écran ─────────────────────────────────

    def test_livraison_locale_porte_la_societe_de_la_ligne_visee(self):
        Msg = self.Msg.with_user(self.duo).with_context(allowed_company_ids=self.soc_a.ids)
        sortant = self.Msg.browse(Msg.action_send(self.ligne_a.id, "+15145550971", "De A vers B"))
        self.assertEqual(sortant.delivery_state, "sent")
        self.assertEqual(self.envois, [], "livré en local, VOIP.ms n'est pas appelé")
        entrant = self.Msg.sudo().search([("voipms_id", "=", sortant.voipms_id + ":in")])
        self.assertEqual(len(entrant), 1)
        self.assertEqual(entrant.line_id, self.ligne_b)
        self.assertEqual(sortant.company_id, self.soc_a)
        self.assertEqual(entrant.company_id, self.soc_b)
        self.assertEqual(entrant.thread_id.company_id, self.soc_b)
        self.assertIn(entrant.thread_id.id, self._fils(self.duo, self.soc_b))
        self.assertNotIn(entrant.thread_id.id, self._fils(self.duo, self.soc_a))

    def test_le_bus_porte_la_societe_du_message(self):
        """La Messagerie s'en sert pour taire un message d'une société décochée."""
        envois = []
        Bus = type(self.env["bus.bus"])
        with patch.object(Bus, "_sendone", lambda self_, cible, genre, charge: envois.append(charge)):
            (self.m_a | self.m_b | self.m_sans)._notify_bus(kind="out")
        self.assertEqual([c["company_id"] for c in envois], [self.soc_a.id, self.soc_b.id, False])

    def test_migration_sur_des_donnees_semees(self):
        """Comme à la montée depuis 18.0.5.32.0 : les colonnes n'existent pas
        (retirées ici, dans la transaction de l'essai, défaite à la fin)."""
        spec = importlib.util.spec_from_file_location("bf_sms_archive_pre_33", MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        archive = self._recu(None, "+15145550980", "Archive dans le fil A", owner=self.duo)
        appel = self.env["call.archive.call"].sudo().create({
            "thread_id": self.fil_b.id, "call_hash": "appel-fictif-migration",
            "call_type": "incoming", "date": "2026-12-08 12:00:00"})
        lien_appel = self.env["sms.archive.link"].sudo().create(
            {"call_id": appel.id, "res_model": "res.partner", "res_id": self.partenaire.id})
        self.env.flush_all()
        cr = self.env.cr
        for table in migration.TABLES:
            cr.execute(f"ALTER TABLE {table} DROP COLUMN company_id")
        migration.migrate(cr, "18.0.5.32.0")
        self.env.invalidate_all()
        a, b = self.soc_a, self.soc_b
        # Générique : la société PRINCIPALE du propriétaire, même pour la ligne B
        # (un cas propre à un locataire se règle à la pose, pas ici).
        self.assertEqual(self.ligne_a.company_id, a)
        self.assertEqual(self.ligne_b.company_id, a)
        self.assertEqual(self.ligne_m.company_id, b, "usager à une seule société")
        self.assertEqual(self.fil_a.company_id, a)
        self.assertEqual(self.fil_b.company_id, a)
        self.assertEqual(self.fil_m.company_id, b)
        self.assertFalse(self.fil_sans.company_id, "sans ligne : sans société")
        self.assertFalse(self.m_sans.company_id)
        self.assertEqual(self.m_m.company_id, b)
        self.assertFalse(archive.company_id, "sans ligne : sans société, même dans le fil de A")
        self.assertEqual(self.m_b.mms_part_ids.company_id, a)
        self.assertEqual(self.lien_b.company_id, a)
        self.assertFalse(lien_appel.company_id, "rattachement d'un appel : sans société")
        # Rejouée après qu'une ligne a changé de société (ce que peut faire
        # une pose, en SQL) : la ligne garde la sienne, et tout ce qui en dépend suit.
        cr.execute("UPDATE sms_archive_line SET company_id = %s WHERE id = %s", (b.id, self.ligne_b.id))
        cr.execute("UPDATE sms_archive_thread SET company_id = %s WHERE id = %s", (b.id, self.fil_sans.id))
        cr.execute("UPDATE sms_archive_message SET company_id = %s WHERE id = %s", (b.id, archive.id))
        migration.migrate(cr, "18.0.5.32.0")
        self.env.invalidate_all()
        self.assertEqual(self.ligne_b.company_id, b)
        self.assertEqual(self.fil_b.company_id, b)
        self.assertEqual(self.m_b.company_id, b)
        self.assertEqual(self.m_b.mms_part_ids.company_id, b)
        self.assertEqual(self.lien_b.company_id, b)
        self.assertFalse(self.fil_sans.company_id, "un fil sans ligne n'a jamais de société")
        self.assertEqual(self.fil_a.company_id, a, "témoin : l'autre ligne ne bouge pas")
        self.assertFalse(archive.company_id, "un message sans ligne n'a jamais de société")

    # ── Import, société imposée, défaut de ligne, aperçu ─────────────

    def _par_fil(self, usager, societes):
        return {d["id"]: d for d in self._thread(usager, societes).get_messenger_threads()}

    def test_import_sous_une_societe_retrouve_les_fils_et_empreintes_d_une_autre(self):
        """Sous A seule, le fil B (société B) était caché à l'import : il le
        recréait et tombait sur UNIQUE(phone_normalized, owner_id). Le même SMS
        que m_b (empreinte cachée sous A) est un doublon, pas un second message."""
        date_b = int(self.m_b.date_sent_ms)
        xml = (
            "<?xml version='1.0' encoding='UTF-8'?>"
            '<smses count="2" backup_set="essai-societe">'
            f'<sms address="+15145550981" date="{date_b}" type="1" body="Bonjour B" contact_name=""/>'
            f'<sms address="+15145550981" date="{DATE_MS + 900}" type="1" body="Vieux texto" contact_name=""/>'
            "</smses>"
        ).encode()
        Wizard = self.env["sms.archive.import.wizard"].with_user(self.duo).with_context(
            allowed_company_ids=self.soc_a.ids)
        self.assertNotIn(self.fil_b.id, self._vus("sms.archive.thread", self.duo, self.soc_a, self.fil_b),
                         "témoin : sous A, le fil B est caché")
        wizard = Wizard.create({"file_data": base64.b64encode(xml), "file_name": "essai.xml"})
        wizard.action_import()
        self.assertIn("Duplicates skipped: 1", wizard.result_message)
        vieux = self.Msg.sudo().search([("thread_id", "=", self.fil_b.id), ("body", "=", "Vieux texto")])
        self.assertEqual(len(vieux), 1, "l'archive rejoint le fil existant")
        self.assertFalse(vieux.company_id)
        appels = (
            b'<?xml version="1.0" encoding="UTF-8"?><calls count="1" backup_set="essai-societe">'
            b'<call number="+15145550981" duration="42" date="1796000500000" type="2"'
            b' presentation="1" contact_name="(Unknown)" /></calls>'
        )
        wizard = Wizard.create({"file_data": base64.b64encode(appels), "file_name": "appels.xml"})
        wizard.action_import()
        appel = self.env["call.archive.call"].sudo().search([("thread_id", "=", self.fil_b.id)])
        self.assertEqual(len(appel), 1, "l'appel rejoint le fil existant")

    def test_la_societe_ne_s_ecrit_pas_hors_mode_sudo(self):
        """Ni sur le fil, ni sur le message, ni sur la pièce, ni sur le
        rattachement ; ni par écriture, ni à la création, ni par un défaut de
        contexte. Elle se change sur la ligne."""
        duo, b = self.duo, self.soc_b
        for rec in (self.m_a, self.fil_a, self.lien_a):
            for valeur in (b.id, False):
                with self.assertRaises(AccessError, msg=f"{rec._name} {valeur}"):
                    rec.with_user(duo).write({"company_id": valeur})
        with self.assertRaises(AccessError):
            self.m_b.mms_part_ids.with_user(self.gest).write({"company_id": self.soc_a.id})
        Link = self.env["sms.archive.link"].with_user(duo)
        autre = self.env["res.partner"].create({"name": "Autre fiche fictive"})
        vals = {"message_id": self.m_a.id, "res_model": "res.partner", "res_id": autre.id}
        with self.assertRaises(AccessError):
            Link.create(dict(vals, company_id=b.id))
        with self.assertRaises(AccessError):
            self.Thread.with_user(duo).create(
                {"phone_normalized": "+15145550979", "owner_id": duo.id, "company_id": b.id})
        lien = Link.with_context(default_company_id=b.id).create(vals)
        self.assertEqual(self._en_base("sms_archive_link", lien.id), self.soc_a.id,
                         "un défaut de contexte n'écrit pas la société")
        fil = self.Thread.with_user(duo).with_context(default_company_id=b.id).create(
            {"phone_normalized": "+15145550979", "owner_id": duo.id})
        self.assertIsNone(self._en_base("sms_archive_thread", fil.id))
        Msg = self.Msg.with_user(duo)
        texto = {"thread_id": fil.id, "owner_id": duo.id, "body": "Import fictif", "direction": "in",
                 "date_sent": "2026-12-09 12:00:00", "message_hash": "essai-societe-bis"}
        with self.assertRaises(AccessError):
            Msg.create(dict(texto, company_id=b.id))
        with self.assertRaises(AccessError):
            self.env["sms.archive.mms.part"].with_user(duo).create(
                {"message_id": self.m_a.id, "company_id": b.id})
        importe = Msg.with_context(default_company_id=b.id).create(texto)
        self.assertIsNone(self._en_base("sms_archive_message", importe.id))
        self.assertEqual(self._en_base("sms_archive_message", self.m_a.id), self.soc_a.id)
        self.assertEqual(self._en_base("sms_archive_thread", self.fil_a.id), self.soc_a.id)
        # Témoins : le reste s'écrit ; le mode sudo écrit la société.
        self.m_a.with_user(duo).write({"is_read": True})
        self.fil_a.with_user(duo).write({"is_pinned": True})
        self.m_a.sudo().write({"company_id": b.id})
        self.assertEqual(self._en_base("sms_archive_message", self.m_a.id), b.id)

    def test_fil_croise_visible_sous_la_societe_de_l_un_de_ses_messages(self):
        """Le même correspondant écrit à la ligne B dans le fil de A. Sous B,
        le fil paraît avec ce seul message ; badges, résumé, « marquer lu » ne
        comptent et ne touchent que le visible, propriétaire compris."""
        croise = self._recu(self.ligne_b, "+15145550980", "Sur la ligne B")
        a, b = self.soc_a, self.soc_b
        sous_b = self._par_fil(self.duo, b)
        self.assertIn(self.fil_a.id, sous_b)
        d = sous_b[self.fil_a.id]
        self.assertEqual((d["unread_count"], d["hidden_count"], d["is_mine"]), (1, 1, True))
        self.assertEqual(d["last_preview"], "Sur la ligne B")
        resume = self._thread(self.duo, b).get_unread_summary()
        par_fil = {t["id"]: t for t in resume["threads"]}
        self.assertEqual(par_fil[self.fil_a.id]["count"], 1)
        self.assertEqual(resume["total"], 3, "m_b, l'archive et le message croisé")
        self._thread(self.duo, b).mark_thread_read(self.fil_a.id)
        self.env.invalidate_all()
        self.assertTrue(croise.is_read)
        self.assertFalse(self.m_a.is_read, "le message de A n'est pas touché sous B")
        sous_a = self._par_fil(self.duo, a)[self.fil_a.id]
        self.assertEqual((sous_a["unread_count"], sous_a["hidden_count"]), (1, 1))
        self.assertEqual(sous_a["last_preview"], "Bonjour A")
        self._thread(self.duo, a).mark_thread_read(self.fil_a.id)
        self.env.invalidate_all()
        self.assertTrue(self.m_a.is_read)
        # Marquer non lu sous B ne touche que le message de B.
        self._thread(self.duo, b).messenger_set_thread_read(self.fil_a.id, False)
        self.env.invalidate_all()
        self.assertFalse(croise.is_read)
        self.assertTrue(self.m_a.is_read)
        # Gestionnaire : la règle seule (sans la Messagerie).
        self.assertIn(self.fil_a.id, self._vus("sms.archive.thread", self.gest, b, self.fil_a))

    def test_un_message_sans_societe_ne_rend_pas_visible_le_fil_d_une_societe_decochee(self):
        archive = self._recu(None, "+15145550981", "Archive non lue dans le fil B", owner=self.duo)
        a = self.soc_a
        self.assertIn(archive.id, self._vus("sms.archive.message", self.duo, a, archive),
                      "témoin : l'archive se lit comme message sous A")
        self.assertFalse(self._vus("sms.archive.thread", self.duo, a, self.fil_b))
        self.assertNotIn(self.fil_b.id, self._fils(self.duo, a))
        resume = self._thread(self.duo, a).get_unread_summary()
        self.assertNotIn(self.fil_b.id, {t["id"] for t in resume["threads"]})
        self.assertEqual(resume["total"], 2, "m_a et m_sans, pas l'archive du fil B")
        self._thread(self.duo, a).mark_all_read()
        self.env.invalidate_all()
        self.assertTrue(self.m_a.is_read)
        self.assertFalse(archive.is_read, "le fil caché garde son non-lu")

    def test_co_usager_ne_voit_un_fil_que_par_un_message_qu_il_lit(self):
        coll = new_test_user(self.env, login="coll_societe", groups=GROUPES, company_id=self.soc_a.id,
                             company_ids=[(6, 0, (self.soc_a | self.soc_b).ids)])
        self.ligne_b.write({"user_ids": [(4, coll.id)]})
        # Le correspondant du fil B (ligne partagée) écrit aussi à la ligne A, privée.
        prive = self._recu(self.ligne_a, "+15145550981", "Privé sur A")
        self.assertEqual(prive.thread_id, self.fil_b)
        a, b = self.soc_a, self.soc_b
        self.assertIn(self.fil_b.id, self._vus("sms.archive.thread", coll, a, self.fil_b),
                      "témoin : la règle du fil l'ouvre (un message de A)")
        self.assertNotIn(self.fil_b.id, self._fils(coll, a), "rien à y lire sous A")
        self.assertEqual(self._thread(coll, a).get_unread_summary()["total"], 0)
        d = self._par_fil(coll, b)[self.fil_b.id]
        self.assertEqual((d["unread_count"], d["hidden_count"], d["is_mine"]), (1, 1, False))
        # La propriétaire, sous A, le voit avec le message privé.
        self.assertIn(self.fil_b.id, self._fils(self.duo, a))

    def test_ligne_creee_sous_une_societe_cochee_qui_n_est_pas_la_principale(self):
        """La première société cochée du propriétaire ; sinon un message clair."""
        Line = self.env["sms.archive.line"].with_user(self.gest).with_context(
            allowed_company_ids=self.soc_b.ids)
        ligne = Line.create({"label": "Ligne fictive sous B", "did": "5145550976"})
        self.assertEqual(ligne.owner_id, self.gest)
        self.assertEqual(ligne.company_id, self.soc_b)
        with self.assertRaisesRegex(UserError, "not selected in the company switcher"):
            Line.create({"label": "Ligne fictive refusée", "did": "5145550977",
                         "owner_id": self.gest_a.id})
        with self.assertRaisesRegex(UserError, "not selected in the company switcher"):
            Line.create({"label": "Ligne fictive refusée", "did": "5145550977",
                         "company_id": self.soc_a.id})
        neuve = self.env["sms.archive.line"].with_user(self.gest).with_context(
            allowed_company_ids=(self.soc_b | self.soc_a).ids).create(
            {"label": "Ligne fictive A et B", "did": "5145550978"})
        self.assertEqual(neuve.company_id, self.soc_a, "témoin : la principale, cochée, d'abord")

    def test_tableau_de_bord_suit_les_societes_cochees(self):
        """Messages et fils comptés comme la Messagerie les montre."""
        self._recu(self.ligne_b, "+15145550980", "Sur la ligne B")
        D = self.env["sms.archive.dashboard"].with_user(self.duo)

        def lire(societes):
            if societes is not None:
                donnees = D.with_context(allowed_company_ids=societes.ids).get_dashboard_data()
            else:
                donnees = D.get_dashboard_data()
            return (donnees["kpis"]["messages"]["total"], donnees["kpis"]["threads"]["total"],
                    {c["id"] for c in donnees["top_contacts"]},
                    sum(m["received"] for m in donnees["monthly_sms"]))

        a, b = self.soc_a, self.soc_b
        self.assertEqual(lire(a), (2, 2, {self.fil_a.id, self.fil_sans.id}, 2))
        self.assertEqual(lire(b), (3, 3, {self.fil_a.id, self.fil_b.id, self.fil_sans.id}, 3))
        self.assertEqual(lire(None), (4, 3, {self.fil_a.id, self.fil_b.id, self.fil_sans.id}, 4))

    def test_apercu_suit_les_societes_cochees_dans_une_meme_transaction(self):
        """Le champ non stocké ne sert pas l'aperçu d'une sélection à l'autre."""
        self._recu(self.ligne_b, "+15145550980", "Sur la ligne B")
        fil = self.fil_a.with_user(self.duo)
        self.assertEqual(fil.with_context(allowed_company_ids=self.soc_b.ids).last_message_preview,
                         "Sur la ligne B")
        self.assertEqual(fil.with_context(allowed_company_ids=self.soc_a.ids).last_message_preview,
                         "Bonjour A")

    def test_pont_des_carnets_usager_mono_societe(self):
        if "bf.dav.addressbook" not in self.env or not hasattr(self.Thread, "messenger_add_to_book"):
            self.skipTest("pont bf_sms_dav absent")
        carnet = self.env["bf.dav.addressbook"].sudo().create(
            {"name": "Carnet fictif M", "owner_id": self.mono.id})
        fil = self.Thread._get_or_create("+15145550984", self.mono.id, line_id=self.ligne_m.id)
        self.assertEqual(fil.company_id, self.soc_b)
        uid = "essai-societe-carte"
        vcard = "\r\n".join(["BEGIN:VCARD", "VERSION:3.0", f"UID:{uid}", "FN:Amie Fictive",
                             "TEL:+1 514 555-0984", "END:VCARD"]) + "\r\n"
        self.env["bf.dav.card"].sudo().create({"book_id": carnet.id, "uid": uid, "href": uid + ".vcf",
                                               "name": "Amie Fictive", "vcard": vcard})
        fil.invalidate_recordset(["contact_name"])
        self.assertEqual(fil.contact_name, "Amie Fictive", "l'écouteur nomme le fil de la société B")
        autre = self.Thread._get_or_create("+15145550985", self.mono.id, line_id=self.ligne_m.id)
        res = self.Thread.with_user(self.mono).messenger_add_to_book(autre.id, carnet.id, "Ami Fictif")
        self.assertTrue(res["named"])
        self.assertEqual(res["thread"]["id"], autre.id)


    # ── Fil caché, tableau de bord, ligne du fil, société absente ───

    def test_gestionnaire_n_ouvre_ni_ne_marque_un_fil_cache_par_le_selecteur(self):
        """Le gestionnaire sortait tôt du contrôle de la Messagerie ; sous A,
        il ouvrait le fil B par son id et en marquait lues les archives."""
        archive = self._recu(None, "+15145550981", "Archive non lue du fil B", owner=self.duo)
        self.assertEqual(archive.thread_id, self.fil_b)
        sous_a = self._thread(self.gest, self.soc_a)
        gestes = {
            "get_conversation": lambda T: T.get_conversation(self.fil_b.id),
            "mark_thread_read": lambda T: T.mark_thread_read(self.fil_b.id),
            "messenger_set_thread_read": lambda T: T.messenger_set_thread_read(self.fil_b.id, True),
            "messenger_task_targets": lambda T: T.messenger_task_targets(self.fil_b.id),
            "messenger_toggle_pin": lambda T: T.messenger_toggle_pin(self.fil_b.id),
        }
        for nom, geste in gestes.items():
            with self.assertRaises(AccessError, msg=nom):
                geste(sous_a)
        # Le refus tient sur la requête des règles, même si leur évaluation en
        # Python (check_access) laissait passer.
        with patch.object(type(self.Thread), "check_access", lambda *a, **k: None):
            with self.assertRaises(AccessError, msg="refus du SQL seul"):
                sous_a.get_conversation(self.fil_b.id)
        self.env.invalidate_all()
        self.assertFalse(archive.is_read, "l'archive du fil caché reste non lue")
        self.assertFalse(self.m_b.is_read)
        # Témoins : sous A, le fil A s'ouvre ; sous B, le fil B s'ouvre, tout entier.
        sous_a.get_conversation(self.fil_a.id)
        conv = self._thread(self.gest, self.soc_b).get_conversation(self.fil_b.id)
        self.assertEqual({m["id"] for m in conv["messages"]}, {self.m_b.id, archive.id})
        # Le propriétaire non gestionnaire, sous A : refusé lui aussi (comme avant).
        with self.assertRaises(AccessError):
            self._thread(self.duo, self.soc_a).get_conversation(self.fil_b.id)

    def test_tableau_de_bord_ne_compte_pas_les_archives_des_fils_caches(self):
        """Tuiles et graphique mensuel ne comptent un message que dans un fil
        visible, comme le compte de fils et les dix contacts."""
        self._recu(None, "+15145550981", "Archive du fil B", owner=self.duo)
        D = self.env["sms.archive.dashboard"].with_user(self.duo)

        def lire(societes):
            donnees = D.with_context(allowed_company_ids=societes.ids).get_dashboard_data()
            return (donnees["kpis"]["messages"]["total"],
                    sum(m["received"] for m in donnees["monthly_sms"]))

        self.assertEqual(lire(self.soc_a), (2, 2), "m_a et m_sans, pas l'archive du fil B")
        self.assertEqual(lire(self.soc_b), (3, 3), "m_b, l'archive du fil B et m_sans")
        self.assertEqual(lire(self.soc_a | self.soc_b), (4, 4))

    def test_la_ligne_d_un_fil_est_une_ligne_que_son_proprietaire_emploie(self):
        """Hors mode sudo, un fil ne se pose que sur une ligne que son
        propriétaire peut employer (sa société en dépend) ; ni à l'écriture, ni à la
        création, ni par un défaut de contexte ; sa ligne ne se retire pas."""
        duo, Thread = self.duo, self.Thread.with_user(self.duo)
        with self.assertRaises(AccessError, msg="la ligne d'un autre usager"):
            self.fil_sans.with_user(duo).write({"line_id": self.ligne_m.id})
        with self.assertRaises(AccessError, msg="création sur la ligne d'un autre"):
            Thread.create({"phone_normalized": "+15145550990", "line_id": self.ligne_m.id})
        with self.assertRaises(AccessError, msg="défaut de contexte"):
            Thread.with_context(default_line_id=self.ligne_m.id).create(
                {"phone_normalized": "+15145550990"})
        with self.assertRaises(AccessError, msg="retirer la ligne change la société"):
            self.fil_a.with_user(duo).write({"line_id": False})
        with self.assertRaises(AccessError, msg="gestionnaire : ligne que la propriétaire n'emploie pas"):
            self.fil_m.with_user(self.gest).write({"line_id": self.ligne_a.id})
        self.assertFalse(self._en_base("sms_archive_thread", self.fil_sans.id))
        self.assertEqual(self._en_base("sms_archive_thread", self.fil_m.id), self.soc_b.id)
        # Témoins : ses propres lignes, la même ligne réécrite, un fil sans ligne,
        # un gestionnaire pour la propriétaire, le mode sudo.
        self.fil_a.with_user(duo).write({"line_id": self.ligne_a.id})
        neuf = Thread.create({"phone_normalized": "+15145550991", "line_id": self.ligne_b.id})
        self.assertEqual(self._en_base("sms_archive_thread", neuf.id), self.soc_b.id)
        importe = Thread.create({"phone_normalized": "+15145550992"})
        self.assertIsNone(self._en_base("sms_archive_thread", importe.id))
        self.fil_sans.with_user(duo).write({"line_id": self.ligne_b.id})
        self.assertEqual(self._en_base("sms_archive_thread", self.fil_sans.id), self.soc_b.id)
        self.fil_a.with_user(self.gest).write({"line_id": self.ligne_b.id})
        self.assertEqual(self._en_base("sms_archive_thread", self.fil_a.id), self.soc_b.id)
        self.fil_m.sudo().write({"line_id": False})
        self.assertIsNone(self._en_base("sms_archive_thread", self.fil_m.id))

    def test_ligne_dans_une_societe_qu_on_n_a_pas_le_dit(self):
        """Une société que l'on n'a pas ne se coche pas ; le message le dit."""
        with self.assertRaisesRegex(UserError, "do not have access to"):
            self.env["sms.archive.line"].with_user(self.gest_a).create(
                {"label": "Ligne fictive hors société", "did": "5145550993",
                 "company_id": self.soc_b.id})
        with self.assertRaisesRegex(UserError, "not selected in the company switcher"):
            self.env["sms.archive.line"].with_user(self.gest).with_context(
                allowed_company_ids=self.soc_a.ids).create(
                {"label": "Ligne fictive non cochée", "did": "5145550993",
                 "company_id": self.soc_b.id})

@tagged("bf_sms_archive", "sms_societe", "post_install", "-at_install")
class TestSocieteHorsEcran(_Semis, HttpCase):
    """Webhook, API mobile et XML-RPC : aucun contexte de sociétés."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _semer(cls)
        cls.appareil = cls.env["sms.archive.mobile.device"]._issue(cls.duo.id, name="Banc")
        cls.appareil_m = cls.env["sms.archive.mobile.device"]._issue(cls.mono.id, name="Banc M")

    def _get(self, appareil, route, **params):
        reponse = self.url_open(
            f"{BASE}/{route}?{urlencode(params)}",
            headers={"Authorization": f"Bearer {appareil.device_token}"})
        self.assertEqual(reponse.status_code, 200, reponse.text)
        return reponse.json()

    def test_webhook_porte_la_societe_de_la_ligne(self):
        url = ("/bf_sms_archive/api/voipms/sms?token=jeton-fictif-societe"
               "&to=5145550971&from=5145550988&message=Bonjour&id=97100001"
               "&date=2026-12-08%2012:00:00&media=")
        reponse = self.url_open(url, timeout=30)
        self.assertEqual(reponse.text, "ok")
        message = self.env["sms.archive.message"].sudo().search([("voipms_id", "=", "97100001")])
        self.assertEqual(len(message), 1)
        self.assertEqual(message.company_id, self.soc_b)
        self.assertEqual(message.thread_id.company_id, self.soc_b)

    def test_api_mobile_voit_toutes_les_societes_de_l_usager(self):
        fils = {t["id"] for t in self._get(self.appareil, "threads")["threads"]}
        self.assertEqual(fils, {self.fil_a.id, self.fil_b.id, self.fil_sans.id})
        config = self._get(self.appareil, "config")
        self.assertEqual({ln["id"] for ln in config["lines"]}, {self.ligne_a.id, self.ligne_b.id})
        self.assertEqual(config["unread"]["total"], 3)
        conv = self._get(self.appareil, "conversation", thread_id=self.fil_b.id)
        self.assertEqual([m["id"] for m in conv["messages"]], self.m_b.ids)
        self.assertIsInstance(self._get(self.appareil, "contacts", q="Fiche")["contacts"], list)
        with patch.object(type(self.env["sms.archive.voipms"]), "_voipms_send_sms",
                          lambda *a: "97200001"):
            reponse = self.url_open(
                f"{BASE}/send",
                data=json.dumps({"phone": "+15145550989", "line_id": self.ligne_b.id, "body": "Depuis B"}),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {self.appareil.device_token}"})
        corps = reponse.json()
        self.assertTrue(corps.get("ok"), corps)
        self.assertEqual(self.env["sms.archive.message"].browse(corps["message"]["id"]).company_id, self.soc_b)
        # L'usager à une seule société voit toute sa ligne.
        fils_m = {t["id"] for t in self._get(self.appareil_m, "threads")["threads"]}
        self.assertEqual(fils_m, {self.fil_m.id})

    def test_xmlrpc_voit_toutes_les_societes_de_l_usager(self):
        fils = (self.fil_a | self.fil_b | self.fil_m | self.fil_sans).ids
        vus = self.xmlrpc_object.execute(
            self.env.cr.dbname, self.duo.id, "duo_societe",
            "sms.archive.thread", "search", [("id", "in", fils)])
        self.assertEqual(set(vus), {self.fil_a.id, self.fil_b.id, self.fil_sans.id})
        vus = self.xmlrpc_object.execute(
            self.env.cr.dbname, self.gest.id, "gest_societe",
            "sms.archive.message", "search_count", [("thread_id", "in", fils)])
        self.assertEqual(vus, 4)
