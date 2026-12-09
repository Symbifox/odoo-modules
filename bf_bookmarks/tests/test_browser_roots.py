# -*- coding: utf-8 -*-
"""Le Perso ne porte que ses dossiers marqués, un par racine du navigateur.

Ce que ces essais mesurent, et pourquoi : avant 18.0.1.6.0, l'extension se tenait dans un
dossier « Symbifox » de la barre de favoris, avec un sous-dossier par portée. Le reflet
est désormais complet : la barre du navigateur montre le contenu de « Barre de
favoris », les autres favoris celui d'« Autres favoris ». Donc trois choses doivent
tenir : la marque ne se pose que par l'extension, elle ne tient qu'à la bonne place, et
ce qui existait déjà descend sous la barre sans perdre son ordre.
"""
from lxml import etree
from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger
from odoo.tools.safe_eval import safe_eval


@tagged("post_install", "-at_install")
class TestBrowserRoots(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # La SOURCE est anglaise : la langue est posée pour que l'essai ne dépende pas
        # de celle de la base. Le français se prouve dans test_deux_langues.
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        cls.company = cls.env["res.company"].create({"name": "Société des racines"})
        cls.user = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Reflet", "login": "signets_reflet", "email": "reflet@example.com",
            "company_id": cls.company.id, "company_ids": [(6, 0, [cls.company.id])],
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.Folder = cls.env["bf.bookmark.folder"]
        cls.Bookmark = cls.env["bf.bookmark"]

    def _folder(self):
        return self.Folder.with_user(self.user)

    def _root(self):
        return self._folder()._personal_root()

    def _marked(self, kind):
        return self._root().with_context(active_test=False).child_ids.filtered(
            lambda f: f.browser_root == kind)

    # ------------------------------------------------------------------
    # Les dossiers marqués
    # ------------------------------------------------------------------

    def test_only_the_roots_the_browser_has(self):
        """Chromium en a trois, Firefox quatre : on ne crée que ce qui est demandé."""
        marked = self._folder()._ensure_browser_roots(["toolbar", "other"])
        self.assertEqual(marked.mapped("browser_root"), ["toolbar", "other"])
        self.assertFalse(self._marked("mobile"))
        self.assertFalse(self._marked("menu"))

    def test_the_toolbar_always_exists(self):
        """Sans elle, ce qui est au Perso n'a nulle part où aller."""
        marked = self._folder()._ensure_browser_roots(["mobile"])
        self.assertEqual(marked.mapped("browser_root"), ["toolbar", "mobile"])
        self.assertEqual(self._folder()._ensure_browser_roots([]).mapped("browser_root"),
                         ["toolbar", "mobile"])

    def test_an_unknown_kind_is_ignored(self):
        """L'appel vient d'un client : une valeur inconnue ne crée rien et ne crie pas.

        🔴 Le filtre assainit aussi le TYPE de ce qu'un client envoie. Un élément NON
        HACHABLE suffit à le prouver : sans le filtre, le `set` lève un `TypeError`,
        soit un 500 sur un appel RPC public, là où le filtre l'ignore proprement.
        """
        marked = self._folder()._ensure_browser_roots(
            ["toolbar", "pouce", False, 7, {}, [], ("mobile",)])
        self.assertEqual(marked.mapped("browser_root"), ["toolbar"])

    def test_an_archived_root_the_browser_does_not_have_stays_archived(self):
        """🔴 Un dossier marqué créé par erreur doit pouvoir être rangé.

        `_ensure_browser_roots_on` ré-activait un dossier marqué même s'il n'était PAS
        demandé : un `mobile` né d'un poste qui l'annonçait une fois ne pouvait plus
        être archivé (ça se défaisait à la page suivante), ni supprimé depuis le
        navigateur, ni démarqué. La seule sortie était l'`unlink`, qui détruit son
        contenu.
        """
        self._folder()._ensure_browser_roots(["toolbar", "mobile"])
        self._marked("mobile").sudo().write({"active": False})
        self._folder()._ensure_browser_roots(["toolbar"])
        self.assertFalse(self._marked("mobile").active,
                         "une racine que le navigateur n'a pas s'est rallumée")
        # Et elle revient dès que le navigateur la redemande.
        self._folder()._ensure_browser_roots(["toolbar", "mobile"])
        self.assertTrue(self._marked("mobile").active)

    def test_the_database_refuses_a_second_folder_for_the_same_root(self):
        """🔴 L'unicité se tient EN BASE, pas seulement en Python.

        Une contrainte Python ne voit pas la transaction d'à côté : deux postes qui
        demandent leurs racines à la même seconde en créaient deux, et l'extension en
        choisissait un au hasard. L'insertion se fait en SQL,
        parce que c'est la contrainte de la BASE qu'on mesure.
        """
        self._folder()._ensure_browser_roots(["toolbar"])
        root = self._root()
        self.env.flush_all()
        with self.assertRaises(IntegrityError):
            with mute_logger("odoo.sql_db"), self.env.cr.savepoint():
                self.env.cr.execute(
                    "INSERT INTO bf_bookmark_folder (name, sequence, active, parent_id, "
                    "scope, owner_id, browser_root, create_uid, write_uid, create_date, "
                    "write_date) VALUES ('Jumelle', 1, true, %s, 'personal', %s, "
                    "'toolbar', 1, 1, now(), now())", (root.id, self.user.id))
        # Et deux dossiers SANS marque sous le même parent ne se gênent pas (en
        # Postgres, deux NULL ne sont pas égaux).
        toolbar = self._marked("toolbar")
        self._folder().create({"name": "A", "parent_id": toolbar.id})
        self._folder().create({"name": "B", "parent_id": toolbar.id})
        self.env.flush_all()

    def test_replayable_and_ordered(self):
        first = self._folder()._ensure_browser_roots(["toolbar", "other", "mobile"])
        second = self._folder()._ensure_browser_roots(["mobile", "toolbar"])
        self.assertEqual(first.ids, second.ids, "une seconde passe a recréé des dossiers")
        self.assertEqual(second.mapped("browser_root"), ["toolbar", "other", "mobile"])
        # Les marqués passent avant ce qu'on ajouterait au Perso (séquence 10 par défaut).
        self.assertEqual(second.mapped("sequence"), [1, 2, 3])

    def test_an_archived_marked_folder_comes_back(self):
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        toolbar.active = False
        again = self._folder()._ensure_browser_roots(["toolbar"])
        self.assertEqual(again.ids, toolbar.ids)
        self.assertTrue(again.active)

    # ------------------------------------------------------------------
    # La marque ne se pose que par l'extension
    # ------------------------------------------------------------------

    def test_the_mark_is_refused_to_the_public_api(self):
        """🔴 Posée sur un dossier d'entreprise, la marque y ferait verser le
        navigateur de chaque personne. Aucun chemin public ne l'écrit."""
        root = self._root()
        with self.assertRaises(AccessError):
            self._folder().create({"name": "Faux", "parent_id": root.id,
                                   "browser_root": "toolbar"})
        folder = self._folder().create({"name": "Ordinaire", "parent_id": root.id})
        with self.assertRaises(AccessError):
            folder.write({"browser_root": "other"})
        # Sudo compris : c'est un contrôle de forme, pas un contrôle de droit.
        with self.assertRaises(AccessError):
            folder.sudo().write({"browser_root": "other"})
        # 🔴 Et on ne retire pas non plus la marque d'un dossier qui en porte une.
        with self.assertRaises(AccessError):
            self._marked("toolbar").sudo().write({"browser_root": False})

    def test_an_empty_mark_is_not_a_refusal(self):
        """⚠️ `default_get`, le formulaire et `copy` rendent une valeur vide : la
        refuser interdirait de créer un dossier tout court."""
        root = self._root()
        folder = self._folder().create({"name": "Vide", "parent_id": root.id,
                                       "browser_root": False})
        self.assertFalse(folder.browser_root)
        folder.write({"name": "Vide 2", "browser_root": False})
        self.assertEqual(folder.name, "Vide 2")

    def test_an_ir_default_cannot_mark_a_folder(self):
        """🔴 Le contournement d'une version précédente : un défaut par usager qui porte la marque."""
        self.env["ir.default"].sudo().set(
            "bf.bookmark.folder", "browser_root", "toolbar", user_id=self.user.id)
        # Le défaut est ajouté APRÈS le garde de `create` : c'est `default_get` qui
        # doit le retirer. Le verdict se lit donc sur la fiche, pas sur une exception.
        folder = self._folder().create({"name": "Par défaut", "parent_id": self._root().id})
        self.assertFalse(folder.browser_root)

    def test_the_mark_holds_only_under_a_personal_root(self):
        """Le seul écrivain interne refuse lui aussi une racine qui n'est pas perso.

        ⚠️ La racine visée est celle de NOTRE société d'essai, jamais « la première
        racine d'entreprise trouvée » : un essai ne suppose pas l'état de la base.
        """
        Folder = self.Folder.sudo()
        company_root = Folder.search([
            ("scope", "=", "company"), ("parent_id", "=", False),
            ("company_id", "=", self.company.id)], limit=1) \
            or Folder.create({"scope": "company", "company_id": self.company.id})
        with self.assertRaises(ValidationError):
            Folder._ensure_browser_roots_on(company_root, ["toolbar"])

    def test_two_folders_for_the_same_browser_root_are_refused(self):
        """Aucun chemin public ne peut produire cet état : on l'écrit en SQL pour
        mesurer la contrainte elle-même, pas celui qui l'appelle.

        🔴 Le jumeau est aussi REPLACÉ à la racine du Perso par SQL. Créé normalement,
        il serait redirigé sous la barre, et c'est le contrôle de PLACE qui refuserait :
        l'essai passait au vert sans jamais mesurer l'unicité.

        🔴 Et depuis ce correctif, la contrainte de BASE refuse le jumeau avant que
        Python n'ait son mot à dire — y compris par ce `UPDATE`. On retire donc la
        contrainte de base le temps de l'affirmation, dans un point de reprise qu'on
        force à rebrousser chemin : il remet la contrainte ET le jumeau. Sans ça, la
        clause d'unicité de `_check_browser_root` ne serait plus exercée du tout, et
        l'effacer ne ferait échouer aucun essai.
        """
        root = self._root()
        self._folder()._ensure_browser_roots(["toolbar"])
        twin = self._folder().create({"name": "Jumelle", "parent_id": root.id})
        self.env.flush_all()

        class Rebrousser(Exception):
            pass

        try:
            with self.env.cr.savepoint():
                self.env.cr.execute("ALTER TABLE bf_bookmark_folder DROP CONSTRAINT "
                                    "bf_bookmark_folder_browser_root_uniq")
                self.env.cr.execute(
                    "UPDATE bf_bookmark_folder SET browser_root = 'toolbar', parent_id = %s "
                    "WHERE id = %s", (root.id, twin.id))
                self.Folder._parent_store_compute()
                self.env.invalidate_all()
                self.assertFalse(twin.parent_id.parent_id, "le jumeau doit être à la racine")
                with self.assertRaises(ValidationError):
                    twin._check_browser_root()
                raise Rebrousser()
        except Rebrousser:
            pass
        self.env.invalidate_all()
        self.assertFalse(twin.browser_root, "le point de reprise n'a pas rebroussé")

    # ------------------------------------------------------------------
    # La racine perso ne porte que ses dossiers marqués
    # ------------------------------------------------------------------

    def test_a_folder_created_at_the_personal_root_goes_to_the_toolbar(self):
        root = self._root()
        folder = self._folder().create({"name": "Veille", "parent_id": root.id})
        self.assertEqual(folder.parent_id, self._marked("toolbar"))

    def test_a_bookmark_created_at_the_personal_root_goes_to_the_toolbar(self):
        root = self._root()
        mark = self.Bookmark.with_user(self.user).create(
            {"name": "Odoo", "url": "https://odoo.example/", "folder_id": root.id})
        self.assertEqual(mark.folder_id, self._marked("toolbar"))

    def test_moving_to_the_personal_root_lands_in_the_toolbar(self):
        root = self._root()
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        deep = self._folder().create({"name": "Profond", "parent_id": toolbar.id})
        child = self._folder().create({"name": "Enfant", "parent_id": deep.id})
        mark = self.Bookmark.with_user(self.user).create(
            {"name": "Site", "url": "https://site.example/", "folder_id": deep.id})
        child.write({"parent_id": root.id})
        mark.write({"folder_id": root.id})
        self.assertEqual(child.parent_id, toolbar)
        self.assertEqual(mark.folder_id, toolbar)

    def test_the_default_folder_of_a_bookmark_is_not_the_personal_root(self):
        """Le défaut du champ pointe la racine perso : il doit retomber sur la barre."""
        self._folder()._ensure_browser_roots(["toolbar"])
        mark = self.Bookmark.with_user(self.user).create(
            {"name": "Sans dossier", "url": "https://defaut.example/"})
        self.assertEqual(mark.folder_id, self._marked("toolbar"))

    def test_a_default_cannot_drop_a_folder_at_the_personal_root(self):
        """🔴 La redirection se contournait par les DÉFAUTS, trois chemins.

        `create` ne redirige que ce qui est dans `vals`, et les défauts sont ajoutés
        DANS `super().create()`, donc après le garde : `default_parent_id` dans le
        contexte d'un appel RPC et un `ir.default` posé par l'usager déposaient le nœud
        à la racine du Perso, que ne reflète aucune racine du navigateur.
        C'est `default_get` qui ferme les trois (le même mécanisme que pour la marque).
        """
        root = self._root()
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])

        # 1. `default_parent_id` dans le contexte.
        par_contexte = self._folder().with_context(default_parent_id=root.id).create(
            {"name": "Par le contexte"})
        self.assertEqual(par_contexte.parent_id, toolbar)

        # 2. `default_folder_id` dans le contexte, pour un signet.
        signet = self.Bookmark.with_user(self.user).with_context(
            default_folder_id=root.id).create(
            {"name": "Signet par le contexte", "url": "https://contexte.example/"})
        self.assertEqual(signet.folder_id, toolbar)

        # 3. Un `ir.default` par usager, sur les deux modèles.
        self.env["ir.default"].sudo().set(
            "bf.bookmark.folder", "parent_id", root.id, user_id=self.user.id)
        self.env["ir.default"].sudo().set(
            "bf.bookmark", "folder_id", root.id, user_id=self.user.id)
        par_defaut = self._folder().create({"name": "Par ir.default"})
        self.assertEqual(par_defaut.parent_id, toolbar)
        signet_defaut = self.Bookmark.with_user(self.user).create(
            {"name": "Signet par ir.default", "url": "https://defaut2.example/"})
        self.assertEqual(signet_defaut.folder_id, toolbar)

    def test_a_marked_folder_is_not_unlinked_but_archived(self):
        """🔴 « Barre de favoris » concentre 100 % du Perso en une ligne de la vue
        liste, offerte avec l'action Supprimer standard — et l'`unlink` effaçait, sans
        archive, alors que toute suppression venue du navigateur archive.

        Le refus vaut aussi pour un ANCÊTRE : `parent_id` est en `ondelete="cascade"`.
        """
        root = self._root()
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        ordinaire = self._folder().create({"name": "Ordinaire", "parent_id": toolbar.id})
        with self.assertRaises(UserError):
            toolbar.unlink()
        with self.assertRaises(UserError):
            root.unlink()
        # Le propriétaire a bien `perm_unlink` : un dossier ordinaire s'efface.
        ordinaire.unlink()
        self.assertFalse(ordinaire.exists())
        self.assertTrue(toolbar.exists() and self._root().exists())

    # ------------------------------------------------------------------
    # L'archive : rien d'actif sous un parent archivé
    # ------------------------------------------------------------------

    def test_archiving_sweeps_an_already_archived_subtree(self):
        """🔴 `_archive_from_browser` cherchait ses descendants en `active_test=True` :
        un sous-dossier DÉJÀ archivé était exclu, et ses signets restaient ACTIFS sous
        un parent archivé. `extension_tree` ne les rendait pas, « Supprimés depuis le
        navigateur » ne les montrait pas, et le serveur répondait succès.
        """
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        haut = self._folder().create({"name": "Haut", "parent_id": toolbar.id})
        bas = self._folder().create({"name": "Bas", "parent_id": haut.id})
        # Archivé à la MAIN, pas depuis le navigateur.
        bas.sudo().write({"active": False})
        cache = self.Bookmark.with_user(self.user).create(
            {"name": "Caché", "url": "https://cache.example/", "folder_id": bas.id})
        self.assertTrue(cache.active)

        result = self._folder().extension_apply([{"op": "delete", "id": f"f{haut.id}"}])
        self.assertEqual(result["errors"], [])
        cache = cache.with_context(active_test=False)
        self.assertFalse(cache.active, "un signet actif est resté sous un parent archivé")
        self.assertTrue(cache.archived_from_browser)
        # Ce que la personne avait archivé elle-même ne devient pas une suppression du
        # navigateur : un « Restaurer » ne doit pas le ressortir.
        self.assertFalse(bas.with_context(active_test=False).archived_from_browser)

    def test_nothing_is_written_under_an_archived_parent(self):
        """🔴 Un `create` sous un dossier archivé réussissait, rendait son identifiant
        au client, et plus rien ne montrait le nœud ensuite. Un
        identifiant rendu doit désigner un nœud que le prochain `extension_tree` rendra.
        """
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        mort = self._folder().create({"name": "Mort", "parent_id": toolbar.id})
        vif = self._folder().create({"name": "Vif", "parent_id": toolbar.id})
        signet = self.Bookmark.with_user(self.user).create(
            {"name": "Dedans", "url": "https://dedans.example/", "folder_id": mort.id})
        self._folder().extension_apply([{"op": "delete", "id": f"f{mort.id}"}])
        self.assertFalse(mort.with_context(active_test=False).active)

        result = self._folder().extension_apply([
            {"op": "create", "kind": "bookmark", "tmp": "t1", "parent": f"f{mort.id}",
             "title": "Fantôme", "url": "https://fantome.example/"},
            {"op": "move", "id": f"f{vif.id}", "parent": f"f{mort.id}"},
            {"op": "update", "id": f"b{signet.id}", "title": "Renommé dans l'ombre"},
        ])
        self.assertEqual([e["index"] for e in result["errors"]], [0, 1, 2])
        self.assertEqual(result["created"], {},
                         "un identifiant a été rendu pour un nœud invisible")
        self.assertFalse(self.Bookmark.with_context(active_test=False).search(
            [("name", "=", "Fantôme")]))
        self.assertEqual(vif.parent_id, toolbar)
        self.assertEqual(signet.with_context(active_test=False).name, "Dedans")

    # ------------------------------------------------------------------
    # L'arbre rendu à l'extension
    # ------------------------------------------------------------------

    def test_the_tree_carries_the_mark(self):
        tree = self._folder().extension_tree(["toolbar", "other", "mobile"])
        personal = [s for s in tree["sections"] if s["scope"] == "personal"]
        self.assertEqual(len(personal), 1)
        children = personal[0]["children"]
        self.assertEqual([c.get("browser_root") for c in children],
                         ["toolbar", "other", "mobile"])
        for section in tree["sections"]:
            if section["scope"] != "personal":
                self.assertFalse(any("browser_root" in c for c in section["children"]))

    def test_the_hash_moves_when_a_root_appears(self):
        first = self._folder().extension_tree(["toolbar"])
        second = self._folder().extension_tree(["toolbar", "other"])
        self.assertNotEqual(first["hash"], second["hash"])

    # ------------------------------------------------------------------
    # La migration
    # ------------------------------------------------------------------

    def _old_shape(self):
        """Remet le Perso dans sa forme d'avant les enfants à la racine, et
        aucun dossier marqué. Aucun chemin ORM ne peut plus la produire, d'où le SQL ;
        `_parent_store_compute` répare `parent_path`, que l'ORM ne voit pas passer."""
        root = self._root()
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        kept = {"root": root.id, "toolbar": toolbar.id}
        self.env.cr.execute(
            "UPDATE bf_bookmark_folder SET parent_id = %(root)s WHERE parent_id = %(toolbar)s",
            kept)
        self.env.cr.execute(
            "UPDATE bf_bookmark SET folder_id = %(root)s WHERE folder_id = %(toolbar)s", kept)
        self.env.cr.execute("DELETE FROM bf_bookmark_folder WHERE id = %(toolbar)s", kept)
        self.Folder._parent_store_compute()
        self.env.invalidate_all()
        return root

    def test_the_migration_moves_everything_in_order(self):
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        ordre = []
        for index, name in enumerate(("Un", "Deux", "Trois")):
            folder = self._folder().create(
                {"name": name, "parent_id": toolbar.id, "sequence": (index + 1) * 10})
            ordre.append(folder)
        for index, name in enumerate(("Signet A", "Signet B")):
            mark = self.Bookmark.with_user(self.user).create({
                "name": name, "url": f"https://{index}.example/", "folder_id": toolbar.id,
                "sequence": (index + 1) * 10 + 5})
            ordre.insert(2 * index + 1, mark)
        enfant = self._folder().create({"name": "Sous-dossier", "parent_id": ordre[0].id})
        archive = self.Bookmark.with_user(self.user).create(
            {"name": "Archivé", "url": "https://archive.example/", "folder_id": toolbar.id,
             "sequence": 999})
        archive.sudo()._archive_from_browser()

        root = self._old_shape()
        self.assertFalse(root.with_context(active_test=False).child_ids.filtered("browser_root"))
        moved = self.Folder._migrate_browser_roots()
        self.assertGreaterEqual(moved, 6)

        toolbar = self._marked("toolbar")
        self.assertTrue(toolbar, "la migration n'a pas créé la barre de favoris")
        self.assertEqual(root.with_context(active_test=False).child_ids, toolbar,
                         "la racine perso porte autre chose que ses dossiers marqués")
        self.assertFalse(root.with_context(active_test=False).bookmark_ids)
        # L'ordre d'avant, dossiers et signets mêlés, est celui d'après. L'archivé
        # en fait partie : il portait la séquence 999, il reste donc en queue.
        items = [(f.sequence, 0, f.id, f) for f in toolbar.child_ids]
        items += [(b.sequence, 1, b.id, b) for b in toolbar.bookmark_ids]
        apres = [i[3] for i in sorted(items, key=lambda i: i[:3])]
        self.assertEqual([r.name for r in apres], [r.name for r in ordre] + ["Archivé"])
        # Le sous-dossier a suivi son parent, et l'archivé est descendu lui aussi.
        self.assertEqual(enfant.parent_id, ordre[0])
        self.assertEqual(archive.with_context(active_test=False).folder_id, toolbar)
        self.assertFalse(archive.with_context(active_test=False).active)

    def test_the_migration_is_replayable(self):
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        self._folder().create({"name": "Un", "parent_id": toolbar.id})
        self._old_shape()
        self.assertGreaterEqual(self.Folder._migrate_browser_roots(), 1)
        avant = self._marked("toolbar")
        self.assertEqual(self.Folder._migrate_browser_roots(), 0)
        self.assertEqual(self._marked("toolbar"), avant)

    def test_a_personal_root_without_an_owner_is_skipped(self):
        """🔴 Un `res.users` effacé laisse `scope = 'personal'` avec `owner_id` nul : la
        clé étrangère est en `SET NULL`. Créer une barre sous cette racine faisait lever
        « une cible est obligatoire » — en pleine fenêtre de pose, pour une racine qui
        n'est à personne.
        """
        orphelin = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Parti", "login": "signets_parti", "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])],
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        orpheline = self.Folder.with_user(orphelin)._personal_root()
        self._folder().create({"name": "Un", "parent_id": self._root().id})
        self._old_shape()
        self.env.cr.execute(
            "UPDATE bf_bookmark_folder SET owner_id = NULL WHERE id = %s", (orpheline.id,))
        self.env.invalidate_all()

        with mute_logger("odoo.addons.bf_bookmarks.models.bookmark_folder"):
            moved = self.Folder._migrate_browser_roots()
        self.assertGreaterEqual(moved, 1, "les autres racines ont bien migré")
        # En sudo : sans propriétaire, l'`ir.rule` du perso refuse la racine à son
        # ex-usager lui-même, et l'essai tomberait pour une raison qui n'est pas la sienne.
        self.assertFalse(
            orpheline.sudo().with_context(active_test=False).child_ids.filtered("browser_root"),
            "une barre a été créée sous une racine qui n'est à personne")
        self.assertTrue(self._marked("toolbar"))

    # ------------------------------------------------------------------
    # Le plafond de suppressions
    # ------------------------------------------------------------------

    def test_the_ceiling_stops_a_mass_deletion(self):
        ops = [{"op": "delete", "id": f"f{10 ** 6 + index}"} for index in range(51)]
        with self.assertRaises(UserError):
            self._folder().extension_apply(ops)
        # Confirmé, le lot passe le plafond : chaque opération échoue pour son compte.
        result = self._folder().extension_apply(ops, confirmed=True)
        self.assertEqual(len(result["errors"]), 51)

    def test_the_context_cannot_lift_the_ceiling(self):
        """🔴 La faille d'une version précédente : une clé de contexte est fournie par l'appelant RPC.

        `confirmed` est un ARGUMENT de méthode. Le relire dans `self.env.context`
        ne faisait échouer aucun essai : aucun n'envoyait de contexte forgé.
        """
        ops = [{"op": "delete", "id": f"f{10 ** 6 + index}"} for index in range(51)]
        for cle in ("bf_confirmed", "confirmed", "bf_bookmarks_confirmed", "default_confirmed"):
            with self.assertRaises(UserError, msg=cle):
                self._folder().with_context(**{cle: True}).extension_apply(ops)

    def test_under_the_ceiling_nothing_changes(self):
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        marks = [self.Bookmark.with_user(self.user).create(
            {"name": f"S{index}", "url": f"https://s{index}.example/",
             "folder_id": toolbar.id}) for index in range(2)]
        result = self._folder().extension_apply(
            [{"op": "delete", "id": f"b{mark.id}"} for mark in marks])
        self.assertFalse(result["errors"])
        for mark in marks:
            self.assertFalse(mark.with_context(active_test=False).active)

    def test_a_browser_root_is_not_deletable_from_the_browser(self):
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        result = self._folder().extension_apply([{"op": "delete", "id": f"f{toolbar.id}"}])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("browser root", result["errors"][0]["message"])
        self.assertTrue(toolbar.with_context(active_test=False).active)

    def test_a_browser_root_is_not_renamable_from_the_browser(self):
        """🔴 Le DÉPLACEMENT d'un dossier marqué était bien refusé, le RENOMMAGE non :
        « PWNED », marque intacte. La note affirmait les deux.
        """
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        nom = toolbar.name
        result = self._folder().extension_apply([
            {"op": "update", "id": f"f{toolbar.id}", "title": "PWNED"}])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("is not renamed", result["errors"][0]["message"])
        self.assertEqual(toolbar.name, nom)
        self.assertEqual(toolbar.browser_root, "toolbar")

    def test_the_ceiling_counts_nodes_not_operations(self):
        """🔴 Le défaut, mot pour mot : 50 dossiers de 20
        signets, 50 opérations `delete`, 1 000 signets archivés sans confirmation et
        zéro erreur, parce que « 50 > 50 » est faux.

        Une opération `delete` sur un dossier archive TOUT son sous-arbre : le compte
        est donc un nombre de NŒUDS, le nœud visé plus ses descendants. C'est la même
        règle des deux côtés, serveur et extension.
        """
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        dossiers = self._folder().create(
            [{"name": f"D{index}", "parent_id": toolbar.id} for index in range(50)])
        self.Bookmark.with_user(self.user).create([
            {"name": f"S{index}-{rang}", "url": f"https://s{index}-{rang}.example/",
             "folder_id": dossier.id}
            for index, dossier in enumerate(dossiers) for rang in range(20)])
        ops = [{"op": "delete", "id": f"f{dossier.id}"} for dossier in dossiers]
        self.assertEqual(len(ops), 50, "50 opérations seulement : c'est tout le piège")

        with self.assertRaises(UserError):
            self._folder().extension_apply(ops)
        # Rien n'est parti : le refus est AVANT la première opération.
        self.assertTrue(all(dossiers.mapped("active")))
        self.assertEqual(
            self.Bookmark.search_count([("folder_id", "in", dossiers.ids)]), 1000)

        # Confirmé, le lot passe, et c'est bien 1 050 nœuds qui partent à l'archive.
        result = self._folder().extension_apply(ops, confirmed=True)
        self.assertEqual(result["errors"], [])
        self.assertFalse(self.Bookmark.search_count([("folder_id", "in", dossiers.ids)]))

    def test_one_operation_can_already_cross_the_ceiling(self):
        """La preuve la plus courte que le compte est en nœuds : UNE opération.

        Jeter un dossier de 60 signets, c'est 61 nœuds et un seul geste. Le plafond
        doit le voir ; à compter les opérations, il voyait 1.
        """
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        gros = self._folder().create({"name": "Gros", "parent_id": toolbar.id})
        self.Bookmark.with_user(self.user).create([
            {"name": f"G{index}", "url": f"https://g{index}.example/",
             "folder_id": gros.id} for index in range(60)])
        with self.assertRaises(UserError):
            self._folder().extension_apply([{"op": "delete", "id": f"f{gros.id}"}])
        self.assertTrue(gros.active)
        # Juste en dessous du plafond, la même opération passe sans rien demander.
        self.Bookmark.search([("folder_id", "=", gros.id)])[:15].unlink()
        result = self._folder().extension_apply([{"op": "delete", "id": f"f{gros.id}"}])
        self.assertEqual(result["errors"], [])
        self.assertFalse(gros.with_context(active_test=False).active)

    # ------------------------------------------------------------------
    # « Perso » n'est plus une destination
    # ------------------------------------------------------------------

    def test_no_view_offers_the_personal_root_as_a_destination(self):
        """Choisir « Perso » était accepté puis redirigé : la fiche montrait ensuite un
        autre dossier que celui qu'on avait choisi.

        Le domaine de chaque champ de destination exclut donc la racine du Perso —
        c'est-à-dire le seul dossier à la fois de premier niveau et de portée perso.
        """
        root = self._root()
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        cibles = [
            ("bf_bookmarks.bookmark_view_form", "folder_id"),
            ("bf_bookmarks.bookmark_view_form_quick", "folder_id"),
            ("bf_bookmarks.bookmark_import_view_form", "folder_id"),
            ("bf_bookmarks.bookmark_folder_view_form", "parent_id"),
        ]
        for xmlid, champ in cibles:
            arch = etree.fromstring(self.env.ref(xmlid).arch)
            noeuds = arch.xpath("//field[@name='%s']" % champ)
            self.assertTrue(noeuds, xmlid)
            domaine = noeuds[0].get("domain")
            self.assertTrue(domaine, "%s : %s est offert sans domaine" % (xmlid, champ))
            offerts = self._folder().search(safe_eval(domaine))
            self.assertNotIn(root, offerts, "%s propose encore la racine du Perso" % xmlid)
            self.assertIn(toolbar, offerts,
                          "%s ne propose pas « Barre de favoris »" % xmlid)

    def test_the_import_wizard_defaults_to_the_toolbar(self):
        """L'assistant proposait « Perso », et rangeait ailleurs."""
        defauts = self.env["bf.bookmark.import"].with_user(self.user).default_get(
            ["folder_id"])
        self.assertEqual(defauts["folder_id"], self._marked("toolbar").id)

    # ------------------------------------------------------------------
    # La cible archivée, le bouton Archiver, et où l'on tape
    # ------------------------------------------------------------------

    def test_the_import_refuses_an_archived_destination(self):
        """🔴 L'import cherchait sa cible parmi les ACTIFS : archivée, elle devenait
        invisible et il en créait une DEUXIÈME du même nom, puis une troisième. Or la
        montée crée justement cet état, en archivant « Importés du navigateur » — et
        l'ancien bouton « Importer mes favoris » de l'extension reste à l'écran le temps
        que le navigateur prenne la nouvelle : un clic faisait revenir les signets que
        la montée venait d'archiver.

        On ne désarchive pas tout seul : l'import REFUSE, en nommant le dossier.
        """
        W = self.env["bf.bookmark.import"].with_user(self.user)
        noeuds = [{"title": "À moi", "url": "https://a-moi.example/"}]
        W.import_from_browser(noeuds)
        toolbar = self._marked("toolbar")
        cible = toolbar.with_context(active_test=False).child_ids
        self.assertEqual(cible.mapped("name"), ["Imported from the browser"])
        # Rejoué sur une cible ACTIVE : rien de neuf, c'est l'acquis d'avant.
        W.import_from_browser(noeuds)
        self.assertEqual(len(toolbar.with_context(active_test=False).child_ids), 1)

        cible.write({"active": False})
        with self.assertRaises(UserError) as refus:
            W.import_from_browser(noeuds)
        # Le message NOMME le dossier et dit quoi faire : sans ça, la personne lit
        # « c'est archivé » sans savoir lequel, ni qu'il suffit de le restaurer.
        self.assertIn("Imported from the browser", str(refus.exception))
        self.assertIn("restore it", str(refus.exception))
        self.assertEqual(
            len(toolbar.with_context(active_test=False).child_ids), 1,
            "un deuxième « Importés du navigateur » est né à côté de l'archivé")
        # Restauré à la main, l'import repart.
        cible.write({"active": True})
        W.import_from_browser(noeuds)
        self.assertEqual(len(toolbar.with_context(active_test=False).child_ids), 1)

    def test_a_file_import_refuses_an_archived_subfolder(self):
        """Le même garde pour les sous-dossiers que le fichier recrée : sans lui, chaque
        import pose un jumeau ACTIF à côté de l'archivé (second chemin).
        """
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        arrivee = self._folder().create({"name": "Arrivée", "parent_id": toolbar.id})
        html = ('<DL><DT><H3>Clients</H3><DL>'
                '<DT><A HREF="https://client.example/">Client</A></DL></DL>')
        W = self.env["bf.bookmark.import"].with_user(self.user)
        self.assertEqual(W._import_html(html, arrivee)["folders"], 1)
        clients = arrivee.child_ids
        self.assertEqual(clients.mapped("name"), ["Clients"])

        clients.write({"active": False})
        with self.assertRaises(UserError) as refus:
            W._import_html(html, arrivee)
        self.assertIn("Clients", str(refus.exception))
        self.assertEqual(
            len(arrivee.with_context(active_test=False).child_ids), 1,
            "un jumeau actif de « Clients » est né à côté de l'archivé")

    def test_archiving_a_folder_descends_into_its_subtree(self):
        """🔴 Le bouton Archiver ordinaire n'écrivait que sur la ligne visée : archiver
        un dossier laissait ses signets ACTIFS sous un parent archivé.
        `extension_tree` ne les rendait pas, « Supprimés depuis le navigateur » ne les
        montrait pas, et `_refuse_under_archived` refusait ensuite toute écriture
        dessus, dont la docstring affirmait pourtant « rien n'y vit d'actif »
       .

        ⚠️ Et ce chemin ne pose PAS `archived_from_browser` : ce n'est pas le navigateur
        qui archive.
        """
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        haut = self._folder().create({"name": "Haut", "parent_id": toolbar.id})
        bas = self._folder().create({"name": "Bas", "parent_id": haut.id})
        # Un sous-dossier que la personne avait rangé elle-même, portant un signet
        # encore ACTIF : le fantôme, que le balayage emporte aussi.
        deja = self._folder().create({"name": "Déjà rangé", "parent_id": haut.id})
        deja.write({"active": False})
        signets = self.Bookmark.with_user(self.user).create([
            {"name": "A", "url": "https://a.example/", "folder_id": haut.id},
            {"name": "B", "url": "https://b.example/", "folder_id": bas.id},
            {"name": "C", "url": "https://c.example/", "folder_id": deja.id}])
        self.assertTrue(all(signets.mapped("active")))

        haut.write({"active": False})

        dossiers = (haut | bas | deja).with_context(active_test=False)
        signets = signets.with_context(active_test=False)
        self.assertFalse(any(dossiers.mapped("active")), "un dossier est resté actif")
        self.assertFalse(any(signets.mapped("active")),
                         "un signet est resté ACTIF sous un parent archivé")
        self.assertFalse(any(dossiers.mapped("archived_from_browser")))
        self.assertFalse(any(signets.mapped("archived_from_browser")))
        self.assertFalse(any(signets.mapped("archived_date")))
        # Le désarchivage ne remonte que ce qu'on désarchive.
        haut.with_context(active_test=False).write({"active": True})
        self.assertFalse(bas.with_context(active_test=False).active)
        self.assertFalse(signets[0].active)

    def test_the_browser_path_still_marks_what_it_archives(self):
        """Contre-épreuve : la descente du bouton Archiver ne déteint pas sur le chemin
        du navigateur. `_archive_from_browser` marque ce qu'il archive — l'ACTIF, et lui
        seul, une fois — et « Restaurer » ressort exactement ça.
        """
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        haut = self._folder().create({"name": "Haut", "parent_id": toolbar.id})
        bas = self._folder().create({"name": "Bas", "parent_id": haut.id})
        a_elle = self._folder().create({"name": "Rangé à la main", "parent_id": haut.id})
        signet = self.Bookmark.with_user(self.user).create(
            {"name": "B", "url": "https://b.example/", "folder_id": bas.id})
        a_elle.write({"active": False})

        result = self._folder().extension_apply([{"op": "delete", "id": f"f{haut.id}"}])
        self.assertEqual(result["errors"], [])
        for dossier in (haut, bas, a_elle):
            self.assertFalse(dossier.with_context(active_test=False).active)
        self.assertTrue(haut.with_context(active_test=False).archived_from_browser)
        self.assertTrue(bas.with_context(active_test=False).archived_from_browser)
        self.assertTrue(signet.with_context(active_test=False).archived_from_browser)
        self.assertFalse(
            a_elle.with_context(active_test=False).archived_from_browser,
            "ce qu'elle avait rangé est devenu une suppression du navigateur")

        haut.with_context(active_test=False).action_restore_from_browser()
        self.assertTrue(bas.with_context(active_test=False).active)
        self.assertTrue(signet.with_context(active_test=False).active)
        self.assertFalse(a_elle.with_context(active_test=False).active,
                         "« Restaurer » a ressorti ce qu'elle avait rangé elle-même")

    def test_the_personal_root_is_no_place_to_type_in(self):
        """Sur la fiche de la racine du Perso, les deux listes étaient modifiables en
        ligne : la ligne qu'on y tapait était créée à la racine, donc redirigée vers la
        barre, et elle DISPARAISSAIT de la liste où on venait de la taper . Elles sont en lecture seule là, et là seulement, et un encadré dit
        où taper.
        """
        toolbar = self._folder()._ensure_browser_roots(["toolbar"])
        racine = {"parent_id": False, "scope": "personal"}
        ailleurs = {"parent_id": toolbar.id, "scope": "personal"}
        arch = etree.fromstring(
            self.env.ref("bf_bookmarks.bookmark_folder_view_form").arch)
        for champ in ("bookmark_ids", "child_ids"):
            noeuds = arch.xpath("//field[@name='%s']" % champ)
            self.assertEqual(len(noeuds), 1, champ)
            quand = noeuds[0].get("readonly")
            self.assertTrue(quand, "%s se tape encore sur la racine du Perso" % champ)
            self.assertTrue(safe_eval(quand, dict(racine)),
                            "%s reste modifiable sur la racine du Perso" % champ)
            self.assertFalse(safe_eval(quand, dict(ailleurs)),
                             "%s n'est plus modifiable dans un dossier ordinaire" % champ)
        encadres = [noeud for noeud in arch.xpath("//div[@invisible]")
                    if "alert" in (noeud.get("class") or "")]
        self.assertEqual(len(encadres), 1, "l'encadré qui dit où taper manque")
        cache = encadres[0].get("invisible")
        self.assertFalse(safe_eval(cache, dict(racine)), "l'encadré ne se montre pas")
        self.assertTrue(safe_eval(cache, dict(ailleurs)), "l'encadré se montre partout")
