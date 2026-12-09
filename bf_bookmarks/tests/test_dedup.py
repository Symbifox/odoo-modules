# -*- coding: utf-8 -*-
"""Le dédoublonneur d'adresses : ce qu'il retire, et surtout ce qu'il NE retire PAS.

🔴 Même règle que le geste « retirer les copies en double » de l'extension, et pour la
même raison : dédoublonner à travers l'arbre détruirait un rangement voulu (la même
adresse rangée dans Travail ET dans Perso est une intention, pas un doublon).
"""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDedup(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # La SOURCE est anglaise : la langue est posée pour que l'essai ne dépende pas
        # de celle de la base. Le français se prouve dans test_deux_langues.
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        cls.moi = cls.env["res.users"].create({
            "name": "Dédoublonneuse", "login": "dedup_essai",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.autre = cls.env["res.users"].create({
            "name": "Quelqu'un d'autre", "login": "autre_essai",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        Folder = cls.env["bf.bookmark.folder"].with_user(cls.moi)
        cls.racine = Folder._personal_root()
        cls.a = Folder.create({"name": "Travail", "parent_id": cls.racine.id})
        cls.b = Folder.create({"name": "Perso", "parent_id": cls.racine.id})

    def signet(self, dossier, nom, url, usager=None):
        return self.env["bf.bookmark"].with_user(usager or self.moi).create({
            "name": nom, "url": url, "folder_id": dossier.id})

    def wizard(self):
        return self.env["bf.bookmark.dedup"].with_user(self.moi).create({})

    def test_meme_dossier_le_plus_ancien_reste(self):
        garde = self.signet(self.a, "Odoo", "https://odoo.example/")
        doublon = self.signet(self.a, "Odoo", "https://odoo.example/")
        seul = self.signet(self.a, "Autre", "https://autre.example/")
        w = self.wizard()
        self.assertEqual(w.a_retirer, 1)
        w.action_retirer()
        self.assertTrue(garde.active, "le plus ancien devait rester")
        self.assertFalse(doublon.active, "le doublon n'a pas été archivé")
        self.assertTrue(seul.active)

    def test_rien_n_est_efface_seulement_archive(self):
        self.signet(self.a, "Odoo", "https://odoo.example/")
        doublon = self.signet(self.a, "Odoo", "https://odoo.example/")
        self.wizard().action_retirer()
        self.assertTrue(doublon.exists(), "le doublon a été EFFACÉ au lieu d'être archivé")
        self.assertFalse(doublon.active)

    def test_deux_dossiers_differents_ne_sont_pas_touches(self):
        # 🔴 Le cas qui doit survivre : la même adresse rangée à deux endroits.
        un = self.signet(self.a, "Odoo", "https://odoo.example/")
        deux = self.signet(self.b, "Odoo", "https://odoo.example/")
        w = self.wizard()
        self.assertEqual(w.a_retirer, 0)
        self.assertEqual(w.ailleurs, 1, "l'adresse à cheval n'est pas comptée")
        self.assertIn("Travail", w.resume)
        self.assertIn("Perso", w.resume)
        with self.assertRaises(UserError):
            w.action_retirer()
        self.assertTrue(un.active and deux.active)

    def test_les_signets_d_un_autre_ne_sont_jamais_touches(self):
        sien = self.env["bf.bookmark.folder"].with_user(self.autre)._personal_root()
        a1 = self.signet(sien, "Odoo", "https://odoo.example/", usager=self.autre)
        a2 = self.signet(sien, "Odoo", "https://odoo.example/", usager=self.autre)
        self.signet(self.a, "Mien", "https://mien.example/")
        self.signet(self.a, "Mien", "https://mien.example/")
        w = self.wizard()
        self.assertEqual(w.a_retirer, 1, "il compte les signets d'autrui")
        w.action_retirer()
        self.assertTrue(a1.active and a2.active, "🔴 les signets d'un autre ont été archivés")

    def test_une_section_d_entreprise_n_est_jamais_touchee(self):
        # ⚠️ La racine d'entreprise existe déjà dans une base réelle : on la reprend.
        Folder = self.env["bf.bookmark.folder"].sudo()
        entreprise = Folder.search([
            ("scope", "=", "company"), ("company_id", "=", self.env.company.id),
            ("parent_id", "=", False)], limit=1)
        if not entreprise:
            entreprise = Folder.create({
                "name": "Entreprise essai", "scope": "company",
                "company_id": self.env.company.id})
        e1 = self.env["bf.bookmark"].sudo().create({
            "name": "Intranet", "url": "https://intra.example/", "folder_id": entreprise.id})
        e2 = self.env["bf.bookmark"].sudo().create({
            "name": "Intranet", "url": "https://intra.example/", "folder_id": entreprise.id})
        self.signet(self.a, "Mien", "https://mien.example/")
        self.signet(self.a, "Mien", "https://mien.example/")
        self.wizard().action_retirer()
        self.assertTrue(e1.active and e2.active,
                        "🔴 des signets d'entreprise ont été archivés")

    def test_rejoue_il_ne_reste_rien_a_faire(self):
        self.signet(self.a, "Odoo", "https://odoo.example/")
        self.signet(self.a, "Odoo", "https://odoo.example/")
        self.wizard().action_retirer()
        w = self.wizard()
        self.assertEqual(w.a_retirer, 0)
        with self.assertRaises(UserError):
            w.action_retirer()

    def test_trois_exemplaires_il_en_reste_un(self):
        garde = self.signet(self.a, "Odoo", "https://odoo.example/")
        for _i in range(2):
            self.signet(self.a, "Odoo", "https://odoo.example/")
        w = self.wizard()
        self.assertEqual(w.a_retirer, 2)
        w.action_retirer()
        restants = self.env["bf.bookmark"].search([
            ("folder_id", "=", self.a.id), ("url", "=", "https://odoo.example/")])
        self.assertEqual(restants, garde)

    def test_un_titre_html_ne_s_execute_pas_dans_l_ecran(self):
        # 🔴 `resume` est un champ Html rendu tel quel : un titre de signet est une
        # donnée de la personne, et il doit être ÉCHAPPÉ.
        # ⚠️ Deux JUMEAUX : c'est la ligne de doublon qui affiche le titre, et c'est
        # elle qu'il faut mettre à l'épreuve.
        self.signet(self.a, "<script>alert(1)</script>", "https://xss.example/")
        self.signet(self.a, "<script>alert(1)</script>", "https://xss.example/")
        resume = self.wizard().resume
        self.assertNotIn("<script>", resume, "🔴 un titre de signet s'injecte dans l'écran")
        self.assertIn("&lt;script&gt;", resume, "le titre doit apparaître, mais échappé")

    def test_un_autre_titre_sur_la_meme_adresse_n_est_pas_un_jumeau(self):
        """🔴 « Odoo » et « Odoo (admin) » au même endroit ne sont PAS des jumeaux.

        Grouper sur la seule adresse archivait « Odoo (admin) » sous « Odoo » sans
        jamais montrer le titre qui partait — sous une docstring qui promettait la règle
        du jumeau de l'extension (genre, titre, adresse).
        """
        un = self.signet(self.a, "Odoo", "https://odoo.example/")
        deux = self.signet(self.a, "Odoo (admin)", "https://odoo.example/")
        w = self.wizard()
        self.assertEqual(w.a_retirer, 0, "un titre différent a été pris pour un doublon")
        self.assertIn("DIFFERENT titles", w.resume)
        with self.assertRaises(UserError):
            w.action_retirer()
        self.assertTrue(un.active)
        self.assertTrue(deux.active)

    def test_le_titre_archive_est_nomme_dans_l_ecran(self):
        self.signet(self.a, "Odoo", "https://odoo.example/")
        self.signet(self.a, "Odoo", "https://odoo.example/")
        self.assertIn("Odoo", self.wizard().resume)

    def test_un_ensemble_qui_change_entre_l_affichage_et_le_clic_redemande(self):
        """🔴 La confirmation porte sur la LISTE, pas sur un compte.

        L'extension a été corrigée exactement là-dessus : confirmer « 3 » et en voir
        partir onze. Ici, une passe de l'extension ou un autre appareil peut créer un
        doublon entre l'ouverture de l'écran et le clic.
        """
        self.signet(self.a, "Odoo", "https://odoo.example/")
        self.signet(self.a, "Odoo", "https://odoo.example/")
        w = self.wizard()
        self.assertEqual(w.a_retirer, 1)
        tard = self.signet(self.b, "Intranet", "https://intra.example/")
        self.signet(self.b, "Intranet", "https://intra.example/")
        with self.assertRaises(UserError):
            w.action_retirer()
        self.assertTrue(tard.active, "quelque chose a été archivé hors de la liste vue")
        # Rouvrir l'écran relit l'ensemble, et le geste passe.
        self.wizard().action_retirer()

    def test_le_jeton_ne_se_recalcule_pas_a_la_lecture(self):
        # Un champ calculé non stocké se recalcule à chaque lecture : la garde ci-dessus
        # n'aurait alors JAMAIS pu se déclencher.
        self.signet(self.a, "Odoo", "https://odoo.example/")
        self.signet(self.a, "Odoo", "https://odoo.example/")
        w = self.wizard()
        avant = w.jeton
        self.signet(self.b, "Intranet", "https://intra.example/")
        self.signet(self.b, "Intranet", "https://intra.example/")
        self.assertEqual(w.jeton, avant, "le jeton a bougé : il ne fige rien")

    def test_un_exemplaire_archive_ne_devient_pas_le_plus_ancien(self):
        """⚠️ La seule porte de perte réelle : sous `active_test=False`, un exemplaire
        DÉJÀ archivé serait le « plus ancien qui reste » et le seul actif partirait."""
        vieux = self.signet(self.a, "Odoo", "https://odoo.example/")
        vieux.active = False
        seul = self.signet(self.a, "Odoo", "https://odoo.example/")
        w = self.env["bf.bookmark.dedup"].with_user(self.moi) \
            .with_context(active_test=False).create({})
        self.assertEqual(w.a_retirer, 0, "un archivé a été compté comme exemplaire vivant")
        self.assertTrue(seul.active)

    def test_le_chemin_complet_leve_l_ambiguite_de_deux_dossiers_de_meme_nom(self):
        Folder = self.env["bf.bookmark.folder"].with_user(self.moi)
        sous_a = Folder.create({"name": "Clients", "parent_id": self.a.id})
        sous_b = Folder.create({"name": "Clients", "parent_id": self.b.id})
        self.signet(sous_a, "X", "https://x.example/")
        self.signet(sous_a, "X", "https://x.example/")
        self.signet(sous_b, "X", "https://x.example/")
        resume = self.wizard().resume
        self.assertIn("Travail", resume, f"le chemin ne distingue pas les deux : {resume}")
