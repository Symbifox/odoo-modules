"""Les colonnes « Non lus » et « Messages » des vues de gestion suivent le
sélecteur de société (18.0.5.34.0).

Avant : la liste et la fiche des conversations lisaient ``unread_count`` et
``message_count``, agrégats STOCKÉS de tout le fil : un fil croisé (messages
de deux lignes de deux sociétés) affichait sous la société A seule les non-lus
de la société B, en gras, et le filtre « Non lus » le gardait. Désormais :
``visible_unread_count`` et ``visible_message_count``, calculés pour qui lit,
sous ses règles et ses sociétés cochées (la frontière de la Messagerie : un
message prend la société de SA ligne, un message sans société se voit
partout), recherchables (filtre « Non lus »), non triables.

Chaque essai lit le compte RENDU à l'usager, sous une sélection donnée, et un
témoin (l'agrégat stocké, qui compte tout le fil) dit que la différence vient
bien du sélecteur. Données fictives : 555-0940 à 555-0944, sociétés et usagers
d'essai.
"""

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

GROUPES = "base.group_user,bf_sms_archive.group_sms_user"
GESTION = "base.group_user,bf_sms_archive.group_sms_manager"
DATE_MS = 1797000000000  # une date fixe, fictive


@tagged("bf_sms_archive", "sms_societe", "post_install", "-at_install")
class TestColonnesSuiventLeSelecteur(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.soc_a = env["res.company"].create({"name": "Société fictive A colonnes"})
        cls.soc_b = env["res.company"].create({"name": "Société fictive B colonnes"})
        a, b = cls.soc_a, cls.soc_b

        def usager(login, groupes, principale, societes):
            return new_test_user(
                env, login=login, groups=groupes, company_id=principale.id,
                company_ids=[(6, 0, societes.ids)])

        cls.duo = usager("duo_colonnes", GROUPES, a, a | b)
        cls.collegue = usager("coll_colonnes", GROUPES, a, a)
        cls.gest = usager("gest_colonnes", GESTION, a, a | b)
        Line = env["sms.archive.line"]
        cls.ligne_a = Line.create({"label": "Ligne fictive A suite", "did": "5145550943",
                                   "owner_id": cls.duo.id, "company_id": a.id})
        cls.ligne_b = Line.create({"label": "Ligne fictive B suite", "did": "5145550944",
                                   "owner_id": cls.duo.id, "company_id": b.id})
        cls._n = 0
        # Fil A : deux entrants non lus de la ligne A, et une réponse sortante
        # (comptée dans « Messages », jamais dans « Non lus »).
        cls.fil_a = cls._recu(cls.ligne_a, "+15145550940").thread_id
        cls._recu(cls.ligne_a, "+15145550940")
        cls._recu(cls.ligne_a, "+15145550940", direction="out")
        # Fil croisé : ouvert sur la ligne A, un entrant de la ligne A, un de
        # la ligne B, une archive importée sans ligne (donc sans société).
        cls.m_croise_a = cls._recu(cls.ligne_a, "+15145550941")
        cls.fil_croise = cls.m_croise_a.thread_id
        cls.m_croise_b = cls._recu(cls.ligne_b, "+15145550941")
        cls.m_croise_sans = cls._recu(None, "+15145550941")
        # Fil B : un entrant non lu de la ligne B.
        cls.fil_b = cls._recu(cls.ligne_b, "+15145550942").thread_id
        cls.Thread = env["sms.archive.thread"]
        cls.nos_fils = cls.fil_a | cls.fil_croise | cls.fil_b

    @classmethod
    def _recu(cls, ligne, de, direction="in"):
        cls._n += 1
        rec, created = cls.env["sms.archive.message"].sudo()._ingest_one(
            phone_raw=de, owner_id=cls.duo.id, direction=direction,
            body="Texte fictif %d" % cls._n, date_ms=DATE_MS + cls._n,
            batch_id="essai-colonnes" if ligne else "import-colonnes",
            line_id=ligne.id if ligne else None, is_read=False,
        )
        assert created
        return rec

    def _sous(self, usager, *societes):
        return self.Thread.with_user(usager).with_context(
            allowed_company_ids=[s.id for s in societes])

    def _comptes(self, fil, usager, *societes):
        lu = self._sous(usager, *societes).browse(fil.id)
        return lu.visible_message_count, lu.visible_unread_count

    def test_le_fil_croise_ne_compte_que_les_societes_cochees(self):
        """Propriétaire et gestionnaire : sous A, le message de la ligne B ne
        compte ni dans « Messages » ni dans « Non lus » ; l'archive sans
        société compte partout. Témoin : l'agrégat stocké voit tout le fil."""
        for usager in (self.duo, self.gest):
            with self.subTest(usager=usager.login):
                self.assertEqual(self._comptes(self.fil_croise, usager, self.soc_a, self.soc_b), (3, 3))
                self.assertEqual(self._comptes(self.fil_croise, usager, self.soc_a), (2, 2))
                self.assertEqual(self._comptes(self.fil_croise, usager, self.soc_b), (2, 2))
                self.assertEqual(self._comptes(self.fil_a, usager, self.soc_a), (3, 2))
        self.fil_croise.invalidate_recordset(["unread_count", "message_count"])
        self.assertEqual((self.fil_croise.message_count, self.fil_croise.unread_count), (3, 3),
                         "témoin : l'agrégat stocké compte tout le fil")

    def test_deux_selections_dans_une_meme_transaction(self):
        """Le cache du calcul dépend des sociétés cochées : lu sous A puis sous
        A et B dans la même transaction, le compte change."""
        fil = self.Thread.with_user(self.duo).browse(self.fil_croise.id)
        sous_a = fil.with_context(allowed_company_ids=[self.soc_a.id])
        sous_ab = fil.with_context(allowed_company_ids=[self.soc_a.id, self.soc_b.id])
        self.assertEqual(sous_a.visible_unread_count, 2)
        self.assertEqual(sous_ab.visible_unread_count, 3)
        self.assertEqual(sous_a.visible_message_count, 2)
        self.assertEqual(sous_ab.visible_message_count, 3)

    def test_un_partage_neuf_se_compte_dans_la_meme_transaction(self):
        """Le calcul dépend aussi de ce
        que lit la règle des messages (collègues de la ligne). Un collègue des
        deux sociétés, ajouté à la ligne A puis à la ligne B, relit le fil
        croisé dans la MÊME transaction : le message de la ligne B compte dès
        qu'il lui est partagé, sans attendre la requête suivante."""
        trio = new_test_user(self.env, login="trio_colonnes", groups=GROUPES,
                             company_id=self.soc_a.id,
                             company_ids=[(6, 0, (self.soc_a | self.soc_b).ids)])
        self.ligne_a.user_ids = [(4, trio.id)]
        self.assertEqual(self._comptes(self.fil_croise, trio, self.soc_a, self.soc_b), (1, 1))
        self.ligne_b.user_ids = [(4, trio.id)]
        self.assertEqual(self._comptes(self.fil_croise, trio, self.soc_a, self.soc_b), (2, 2))
        self.ligne_b.user_ids = [(3, trio.id)]
        self.assertEqual(self._comptes(self.fil_croise, trio, self.soc_a, self.soc_b), (1, 1),
                         "et il cesse de compter quand le partage est retiré")

    def test_un_collegue_ne_compte_que_ce_qu_il_lit(self):
        """Mêmes règles que la Messagerie : un collègue de la ligne A partagée
        ne compte que le message de la ligne A (ni l'archive privée du
        propriétaire, ni la ligne B), même s'il voit le fil."""
        self.ligne_a.user_ids = [(4, self.collegue.id)]
        self.assertEqual(self._comptes(self.fil_croise, self.collegue, self.soc_a), (1, 1))
        self.assertEqual(self._comptes(self.fil_croise, self.duo, self.soc_a), (2, 2),
                         "témoin : le propriétaire, sous la même sélection, lit aussi l'archive")

    def test_le_filtre_non_lus_suit_les_societes_cochees(self):
        """Le filtre « Non lus » de la vue de recherche, rejoué tel qu'écrit :
        le fil croisé dont seul le message de la ligne B reste non lu sort du
        filtre sous A, y reste sous B. Témoin : le domaine stocké l'y garde."""
        (self.m_croise_a | self.m_croise_sans).sudo().write({"is_read": True})
        filtre = [("visible_unread_count", ">", 0), ("id", "in", self.nos_fils.ids)]
        self.assertEqual(self._sous(self.duo, self.soc_a).search(filtre), self.fil_a)
        self.assertEqual(self._sous(self.duo, self.soc_b).search(filtre),
                         self.fil_croise | self.fil_b)
        self.assertEqual(self._sous(self.duo, self.soc_a, self.soc_b).search(filtre), self.nos_fils)
        self.assertIn(self.fil_croise, self._sous(self.duo, self.soc_a).search(
            [("unread_count", ">", 0), ("id", "in", self.nos_fils.ids)]),
            "témoin : l'agrégat stocké garde le fil")

    def test_les_comparaisons_ou_zero_repond(self):
        """« = 0 » et « < 3 » répondent pour un fil absent de l'agrégat (aucun
        message lisible) : « id not in » et non « id in »."""
        (self.m_croise_a | self.m_croise_sans).sudo().write({"is_read": True})
        dans = [("id", "in", self.nos_fils.ids)]
        sous_a = self._sous(self.duo, self.soc_a)
        self.assertEqual(sous_a.search([("visible_unread_count", "=", 0)] + dans), self.fil_croise)
        self.assertEqual(sous_a.search([("visible_message_count", "<", 3)] + dans), self.fil_croise)
        self.assertEqual(sous_a.search([("visible_message_count", ">=", 2)] + dans), self.fil_a | self.fil_croise)
        sous_ab = self._sous(self.duo, self.soc_a, self.soc_b)
        self.assertEqual(sous_ab.search([("visible_message_count", "=", 3)] + dans), self.fil_a | self.fil_croise)
        self.assertEqual(sous_ab.search([("visible_message_count", "!=", 3)] + dans), self.fil_b)
        self.assertEqual(sous_ab.search([("visible_unread_count", "<=", 1)] + dans), self.fil_croise | self.fil_b)

    def test_une_comparaison_sans_nombre_est_refusee(self):
        for valeur in ("2", True, None, [1]):
            with self.subTest(valeur=valeur), self.assertRaises(UserError):
                self._sous(self.duo, self.soc_a).search([("visible_unread_count", ">", valeur)])
        with self.assertRaises(UserError):
            self._sous(self.duo, self.soc_a).search([("visible_unread_count", "in", [1, 2])])

    def test_les_vues_de_gestion_lisent_les_comptes_visibles(self):
        """La liste (colonnes, gras), la fiche (bouton « Messages ») et le
        filtre « Non lus » lisent les champs visibles, jamais les agrégats
        stockés."""
        vues = self.Thread.with_user(self.duo).get_views(
            [(False, "list"), (False, "form"), (False, "search")])["views"]
        liste = etree.fromstring(vues["list"]["arch"])
        champs = [f.get("name") for f in liste.iter("field")]
        self.assertIn("visible_unread_count", champs)
        self.assertIn("visible_message_count", champs)
        self.assertNotIn("unread_count", champs)
        self.assertNotIn("message_count", champs)
        self.assertIn("visible_unread_count", liste.get("decoration-bf"))
        fiche = etree.fromstring(vues["form"]["arch"])
        bouton = fiche.xpath("//button[@name='action_view_messages']//field")
        self.assertEqual([f.get("name") for f in bouton], ["visible_message_count"])
        recherche = etree.fromstring(vues["search"]["arch"])
        filtre = recherche.xpath("//filter[@name='filter_unread']")[0]
        self.assertIn("visible_unread_count", filtre.get("domain"))
        self.assertNotIn("'unread_count'", filtre.get("domain"))
