"""Trois correctifs de la 18.0.5.34.1.

1. Les suggestions de destinataires se coupent APRÈS leur tri sans accents.
   Coupées en SQL, elles suivaient la collation de la base : en collation C
   (celle d'une base créée par Odoo), « Éric » passait après « Zoé » et la
   limite le retirait. Vrai des fiches comme des cartes de carnet.
2. La synchro des lignes depuis VOIP.ms cherche hors des règles. Sous la règle
   multi-sociétés, un gestionnaire qui ne voit qu'une société recréait la ligne
   d'une autre société et tombait sur UNIQUE(did). Elle est maintenant laissée
   telle quelle : ni recréée ni modifiée.
3. Le nom tiré des carnets ne dépend plus de l'ordre physique de la table
   (ORDER BY id) : éprouvé par TestNomDepuisCarnets.test_doublon_du_meme_nom_nomme.

Transport simulé, aucun appel à VOIP.ms, numéros fictifs (555-096x).
"""

from unittest import SkipTest
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged

GROUPES = "base.group_user,bf_sms_archive.group_sms_user"
GESTION = "base.group_user,bf_sms_archive.group_sms_manager"


@tagged("bf_sms_archive", "post_install", "-at_install")
class TestSuggestionsCarnetsSansAccents(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, login="alice_tri_carnet", groups=GROUPES)
        cls.Thread = cls.env["sms.archive.thread"]

    def test_carte_accentuee_avant_la_limite(self):
        if "bf.dav.card" not in self.env:
            raise SkipTest("bf_dav_server absent")
        carnet = self.env["bf.dav.addressbook"].sudo().create(
            {"name": "Carnet tri", "owner_id": self.alice.id})
        Card = self.env["bf.dav.card"].sudo()
        # Zoé créée d'abord, puis la lecture forcée dans l'ordre de création :
        # Zoé arrive la première quelle que soit la collation de la base.
        for uid, nom, tel in (("tri-z", "Qwyrtri Zoé", "TEL:+15145550961"),
                              ("tri-e", "Qwyrtri Éric", "TEL:+15145550960")):
            Card.create({"book_id": carnet.id, "uid": uid, "href": uid + ".vcf",
                         "name": nom, "vcard": (
                             f"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:{uid}\r\nFN:{nom}\r\n"
                             f"{tel}\r\nEND:VCARD\r\n")})
        Carte = type(self.env["bf.dav.card"])
        origine = Carte.search_read

        def creation(self_, domain=None, fields=None, offset=0, limit=None,
                     order=None, **kw):
            rendus = origine(self_, domain, fields, offset=offset, limit=None,
                             order="id", **kw)
            return rendus[:limit] if limit else rendus

        with patch.object(Carte, "search_read", creation):
            noms = [r["name"] for r in self.Thread.with_user(self.alice)
                    .messenger_contact_suggestions("Qwyrtri", limit=1)]
        self.assertEqual(noms, ["Qwyrtri Éric"])
        noms = [r["name"] for r in self.Thread.with_user(self.alice)
                .messenger_contact_suggestions("Qwyrtri")]
        self.assertEqual(noms, ["Qwyrtri Éric", "Qwyrtri Zoé"])

    def test_fiches_triees_sans_accents_quel_que_soit_l_ordre_sql(self):
        """L'ordre rendu ne dépend pas de celui de la base : Python trie après
        la lecture. Indépendant de la collation : la lecture est forcée dans
        l'ordre de création inverse (Zoé d'abord), et le résultat ne bouge pas."""
        P = self.env["res.partner"].sudo()
        P.create({"name": "Qwyrfic Éric", "mobile": "+1 514 555-0962"})
        P.create({"name": "Qwyrfic Zoé", "mobile": "+1 514 555-0963"})
        Partner = type(self.env["res.partner"])
        origine = Partner.search_read

        def a_l_envers(self_, domain=None, fields=None, offset=0, limit=None,
                       order=None, **kw):
            rendus = origine(self_, domain, fields, offset=offset, limit=None,
                             order="id desc", **kw)
            return rendus[:limit] if limit else rendus

        with patch.object(Partner, "search_read", a_l_envers):
            noms = [r["name"] for r in self.Thread.with_user(self.alice)
                    .messenger_contact_suggestions("Qwyrfic", limit=1)]
        self.assertEqual(noms, ["Qwyrfic Éric"])


