"""Le module se lit dans les deux langues.

🔴 Les autres essais du module ne prouvent que la SOURCE : on pourrait livrer un
`fr_CA.po` vide ou abîmé et ils passeraient tous. Ceux-ci lisent le français
rendu par la base, et ils échouent si le catalogue livré ne porte pas les
libellés qu'ils nomment.
"""

import os
import re
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_path
from odoo.tools.translate import code_translations

from odoo.addons.bf_bookmarks.models import bookmark_links as links


@tagged("post_install", "-at_install", "bf_bookmarks")
class TestDeuxLangues(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env["ir.module.module"]._load_module_terms(
            ["bf_bookmarks"], ["fr_CA"], overwrite=True)

    def test_un_libelle_de_champ_se_lit_dans_les_deux_langues(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", "bf.bookmark"), ("name", "=", "url")], limit=1)
        self.assertTrue(champ, "le champ témoin a disparu : l'essai ne mesure rien")
        self.assertEqual(champ.with_context(lang="en_US").field_description, "Address")
        self.assertEqual(champ.with_context(lang="fr_CA").field_description, "Adresse")

    def test_une_portee_se_lit_dans_les_deux_langues(self):
        dossier = self.env["bf.bookmark.folder"]
        for langue, equipe, perso in (("en_US", "Team (department)", "Personal"),
                                      ("fr_CA", "Équipe (département)", "Perso")):
            vue = dossier.with_context(lang=langue)
            libelles = dict(vue._fields["scope"]._description_selection(vue.env))
            self.assertEqual(libelles["department"], equipe)
            # « Perso » était aussi la source anglaise jusqu'à la 1.7.2.
            self.assertEqual(libelles["personal"], perso)

    def test_la_racine_perso_se_nomme_dans_la_langue_de_qui_la_cree(self):
        dossier = self.env["bf.bookmark.folder"]
        for langue, attendu in (("en_US", "Personal"), ("fr_CA", "Perso")):
            self.assertEqual(
                dossier.with_context(lang=langue)._default_root_name({"scope": "personal"}), attendu)

    def test_les_racines_du_navigateur_gardent_le_nom_du_navigateur(self):
        """⚠️ Ces trois noms ne sont pas des traductions libres : l'extension
        apparie les dossiers aux noms que le navigateur donne à ses racines.
        Les changer d'un côté sans l'autre casserait l'appariement.
        """
        dossier = self.env["bf.bookmark.folder"]
        for langue, attendus in (
                ("en_US", {"toolbar": "Bookmarks bar", "other": "Other bookmarks",
                           "mobile": "Mobile bookmarks"}),
                ("fr_CA", {"toolbar": "Barre de favoris", "other": "Autres favoris",
                           "mobile": "Signets mobiles"})):
            vue = dossier.with_context(lang=langue)
            libelles = dict(vue._fields["browser_root"]._description_selection(vue.env))
            for cle, attendu in attendus.items():
                self.assertEqual(libelles[cle], attendu)

    def test_le_texte_d_aide_ne_reste_pas_anglais_pour_un_lecteur_francais(self):
        champ = self.env["ir.model.fields"].search(
            [("model", "=", "bf.bookmark.folder"), ("name", "=", "browser_root")], limit=1)
        aide_fr = champ.with_context(lang="fr_CA").help or ""
        aide_en = champ.with_context(lang="en_US").help or ""
        self.assertIn("racine de signets du navigateur", aide_fr)
        self.assertNotIn("browser bookmark root", aide_fr)
        self.assertIn("browser bookmark root", aide_en)

    # ------------------------------------------------------------------
    # Le navigateur (barre, page Signets, palette) et l'activité de proposition
    # ------------------------------------------------------------------

    def test_les_textes_du_navigateur_se_lisent_en_francais(self):
        """Odoo ne sert au navigateur que les entrées marquées `odoo-javascript`
        (la marque se lit dans le `.pot`, qui l'emporte sur celle du `.po`) : une
        chaîne `_t()` dont l'entrée ne la porte pas reste anglaise à l'écran,
        même traduite."""
        web = {m["id"]: m["string"] for m in
               code_translations.get_web_translations("bf_bookmarks", "fr_CA")["messages"]}
        attendus = {
            "Link copied.": "Lien copié.",
            "The browser refused the copy.": "Le navigateur a refusé la copie.",
            "Suggest to the team": "Proposer à l'équipe",
            "Add a bookmark": "Ajouter un signet",
            "Bookmarks": "Signets",
            "Company-wide": "Entreprise",
            "Team": "Équipe",
            "Project": "Projet",
            "Personal": "Perso",
            "Bookmark: %(title)s — %(path)s": "Signet : %(title)s — %(path)s",
            "Remove from favourites": "Retirer des favoris",
            "Add to favourites": "Ajouter aux favoris",
        }
        for anglais, francais in attendus.items():
            self.assertEqual(web.get(anglais), francais, anglais)

    def test_aucun_texte_francais_en_dur_dans_le_javascript(self):
        """Un littéral français dans le JS (ou dans une expression `t-att-*` d'un
        gabarit, que l'export ne lit pas) s'affiche tel quel à un lecteur anglais :
        tout texte montré passe par `_t()` avec sa source anglaise. Un littéral est
        français s'il porte un accent, s'il est le français d'une entrée du
        catalogue (« Signets » n'a pas d'accent), ou s'il contient un mot qui
        n'existe qu'en français dans le catalogue (« favoris », « retirer »)."""
        with open(file_path("bf_bookmarks/i18n/fr_CA.po"), encoding="utf-8") as po:
            paires = re.findall(r'^msgid "(.+)"\nmsgstr "(.+)"$', po.read(), flags=re.M)
        francais = {fr for en, fr in paires if fr != en}
        self.assertIn("Signets", francais, "le catalogue n'a pas été lu : l'essai ne mesure rien")
        mot = re.compile(r"[a-zàâçéèêëîïôûùüÿœ]{4,}")
        mots_en = {m for en, _fr in paires for m in mot.findall(en.lower())}
        mots_fr = {m for _en, fr in paires for m in mot.findall(fr.lower())} - mots_en
        self.assertIn("favoris", mots_fr)
        accent = re.compile(r"[àâçéèêëîïôûùüÿœÀÂÇÉÈÊËÎÏÔÛÙÜŒ]")
        litteral = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`")

        def francais_dans(texte):
            # Les interpolations `${…}` sont du code ; un littéral d'un seul mot en
            # minuscules (« favori », « recherche ») est un identifiant, pas un texte.
            texte = re.sub(r"\$\{[^}]*\}", "", texte)
            prose = re.search(r"[A-ZÀ-Ý]|[^\W\d_] +[^\W\d_]", texte)
            return (accent.search(texte) or texte[1:-1] in francais
                    or (prose and set(mot.findall(texte.lower())) & mots_fr))

        trouves = []
        for dossier, extension in (("js", ".js"), ("xml", ".xml")):
            racine = file_path(f"bf_bookmarks/static/src/{dossier}")
            for nom in sorted(os.listdir(racine)):
                if not nom.endswith(extension):
                    continue
                with open(os.path.join(racine, nom), encoding="utf-8") as fichier:
                    source = fichier.read()
                if extension == ".js":
                    # Les commentaires d'abord : ils sont en français, et ne s'affichent pas.
                    sans = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
                    sans = re.sub(r"(?m)(^|[^:\"'])//.*$", r"\1", sans)
                    candidats = litteral.findall(sans)
                else:
                    expressions = re.findall(r'\bt-att-[\w-]+="([^"]*)"', source)
                    candidats = [t for e in expressions for t in litteral.findall(e)]
                trouves += [f"{nom}: {t}" for t in candidats if francais_dans(t)]
        self.assertFalse(trouves)

    def test_la_note_de_verification_se_lit_dans_la_langue_du_lecteur(self):
        """Stockée en texte, la note restait dans la langue du travail planifié."""
        Signet = self.env["bf.bookmark"]
        for resultat, en, fr in (
                ("status:404", "status 404", "statut 404"),
                ("unreachable", "unreachable", "injoignable"),
                ("refused:trop de redirections", "too many redirects", "trop de redirections"),
                ("not_checked:adresse non publique", "not checked (non-public address)",
                 "non vérifiée (adresse non publique)")):
            self.assertEqual(Signet.with_context(lang="en_US").new({"link_result": resultat}).link_note, en)
            self.assertEqual(Signet.with_context(lang="fr_CA").new({"link_result": resultat}).link_note, fr)
        # Le MÊME signet lu dans les deux langues d'une même transaction : sans la langue
        # au contexte du calcul, la seconde lecture rendait la note de la première.
        societe = self.env["res.company"].create({"name": "Société notes"})
        racine = self.env["bf.bookmark.folder"].create({"scope": "company", "company_id": societe.id})
        signet = Signet.create({"name": "Lien", "url": "https://lien.example/", "folder_id": racine.id})
        signet.sudo().write({"link_result": "unreachable"})
        self.assertEqual(signet.with_context(lang="en_US").link_note, "unreachable")
        self.assertEqual(signet.with_context(lang="fr_CA").link_note, "injoignable")

    def test_la_verification_stocke_un_resultat_neutre(self):
        """Le travail planifié tourne dans la langue de son usager : rien de ce qu'il
        stocke ne doit en dépendre."""
        def repond(url, max_bytes, truncate=False):
            return 404, {}, b"", url
        with patch.object(links, "http_get", repond):
            self.assertEqual(self.env["bf.bookmark"].with_context(lang="fr_CA")._probe(
                "https://public.example/"), (False, "status:404"))

    def test_la_proposition_se_lit_dans_la_langue_de_qui_decide(self):
        company = self.env["res.company"].create({"name": "Société langues"})
        Users = self.env["res.users"].with_context(no_reset_password=True)
        grp = self.env.ref("base.group_user")

        def make(login, lang):
            return Users.create({
                "name": login, "login": f"signets_langue_{login}", "lang": lang,
                "company_id": company.id, "company_ids": [(6, 0, [company.id])],
                "groups_id": [(6, 0, [grp.id])]})

        chef = make("chef", "fr_CA")
        membre = make("membre", "en_US")
        Emp = self.env["hr.employee"].with_company(company)
        dept = self.env["hr.department"].create({"name": "Équipe langues", "company_id": company.id})
        dept.manager_id = Emp.create({"name": "Chef", "user_id": chef.id, "department_id": dept.id})
        Emp.create({"name": "Membre", "user_id": membre.id, "department_id": dept.id})
        racine = self.env["bf.bookmark.folder"].create({"scope": "department", "department_id": dept.id})
        # Le proposant écrit en anglais ; le chef, qui décide, lit en français.
        prop = self.env["bf.bookmark.proposal"].with_user(membre).with_context(lang="en_US").create(
            {"name": "Outil", "url": "https://outil.example/", "target_folder_id": racine.id})
        activite = prop.sudo().activity_ids
        self.assertEqual(activite.user_id, chef)
        self.assertEqual(activite.summary, "Signet proposé : Outil")
        self.assertIn("propose", str(activite.note))
        self.assertNotIn("suggests", str(activite.note))
        # Le lien mort aussi, note de vérification comprise, même signalé par un cadre anglais.
        signet = self.env["bf.bookmark"].create(
            {"name": "Mort", "url": "https://mort.example/", "folder_id": racine.id})
        signet.with_context(lang="en_US")._notify_dead_link("status:404")
        note = str(signet.sudo().activity_ids.note)
        self.assertIn("statut 404", note)
        self.assertNotIn("status 404", note)
