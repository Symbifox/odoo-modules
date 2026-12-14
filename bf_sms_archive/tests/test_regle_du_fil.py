"""La règle multi-sociétés du fil, réécrite sans changer de sens
(18.0.5.34.0).

Avant : ``('message_ids.company_id', 'in', company_ids)``. La recherche la
traduit en SQL, mais la LECTURE d'un fil (``fetch`` → ``check_access`` →
``_check_access`` → ``filtered_domain``) l'évaluait en Python : tous les
messages des fils lus, puis leur société, un par un. Après :
``('message_company_ids', 'in', company_ids)``, un champ non stocké calculé en
une requête par lot de fils, dont la recherche rend la feuille d'avant.

Les essais comparent, sur les mêmes données et dans la même transaction, la
règle réécrite et la règle de la 33.0 (remise le temps d'une lecture), par la
recherche (SQL) ET par ``_filtered_access`` (Python, la voie de la lecture) :
les quatre ensembles de fils lisibles doivent être égaux, pour chaque usager
du semis et sous chaque sélection de sociétés, puis après chaque chemin
d'écriture (le cache du champ doit suivre sans qu'on le vide). Données
fictives : 555-0950 à 555-0959, sociétés et usagers d'essai.
"""

import base64
from contextlib import contextmanager
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

GROUPES = "base.group_user,bf_sms_archive.group_sms_user"
GESTION = "base.group_user,bf_sms_archive.group_sms_manager"
DATE_MS = 1798000000000  # une date fixe, fictive
REGLE_33 = ("['|', '|', ('company_id', '=', False), ('company_id', 'in', company_ids), "
            "('message_ids.company_id', 'in', company_ids)]")