@tagged("bf_sms_archive", "post_install", "-at_install")
class TestSynchroLignesSocietes(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.soc_a = env["res.company"].create({"name": "Société fictive A synchro"})
        cls.soc_b = env["res.company"].create({"name": "Société fictive B synchro"})
        a, b = cls.soc_a, cls.soc_b

        def usager(login, groupes, principale, societes):
            return new_test_user(env, login=login, groups=groupes,
                                 company_id=principale.id,
                                 company_ids=[(6, 0, societes.ids)])

        cls.proprio = usager("proprio_synchro", GROUPES, a, a | b)
        cls.gest_a = usager("gesta_synchro", GESTION, a, a)
        cls.gest_ab = usager("gestab_synchro", GESTION, a, a | b)
        Line = env["sms.archive.line"]
        cls.ligne_a = Line.create({"label": "Synchro A", "did": "5145550964",
                                   "owner_id": cls.proprio.id, "company_id": a.id})
        cls.ligne_b = Line.create({"label": "Synchro B", "did": "5145550965",
                                   "owner_id": cls.proprio.id, "company_id": b.id})
        cls.rendus = [{"did": "5145550964", "routing": "sub:a"},
                      {"did": "5145550965", "routing": "sub:b"},
                      {"did": "5145550966", "routing": "sub:neuf"}]

    def _synchro(self, user):
        Voipms = type(self.env["sms.archive.voipms"])
        with patch.object(Voipms, "_voipms_fetch_dids", lambda self_: self.rendus):
            self.env["sms.archive.line"].with_user(user).action_sync_lines()

    def _combien(self, did):
        return self.env["sms.archive.line"].sudo().with_context(
            active_test=False).search_count([("did_normalized", "=", "+1" + did)])

    def test_gestionnaire_d_une_societe_laisse_la_ligne_de_l_autre(self):
        self._synchro(self.gest_a)
        self.assertEqual(self._combien("5145550965"), 1, "pas de doublon")
        self.assertFalse(self.ligne_b.voipms_subaccount, "pas modifiée")
        self.assertEqual(self.ligne_a.voipms_subaccount, "sub:a", "témoin : la sienne l'est")
        self.assertEqual(self._combien("5145550966"), 1, "témoin : un neuf naît")

    def test_usager_simple_ne_modifie_rien(self):
        """La recherche se fait en sudo, l'écriture jamais : un usager SMS
        (lecture seule sur les lignes) est refusé et rien n'est écrit."""
        from odoo.exceptions import AccessError
        # Sa seule ligne : l'erreur ne peut venir que de l'écriture (une
        # création la lèverait aussi, et assertRaises annule ce qui précède).
        self.rendus = [{"did": "5145550964", "routing": "sub:a"}]
        with self.assertRaises(AccessError):
            self._synchro(self.proprio)
        self.assertFalse(self.ligne_a.voipms_subaccount)

    def test_ligne_archivee_visible_completee(self):
        self.ligne_a.active = False
        self._synchro(self.gest_a)
        self.assertEqual(self.ligne_a.voipms_subaccount, "sub:a")
        self.assertFalse(self.ligne_a.active, "elle reste archivée")
        self.assertEqual(self._combien("5145550964"), 1)

    def test_gestionnaire_des_deux_societes_met_les_deux_a_jour(self):
        self._synchro(self.gest_ab)
        self.assertEqual(self.ligne_b.voipms_subaccount, "sub:b")
        self.assertEqual(self._combien("5145550965"), 1)