@tagged("bf_sms_archive", "sms_societe", "post_install", "-at_install")
class TestRegleDuFilReecrite(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.soc_a = env["res.company"].create({"name": "Société fictive A règle"})
        cls.soc_b = env["res.company"].create({"name": "Société fictive B règle"})
        a, b = cls.soc_a, cls.soc_b

        def usager(login, groupes, principale, societes):
            return new_test_user(
                env, login=login, groups=groupes, company_id=principale.id,
                company_ids=[(6, 0, societes.ids)])

        cls.duo = usager("duo_regle", GROUPES, a, a | b)
        cls.coll = usager("coll_regle", GROUPES, a, a | b)
        cls.gest = usager("gest_regle", GESTION, a, a | b)
        cls.gest_a = usager("gesta_regle", GESTION, a, a)
        cls.mono = usager("mono_regle", GROUPES, b, b)
        Line = env["sms.archive.line"]
        cls.ligne_a = Line.create({"label": "Ligne fictive A règle", "did": "5145550957",
                                   "owner_id": cls.duo.id, "company_id": a.id,
                                   "user_ids": [(6, 0, cls.coll.ids)]})
        cls.ligne_b = Line.create({"label": "Ligne fictive B règle", "did": "5145550958",
                                   "owner_id": cls.duo.id, "company_id": b.id})
        cls.ligne_m = Line.create({"label": "Ligne fictive M règle", "did": "5145550959",
                                   "owner_id": cls.mono.id, "company_id": b.id})
        cls._n = 0
        cls.m_a = cls._recu(cls.ligne_a, "+15145550950")
        cls.fil_a = cls.m_a.thread_id
        # Fil croisé : ouvert sur A, un texto reçu sur B, une archive sans ligne.
        cls.m_croise_a = cls._recu(cls.ligne_a, "+15145550951")
        cls.fil_croise = cls.m_croise_a.thread_id
        cls.m_croise_b = cls._recu(cls.ligne_b, "+15145550951")
        cls.m_croise_sans = cls._recu(None, "+15145550951")
        cls.fil_b = cls._recu(cls.ligne_b, "+15145550952").thread_id
        cls.fil_sans = cls._recu(None, "+15145550953").thread_id
        cls.fil_m = cls._recu(cls.ligne_m, "+15145550954", owner=cls.mono).thread_id
        cls.fil_confidentiel = cls._recu(cls.ligne_a, "+15145550955").thread_id
        cls.fil_confidentiel.write({"is_hidden": True})
        # Fil de A où le seul message de B est SORTANT (synchronisé par le sondeur).
        cls.fil_sortant = cls._recu(cls.ligne_a, "+15145550956").thread_id
        cls._recu(cls.ligne_b, "+15145550956", direction="out")
        cls.Thread = env["sms.archive.thread"]
        cls.Msg = env["sms.archive.message"]
        cls.nos_fils = (cls.fil_a | cls.fil_croise | cls.fil_b | cls.fil_sans | cls.fil_m
                        | cls.fil_confidentiel | cls.fil_sortant)
        cls.regle = env.ref("bf_sms_archive.sms_thread_rule_company")
        cls.CAS = [(cls.duo, a | b), (cls.duo, a), (cls.duo, b), (cls.coll, a | b), (cls.coll, a),
                   (cls.coll, b), (cls.gest, a | b), (cls.gest, a), (cls.gest, b), (cls.gest_a, a),
                   (cls.mono, b)]

    @classmethod
    def _recu(cls, ligne, de, direction="in", owner=None):
        """Un texto par le chemin du webhook et du sondeur (sudo) ; sans ligne : un import."""
        cls._n += 1
        rec, created = cls.env["sms.archive.message"].sudo()._ingest_one(
            phone_raw=de, owner_id=(owner or cls.duo).id, direction=direction,
            body="Texte fictif règle %d" % cls._n, date_ms=DATE_MS + cls._n,
            batch_id="essai-regle" if ligne else "import-regle",
            line_id=ligne.id if ligne else None, is_read=False,
        )
        assert created
        return rec

    # ── Outils ──────────────────────────────────────────────────────

    def _vus(self, usager, societes, sql_d_abord=True):
        """(par la recherche SQL, par _filtered_access en Python) : nos fils lisibles.

        L'ordre compte juste après une écriture : la première des deux lectures
        trouve les sociétés de messages encore en attente d'écriture en base,
        et doit les y vider elle-même (la seconde profiterait de son vidage)."""
        T = self.Thread.with_user(usager).with_context(
            allowed_company_ids=societes.ids, active_test=False)

        def sql():
            return set(T.search([("id", "in", self.nos_fils.ids)]).ids)

        def python():
            return set(T.browse(self.nos_fils.ids)._filtered_access("read").ids)

        if sql_d_abord:
            s = sql()
            return s, python()
        p = python()
        return sql(), p

    @contextmanager
    def _regle_33(self):
        """La règle de la 33.0, le temps d'une lecture (``write`` d'ir.rule vide ses caches)."""
        nouvelle = self.regle.domain_force
        self.regle.sudo().write({"domain_force": REGLE_33})
        try:
            yield
        finally:
            self.regle.sudo().write({"domain_force": nouvelle})

    def _equivalence(self, cas=None, sql_d_abord=True):
        """Pour chaque (usager, sociétés) : règle réécrite et règle 33.0, en SQL
        et en Python, les quatre égales. Rend {(login, sociétés): fils}.
        La règle réécrite se lit d'abord (l'ordre décide qui vide les écritures
        en attente : voir ``_vus``)."""
        rendu = {}
        for usager, societes in cas or self.CAS:
            sql, python = self._vus(usager, societes, sql_d_abord)
            with self._regle_33():
                sql_33, python_33 = self._vus(usager, societes)
            quoi = "%s sous %s" % (usager.login, societes.mapped("name"))
            self.assertEqual(python, sql, "réécrite : Python = SQL, " + quoi)
            self.assertEqual(sql, sql_33, "SQL : réécrite = 33.0, " + quoi)
            self.assertEqual(python, python_33, "Python : réécrite = 33.0, " + quoi)
            rendu[(usager.login, tuple(societes.ids))] = sql
        return rendu

    def _ids(self, *fils):
        return {f.id for f in fils}

    # ── Mêmes fils visibles, avant et après ─────────────────────────

    def test_memes_fils_visibles_avant_apres_pour_chaque_usager(self):
        """Propriétaire, collègue de la ligne partagée, gestionnaire (deux
        sociétés, puis une), usagère mono-société, sous chaque sélection ; les
        attendus sont écrits à la main pour les cas qui portent la règle."""
        a, b = self.soc_a, self.soc_b
        vus = self._equivalence()
        duo, coll, gest = self.duo.login, self.coll.login, self.gest.login
        self.assertEqual(vus[(duo, tuple(a.ids))], self._ids(
            self.fil_a, self.fil_croise, self.fil_sans, self.fil_confidentiel, self.fil_sortant))
        self.assertEqual(vus[(duo, tuple(b.ids))], self._ids(
            self.fil_croise, self.fil_b, self.fil_sans, self.fil_sortant),
            "sous B : le fil croisé par un texto reçu, le fil d'un SORTANT de B, l'archive sans société")
        self.assertEqual(vus[(coll, tuple(a.ids))], self._ids(
            self.fil_a, self.fil_croise, self.fil_sortant), "jamais le confidentiel ni l'archive privée")
        self.assertEqual(vus[(coll, tuple(b.ids))], self._ids(self.fil_croise, self.fil_sortant))
        self.assertEqual(vus[(gest, tuple(a.ids))], self._ids(
            self.fil_a, self.fil_croise, self.fil_sans, self.fil_confidentiel, self.fil_sortant))
        self.assertEqual(vus[(gest, tuple((a | b).ids))], set(self.nos_fils.ids))
        self.assertEqual(vus[(self.gest_a.login, tuple(a.ids))], vus[(gest, tuple(a.ids))])
        self.assertEqual(vus[(self.mono.login, tuple(b.ids))], self._ids(self.fil_m))

    def test_deux_societes_puis_une_dans_la_meme_transaction(self):
        """Le champ ne dépend pas des sociétés cochées, la règle si : lu sous
        A et B, puis sous A seule, puis sous B seule, le fil B paraît, part,
        revient ; le fil croisé reste."""
        a, b = self.soc_a, self.soc_b
        cas = [(self.duo, a | b), (self.duo, a), (self.duo, b), (self.duo, a | b)]
        vus = self._equivalence(cas)
        self.assertIn(self.fil_b.id, vus[(self.duo.login, tuple((a | b).ids))])
        self.assertNotIn(self.fil_b.id, vus[(self.duo.login, tuple(a.ids))])
        self.assertIn(self.fil_b.id, vus[(self.duo.login, tuple(b.ids))])
        for societes in (a | b, a, b):
            self.assertIn(self.fil_croise.id, vus[(self.duo.login, tuple(societes.ids))])

    def test_le_champ_rend_les_societes_des_messages(self):
        """Toutes lignes et tous sens confondus, sans les archives sans société.
        Témoin : un fil sans message d'aucune société rend vide."""
        champ = self.Thread.sudo().browse
        self.assertEqual(champ(self.fil_croise.id).message_company_ids, self.soc_a | self.soc_b)
        self.assertEqual(champ(self.fil_sortant.id).message_company_ids, self.soc_a | self.soc_b)
        self.assertEqual(champ(self.fil_b.id).message_company_ids, self.soc_b)
        self.assertFalse(champ(self.fil_sans.id).message_company_ids)

    # ── Chaque chemin d'écriture : le champ suit dans la transaction ──

    def test_texto_recu_sur_une_autre_ligne_ouvre_le_fil(self):
        """Webhook et sondeur (_ingest_one, sudo) : un texto reçu sur B dans le
        fil de A le rend visible sous B, aussitôt (cache réchauffé avant)."""
        avant = self._equivalence()
        self.assertNotIn(self.fil_a.id, avant[(self.duo.login, tuple(self.soc_b.ids))])
        m = self._recu(self.ligne_b, "+15145550950")
        self.assertEqual(m.thread_id, self.fil_a)
        apres = self._equivalence(sql_d_abord=True)
        self.assertIn(self.fil_a.id, apres[(self.duo.login, tuple(self.soc_b.ids))])
        self.assertIn(self.fil_a.id, apres[(self.coll.login, tuple(self.soc_b.ids))])

    def test_envoi_depuis_une_autre_ligne_ouvre_le_fil(self):
        """Envoi (action_send, VOIP.ms simulé) depuis la ligne B vers le
        correspondant du fil A : le sortant de B l'ouvre sous B."""
        self._equivalence()
        Voipms = type(self.env["sms.archive.voipms"])
        with patch.object(Voipms, "_voipms_send_sms", lambda *a, **k: "97009501"):
            envoi = self.Msg.with_user(self.duo).with_context(
                allowed_company_ids=self.soc_b.ids).action_send(self.ligne_b.id, "+15145550950", "Réponse fictive")
        self.assertEqual(self.Msg.browse(envoi).thread_id, self.fil_a)
        apres = self._equivalence()
        self.assertIn(self.fil_a.id, apres[(self.duo.login, tuple(self.soc_b.ids))])

    def test_livraison_locale_entre_societes(self):
        """Livraison locale (ligne A vers le numéro de la ligne M, société B) :
        un fil neuf de chaque côté ; mêmes fils visibles avant et après."""
        self._equivalence()
        Voipms = type(self.env["sms.archive.voipms"])
        with patch.object(Voipms, "_voipms_send_sms", lambda *a, **k: "97009502"):
            envoi = self.Msg.with_user(self.duo).with_context(
                allowed_company_ids=self.soc_a.ids).action_send(self.ligne_a.id, "+15145550959", "Local fictif")
        sortant = self.Msg.browse(envoi)
        entrant = self.Msg.sudo().search([("voipms_id", "=", sortant.voipms_id + ":in")])
        self.assertEqual(len(entrant), 1, "livré en local")
        self.nos_fils |= sortant.thread_id | entrant.thread_id
        apres = self._equivalence(self.CAS + [(self.mono, self.soc_b)])
        self.assertIn(entrant.thread_id.id, apres[(self.mono.login, tuple(self.soc_b.ids))])
        self.assertNotIn(sortant.thread_id.id, apres[(self.duo.login, tuple(self.soc_b.ids))])

    def test_message_deplace_d_un_fil_a_l_autre(self):
        """Le texto de B passe du fil croisé au fil A : le fil croisé quitte B,
        le fil A y entre."""
        self._equivalence()
        self.m_croise_b.sudo().write({"thread_id": self.fil_a.id})
        apres = self._equivalence(sql_d_abord=False)
        sous_b = apres[(self.duo.login, tuple(self.soc_b.ids))]
        self.assertNotIn(self.fil_croise.id, sous_b)
        self.assertIn(self.fil_a.id, sous_b)

    def test_message_supprime(self):
        self._equivalence()
        self.m_croise_b.sudo().unlink()
        apres = self._equivalence()
        self.assertNotIn(self.fil_croise.id, apres[(self.duo.login, tuple(self.soc_b.ids))])
        self.assertIn(self.fil_croise.id, apres[(self.duo.login, tuple(self.soc_a.ids))], "témoin")

    def test_message_qui_change_de_ligne(self):
        self._equivalence()
        self.m_croise_b.sudo().write({"line_id": self.ligne_a.id})
        apres = self._equivalence(sql_d_abord=True)
        self.assertNotIn(self.fil_croise.id, apres[(self.duo.login, tuple(self.soc_b.ids))])

    def test_ligne_qui_change_de_societe(self):
        """La société d'une ligne change (fiche de la ligne, gestionnaire) : ses
        messages suivent (calcul stocké), et les fils où ils sont aussi."""
        self._equivalence()
        self.ligne_b.sudo().write({"company_id": self.soc_a.id})
        apres = self._equivalence(sql_d_abord=False)
        sous_b = apres[(self.duo.login, tuple(self.soc_b.ids))]
        self.assertNotIn(self.fil_croise.id, sous_b)
        self.assertNotIn(self.fil_sortant.id, sous_b)
        self.assertNotIn(self.fil_b.id, sous_b)
        self.assertEqual(sous_b, self._ids(self.fil_sans), "il ne reste que l'archive sans société")

    def test_import_d_une_archive(self):
        """Assistant d'import (sous A seule) : l'archive importée dans le fil B
        reste sans société, le fil B reste caché sous A."""
        self._equivalence()
        xml = (
            "<?xml version='1.0' encoding='UTF-8'?>"
            '<smses count="1" backup_set="essai-regle">'
            f'<sms address="+15145550952" date="{DATE_MS + 900}" type="1" body="Vieux texto fictif" contact_name=""/>'
            "</smses>"
        ).encode()
        Wizard = self.env["sms.archive.import.wizard"].with_user(self.duo).with_context(
            allowed_company_ids=self.soc_a.ids)
        Wizard.create({"file_data": base64.b64encode(xml), "file_name": "essai-regle.xml"}).action_import()
        archive = self.Msg.sudo().search([("thread_id", "=", self.fil_b.id), ("body", "=", "Vieux texto fictif")])
        self.assertEqual(len(archive), 1)
        apres = self._equivalence()
        self.assertNotIn(self.fil_b.id, apres[(self.duo.login, tuple(self.soc_a.ids))])

    def test_ecriture_sql_relue_a_la_transaction_suivante(self):
        """SQL brut (migration, script de pose) : le champ n'est pas stocké, il
        se relit de la table ; la requête suivante (cache vidé) voit la société."""
        self._equivalence()
        self.env.flush_all()
        self.env.cr.execute("UPDATE sms_archive_message SET company_id = %s WHERE id = %s",
                            (self.soc_b.id, self.m_a.id))
        self.env.invalidate_all()
        apres = self._equivalence()
        self.assertIn(self.fil_a.id, apres[(self.duo.login, tuple(self.soc_b.ids))])

    # ── La forme : ce qui a changé, et seulement cela ───────────────

    def test_la_lecture_ne_deplie_plus_les_messages(self):
        """Lire des fils sous les règles ne charge plus un seul message. Témoin :
        sous la règle de la 33.0, la même lecture les charge tous."""
        Msg, Thread = self.Msg, self.Thread

        def lire():
            self.env.invalidate_all()
            Thread.with_user(self.gest).with_context(allowed_company_ids=self.soc_a.ids).browse(
                self.nos_fils.ids)._filtered_access("read")
            return self.env.cache.get_records(Msg, Msg._fields["company_id"])

        self.assertFalse(lire(), "aucune société de message lue en Python")
        with self._regle_33():
            self.assertTrue(lire(), "témoin : la règle de la 33.0 les lit")

    def test_la_recherche_du_champ_garde_le_sens_de_la_regle(self):
        """« in » et « = » seulement : en SQL et en Python, ils disent la même
        chose ; une négation ou « = False » s'y diraient autrement."""
        T = self.Thread.sudo().with_context(active_test=False)
        nos = [("id", "in", self.nos_fils.ids)]
        self.assertEqual(T.search(nos + [("message_company_ids", "in", self.soc_b.ids)]),
                         self.fil_croise | self.fil_b | self.fil_sortant | self.fil_m)
        self.assertEqual(T.search(nos + [("message_company_ids", "=", self.soc_b.id)]),
                         self.fil_croise | self.fil_b | self.fil_sortant | self.fil_m)
        for operateur, valeur in (("not in", self.soc_b.ids), ("!=", self.soc_b.id), ("=", False)):
            with self.subTest(operateur=operateur, valeur=valeur), self.assertRaises(UserError):
                T.search(nos + [("message_company_ids", operateur, valeur)])

    def test_un_usager_ne_lit_pas_le_champ(self):
        """Il ne sert qu'à la règle : un usager SMS (gestionnaire compris) ne lit
        pas par RPC les sociétés de messages qu'il ne lit pas. Témoin : sudo."""
        for usager in (self.duo, self.gest):
            with self.subTest(usager=usager.login), self.assertRaises(AccessError):
                self.Thread.with_user(usager).browse(self.fil_croise.id).read(["message_company_ids"])
        self.assertTrue(self.Thread.sudo().browse(self.fil_croise.id).read(["message_company_ids"]))

    def test_invariant_sur_toute_la_base(self):
        """Sur TOUS les fils de la base (les données réelles d'une base d'essai) : le champ = les
        sociétés des messages lues par l'ORM, et, pour chaque société, la
        recherche SQL de la feuille = son évaluation Python d'avant."""
        T = self.Thread.sudo().with_context(active_test=False)
        tous = T.search([])
        ecarts = [f.id for f in tous if f.message_company_ids != f.message_ids.company_id]
        self.assertEqual(ecarts, [], "champ ≠ sociétés des messages")
        for societe in self.env["res.company"].sudo().search([]):
            with self.subTest(societe=societe.id):
                sql = T.search([("message_company_ids", "in", societe.ids)])
                python = tous.filtered_domain([("message_ids.company_id", "in", societe.ids)])
                self.assertEqual(set(sql.ids), set(python.ids))
