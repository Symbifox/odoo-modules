# -*- coding: utf-8 -*-
"""Les dossiers de signets, et la portée qui décide qui les voit.

Une portée est portée par la RACINE d'un arbre : entreprise, département, projet ou
personne. Chaque sous-dossier et chaque signet recopie la cible de sa racine, pour
que les règles d'accès se lisent sur la fiche elle-même, sans remonter l'arbre.

🔴 Odoo ne vérifie les règles d'une écriture QUE sur l'état d'avant. Sans le
contrôle d'après (`_check_target_after_write`), une personne pourrait changer la
portée de son dossier perso en « entreprise » : la règle du propriétaire passe sur
l'état d'avant, et le dossier apparaît dans le navigateur de tout le personnel.
"""
import hashlib
import json
import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.misc import get_lang

_logger = logging.getLogger(__name__)

SCOPES = [
    ("company", "Company-wide"),
    ("department", "Team (department)"),
    ("project", "Team (project)"),
    ("personal", "Personal"),
]

# La cible de chaque portée : le seul champ qui doit être rempli.
TARGET_FIELD = {
    "company": "company_id",
    "department": "department_id",
    "project": "project_id",
    "personal": "owner_id",
}
TARGET_FIELDS = ("scope", "company_id", "department_id", "project_id", "owner_id")

# Au-delà, `extension_tree` et `complete_name` récursent trop profond.
MAX_DEPTH = 20
# Ce que l'extension peut envoyer en une passe.
MAX_OPS = 500

# L'ordre des sections dans le navigateur.
SCOPE_ORDER = {"company": 0, "department": 1, "project": 2, "personal": 3}

# Les racines de signets d'un navigateur. Le Perso de chaque personne porte un dossier
# marqué par racine, et c'est CE dossier que l'extension reflète : la barre de favoris
# du navigateur montre le contenu de « Barre de favoris », au lieu d'un dossier
# « Symbifox » qui ajoutait deux niveaux avant les signets de la personne.
BROWSER_ROOTS = [
    ("toolbar", "Bookmarks bar"),
    ("other", "Other bookmarks"),
    ("mobile", "Mobile bookmarks"),
    # Firefox a une quatrième racine, que les navigateurs Chromium n'ont pas.
    ("menu", "Favourites menu"),
]
BROWSER_ROOT_ORDER = [kind for kind, _label in BROWSER_ROOTS]

# Combien de NŒUDS l'extension peut archiver en une passe sans le demander deux fois.
# 🔴 Des nœuds, pas des opérations : un `delete` sur un dossier emporte tout son
# sous-arbre, et compter les gestes laissait passer 50 dossiers de 20 signets, soit
# 1 000 signets, sans rien demander. Voir `_deleted_node_count`.
# 🔴 Ce plafond n'est pas une défense contre un client malveillant (c'est lui qui passe
# `confirmed`), c'est un filet contre une passe folle : un profil réinitialisé ou une
# synchronisation du navigateur qui écrase tout ferait remonter la table rase.
MAX_DELETES = 50


def browser_root_name(env, kind):
    """Le nom du dossier marqué, dans la langue de la personne.

    Les noms sont écrits en anglais dans la source ; le français vient de
    `i18n/fr_CA.po`, selon la langue portée par l'`env`.

    - `_()` cherche la langue dans le `self` ou l'`env` de la pile ; une FONCTION de
      module n'en a pas, et Odoo journalise alors « no translation language
      detected » avec toute la pile, À CHAQUE NOM. `env._()` la porte, et c'est un
      vrai bruit de journal supprimé ;
    - une branche par genre ne demande qu'UNE traduction, là où un dictionnaire des
      quatre noms les demanderait toutes les quatre à chaque appel.
    """
    if not env.lang:
        # Appel de l'extension sans langue (XML-RPC par clé) : la langue de la société, sinon
        # le nom stocké du dossier sortait en anglais depuis la bascule de la source.
        env = env(context=dict(env.context, lang=get_lang(env).code))
    if kind == "toolbar":
        return env._("Bookmarks bar")
    if kind == "other":
        return env._("Other bookmarks")
    if kind == "mobile":
        return env._("Mobile bookmarks")
    return env._("Favourites menu")


class BookmarkFolder(models.Model):
    _name = "bf.bookmark.folder"
    _description = "Bookmark folder"
    _parent_store = True
    _order = "sequence, name, id"
    _rec_names_search = ["name", "complete_name"]

    name = fields.Char(string="Name", required=True)
    complete_name = fields.Char(
        string="Path", compute="_compute_complete_name", store=True, recursive=True)
    sequence = fields.Integer(string="Sequence order", default=10)
    active = fields.Boolean(default=True)
    parent_id = fields.Many2one(
        "bf.bookmark.folder", string="Parent folder", ondelete="cascade", index=True)
    parent_path = fields.Char(index=True)
    child_ids = fields.One2many("bf.bookmark.folder", "parent_id", string="Subfolders")
    bookmark_ids = fields.One2many("bf.bookmark", "folder_id", string="Bookmarks")
    bookmark_count = fields.Integer(string="Number of bookmarks", compute="_compute_bookmark_count")

    scope = fields.Selection(SCOPES, string="Scope", required=True, index=True)
    company_id = fields.Many2one("res.company", string="Company", index=True)
    department_id = fields.Many2one("hr.department", string="Department", index=True)
    project_id = fields.Many2one("project.project", string="Project", index=True)
    owner_id = fields.Many2one("res.users", string="Owner", index=True)

    browser_root = fields.Selection(
        BROWSER_ROOTS, string="Browser root", readonly=True, copy=False, index=True,
        help="This folder mirrors a browser bookmark root. It is placed "
             "by the extension, never by hand, and cannot be deleted from "
             "the browser.")

    # 🔴 L'unicité du dossier marqué se tient EN BASE, pas seulement dans
    # `_check_browser_root` : une contrainte Python ne voit pas la transaction d'à côté,
    # et deux postes qui demandent leurs racines à la même seconde en créaient deux.
    # L'extension en choisissait alors un au hasard, et le
    # contenu de la barre se partageait entre les deux. En Postgres, deux NULL ne sont
    # pas égaux : les dossiers sans marque ne se gênent pas.
    _sql_constraints = [
        ("browser_root_uniq", "unique(parent_id, browser_root)",
         "This Personal section already has a folder for that browser root."),
    ]

    can_edit = fields.Boolean(string="Editable", compute="_compute_can_edit",
                              search="_search_can_edit")
    archived_from_browser = fields.Boolean(
        string="Deleted from the browser", readonly=True, copy=False,
        help="Archived by a delete made in the browser. Can be restored.")
    archived_date = fields.Datetime(string="Deleted on", readonly=True, copy=False)

    @api.depends("name", "parent_id.complete_name")
    def _compute_complete_name(self):
        for folder in self:
            if folder.parent_id:
                folder.complete_name = f"{folder.parent_id.complete_name} / {folder.name}"
            else:
                folder.complete_name = folder.name

    @api.depends_context("uid")
    def _compute_bookmark_count(self):
        counts = dict(self.env["bf.bookmark"]._read_group(
            [("folder_id", "in", self.ids)], ["folder_id"], ["__count"]))
        for folder in self:
            folder.bookmark_count = counts.get(folder, 0)

    @api.depends_context("uid")
    def _compute_can_edit(self):
        for folder in self:
            folder.can_edit = bool(folder.id) and folder.has_access("write")

    def _search_can_edit(self, operator, value):
        """Les dossiers où l'usager peut écrire : pour ne proposer que ceux-là.

        Le droit se lit par racine (toute une arborescence partage la cible de sa
        racine, donc les mêmes règles), puis s'étend à la descendance.
        """
        if operator not in ("=", "!=") or not isinstance(value, bool):
            raise UserError(_("Search is not supported on \"Editable\"."))
        roots = self.search([("parent_id", "=", False)])
        writable_roots = roots.filtered(lambda r: r.has_access("write"))
        ids = self.search([("id", "child_of", writable_roots.ids)]).ids if writable_roots else []
        positive = (operator == "=") == value
        return [("id", "in" if positive else "not in", ids)]

    # ------------------------------------------------------------------
    # La cible
    # ------------------------------------------------------------------

    def _target_vals(self):
        """La cible de ce dossier, à recopier telle quelle sur ses descendants."""
        self.ensure_one()
        return {
            "scope": self.scope,
            "company_id": self.company_id.id,
            "department_id": self.department_id.id,
            "project_id": self.project_id.id,
            "owner_id": self.owner_id.id,
        }

    @api.model
    def _normalize_target(self, vals):
        """Garde le seul champ de cible que la portée demande, et déduit la société.

        La société d'un dossier de département ou de projet est celle du département
        ou du projet, à défaut la société courante : c'est elle qui borne ce qu'un
        responsable des signets voit. Un dossier perso n'a pas de société.

        ⚠️ Lu avec les droits de l'appelant, jamais en sudo : qui ne peut pas lire le
        département ou le projet ne peut pas non plus y écrire, et un sudo ici
        rendait le nom d'un projet privé à qui ne le voit pas.
        """
        scope = vals.get("scope")
        if scope not in TARGET_FIELD:
            return vals
        keep = TARGET_FIELD[scope]
        for field in ("company_id", "department_id", "project_id", "owner_id"):
            if field != keep:
                vals[field] = False
        if scope == "company" and not vals.get("company_id"):
            vals["company_id"] = self.env.company.id
        elif scope == "personal" and not vals.get("owner_id"):
            vals["owner_id"] = self.env.uid
        elif scope == "department" and vals.get("department_id"):
            dept = self.env["hr.department"].browse(vals["department_id"])
            vals["company_id"] = dept.company_id.id or self.env.company.id
        elif scope == "project" and vals.get("project_id"):
            project = self.env["project.project"].browse(vals["project_id"])
            vals["company_id"] = project.company_id.id or self.env.company.id
        return vals

    @api.model
    def _default_root_name(self, vals):
        scope = vals.get("scope")
        if scope == "company":
            return self.env["res.company"].browse(vals["company_id"]).name
        if scope == "department" and vals.get("department_id"):
            return self.env["hr.department"].browse(vals["department_id"]).name
        if scope == "project" and vals.get("project_id"):
            return self.env["project.project"].browse(vals["project_id"]).name
        return _("Personal")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # 🔴 La marque ne se pose jamais par l'API publique, sudo compris : elle dit
            # quel dossier reçoit le contenu d'une racine du navigateur, et la poser sur
            # un dossier d'entreprise y ferait verser les signets perso de chacun.
            # Le seul chemin est `_ensure_browser_roots_on`, qui écrit par `super()`.
            # ⚠️ Une valeur VIDE passe : `default_get` et le formulaire en rendent une,
            # et refuser `False` interdirait de créer un dossier tout court. Ce qui est
            # refusé, c'est de DÉSIGNER une racine ; un `ir.default` posé par un usager
            # (le contournement d'une version précédente) en désigne une, donc il est refusé.
            if vals.get("browser_root"):
                raise AccessError(_("The browser root is placed by the "
                                    "extension."))
            if vals.get("parent_id"):
                parent = self._mirror_target(self.browse(vals["parent_id"]))
                vals["parent_id"] = parent.id
                vals.update(parent._target_vals())
            else:
                vals.setdefault("scope", "personal")
                self._normalize_target(vals)
                if not vals.get("name"):
                    vals["name"] = self._default_root_name(vals)
        records = super().create(vals_list)
        # Après le contrôle de création d'Odoo : sinon la contrainte répondrait,
        # à qui n'a aucun droit, qu'une racine existe déjà pour telle cible.
        records._check_single_root()
        return records

    def write(self, vals):
        """🔴 Aucune clé de contexte ne dispense des contrôles.

        Une première version sautait le contrôle d'après quand le contexte portait
        un drapeau de propagation. Le contexte d'un appel RPC est fourni par
        l'appelant : n'importe quel employé pouvait le poser et publier un dossier
        dans la section Entreprise. La propagation passe maintenant par
        `_propagate_target`, qui écrit sans repasser par ici.
        """
        # Ni poser une marque, ni retirer celle d'un dossier qui en porte une : le
        # reflet suivrait alors un autre dossier, ou plus aucun.
        if vals.get("browser_root") or ("browser_root" in vals and any(self.mapped("browser_root"))):
            raise AccessError(_("The browser root is placed by the extension."))
        if vals.get("parent_id"):
            vals = dict(vals, parent_id=self._mirror_target(
                self.browse(vals["parent_id"])).id)
        moves_target = bool(set(vals) & (set(TARGET_FIELDS) | {"parent_id"}))
        # 🔴 Archiver un dossier DESCEND dans son sous-arbre : voir `_archive_subtree`.
        # Le bouton Archiver ordinaire n'écrivait que sur la ligne visée, et
        # laissait les signets ACTIFS sous un parent archivé. Le désarchivage, lui, ne remonte rien tout seul.
        archiving = "active" in vals and not vals["active"]
        if not moves_target:
            super().write(vals)
            if archiving:
                self._archive_subtree()
            return True
        # Chaque dossier peut changer de cible différemment (un nouveau parent la
        # dicte, une racine la reçoit), d'où l'écriture un par un.
        for folder in self:
            folder_vals = dict(vals)
            parent_id = folder_vals.get("parent_id", folder.parent_id.id)
            if parent_id:
                folder_vals.update(self.browse(parent_id)._target_vals())
            else:
                folder_vals.setdefault("scope", folder.scope)
                for field in ("company_id", "department_id", "project_id", "owner_id"):
                    folder_vals.setdefault(field, folder[field].id)
                self._normalize_target(folder_vals)
            super(BookmarkFolder, folder).write(folder_vals)
            folder._propagate_target()
        self._check_target_after_write()
        self._check_single_root()
        if archiving:
            self._archive_subtree()
        return True

    def unlink(self):
        """🔴 Un dossier marqué ne s'efface pas : il s'archive.

        Depuis cette version, « Barre de favoris » porte la TOTALITÉ des signets perso d'une
        personne, en une seule ligne de la vue liste — offerte avec l'action Supprimer
        standard, et sans archive. Toute suppression venue du
        navigateur archive ; celle-là effaçait, et le garde qui refuse la suppression
        *depuis le navigateur* donnait l'impression que le dossier était protégé.

        Le refus vaut aussi pour un ANCÊTRE : `parent_id` est en `ondelete="cascade"`,
        donc effacer la racine perso emporterait la barre et tout son contenu.
        """
        if self.ids:
            marked = self.with_context(active_test=False).search(
                [("id", "child_of", self.ids), ("browser_root", "!=", False)], limit=1)
            if marked:
                raise UserError(_(
                    "\"%s\" mirrors a browser root: it is not erased. "
                    "Archive it, or empty it of its contents.",
                    marked.complete_name))
        return super().unlink()

    def _propagate_target(self):
        """Recopie la cible de ce dossier sur toute sa descendance, puis la contrôle."""
        self.ensure_one()
        descendants = self.search([("id", "child_of", self.id), ("id", "!=", self.id)])
        if descendants:
            super(BookmarkFolder, descendants).write(self._target_vals())
            descendants._check_target_after_write()

    def _check_target_after_write(self):
        """Refuse une écriture qui mène un dossier là où on n'a pas le droit d'écrire."""
        self.flush_recordset()
        self.invalidate_recordset()
        self.check_access("write")
        self.bookmark_ids._check_target_after_write()

    @api.constrains("parent_id")
    def _check_parent_cycle(self):
        if self._has_cycle():
            raise ValidationError(_("A folder cannot contain itself."))

    @api.constrains("parent_id")
    def _check_depth(self):
        # Une profondeur sans borne fait tomber `extension_tree` (récursion) pour
        # tous ceux qui voient la section.
        for folder in self:
            # « 12/40/41/ » : trois dossiers, donc deux niveaux sous la racine.
            if folder.parent_path and folder.parent_path.count("/") - 1 > MAX_DEPTH:
                raise ValidationError(_(
                    "Too many folder levels (%s at most).", MAX_DEPTH))

    @api.constrains(*TARGET_FIELDS, "parent_id")
    def _check_target(self):
        for folder in self:
            keep = TARGET_FIELD[folder.scope]
            if not folder[keep]:
                raise ValidationError(_("A folder of this scope must have "
                                        "a target."))
            if folder.parent_id and folder._target_vals() != folder.parent_id._target_vals():
                raise ValidationError(_(
                    "Folder \"%s\" does not have its parent folder's scope.",
                    folder.name))

    @api.constrains("browser_root", "parent_id", "scope", "owner_id")
    def _check_browser_root(self):
        """Un dossier marqué est un enfant direct d'une racine perso, et unique chez elle.

        🔴 Contrôle de place et non de chemin : il tient quel que soit l'appel qui a
        écrit (valeurs, `default_*` du contexte, sudo, commande one2many), comme
        `_check_derived_fields` le fait pour les signets.
        """
        for folder in self.filtered("browser_root"):
            parent = folder.parent_id
            if folder.scope != "personal" or not parent or parent.parent_id \
                    or parent.scope != "personal" or parent.owner_id != folder.owner_id:
                raise ValidationError(_(
                    "A browser root is a top-level folder of the Personal section."))
            twins = self.sudo().with_context(active_test=False).search_count([
                ("id", "!=", folder.id),
                ("parent_id", "=", parent.id),
                ("browser_root", "=", folder.browser_root),
            ])
            if twins:
                raise ValidationError(_(
                    "This Personal section already has a folder for that browser root."))

    def _check_single_root(self):
        """Une seule racine par cible. Appelé APRÈS les contrôles d'accès."""
        for folder in self.filtered(lambda f: not f.parent_id):
            field = TARGET_FIELD[folder.scope]
            twins = self.sudo().with_context(active_test=False).search_count([
                ("id", "!=", folder.id),
                ("parent_id", "=", False),
                ("scope", "=", folder.scope),
                (field, "=", folder[field].id),
            ])
            if twins:
                raise ValidationError(_(
                    "There is already a root folder for that target. Add "
                    "a subfolder instead."))

    # ------------------------------------------------------------------
    # La racine d'entreprise
    # ------------------------------------------------------------------

    @api.model
    def _ensure_company_roots(self, companies=None):
        """Une racine d'entreprise par société, avec un premier signet vers Odoo.

        Sans elle, personne n'a rien d'imposé tant qu'un responsable n'a pas pensé
        à la créer, et l'extension n'a l'air de rien faire. Appelé à l'installation,
        à la montée qui l'introduit, et à la volée quand quelqu'un ouvre ses signets
        (une société neuve l'obtient donc au premier usage). Ne touche jamais une
        racine existante (active ou archivée).
        """
        Folder = self.sudo().with_context(active_test=False)
        if companies is None:
            # Seulement les sociétés qui sont la société principale d'au moins un
            # employé actif : une société d'archive (« ancienne », « avant
            # incorporation ») ferait sinon une section vide dans chaque barre.
            users = self.env["res.users"].sudo().search([("share", "=", False)])
            companies = users.company_id
        base_url = self.env["ir.config_parameter"].sudo().get_param("web.base.url", "")
        created = Folder.browse()
        for company in companies:
            if Folder.search_count([("parent_id", "=", False), ("scope", "=", "company"),
                                    ("company_id", "=", company.id)]):
                continue
            root = Folder.create({"scope": "company", "company_id": company.id,
                                  "name": company.name})
            if base_url.startswith(("http://", "https://")):
                self.env["bf.bookmark"].sudo().create({
                    "name": _("%s's Odoo", company.name),
                    "url": base_url.rstrip("/") + "/odoo",
                    "folder_id": root.id,
                })
            created |= root
        return created

    # ------------------------------------------------------------------
    # La racine perso
    # ------------------------------------------------------------------

    @api.model
    def _personal_root(self):
        """La racine perso de l'usager courant, créée au besoin."""
        root = self.with_context(active_test=False).search([
            ("parent_id", "=", False),
            ("scope", "=", "personal"),
            ("owner_id", "=", self.env.uid),
        ], limit=1)
        if not root:
            root = self.create({"scope": "personal", "owner_id": self.env.uid})
        elif not root.active:
            root.active = True
        return root

    @api.model
    def _ensure_browser_roots(self, kinds=None):
        """Les dossiers marqués du Perso de l'usager courant, créés au besoin.

        `kinds` dit quelles racines le navigateur qui appelle possède réellement :
        Chromium en a trois, Firefox quatre, et la racine mobile n'existe pas partout.
        Une valeur hors de la sélection est ignorée sans rien dire : l'appel vient d'un
        client, et il ne décide que de SON Perso.
        """
        return self._ensure_browser_roots_on(self._personal_root(), kinds)

    @api.model
    def _ensure_browser_roots_on(self, root, kinds=None):
        """Même chose, sur une racine perso donnée : la migration passe par ici."""
        root.ensure_one()
        wanted = {k for k in (kinds or []) if k in BROWSER_ROOT_ORDER}
        # Sans la barre, ce qui est déjà au Perso n'a nulle part où aller, et un signet
        # neuf non plus : elle existe donc toujours.
        wanted.add("toolbar")
        existing = {}
        for child in root.with_context(active_test=False).child_ids:
            if child.browser_root:
                existing.setdefault(child.browser_root, child)
        marked = self.browse()
        for kind in BROWSER_ROOT_ORDER:
            folder = existing.get(kind)
            if not folder and kind in wanted:
                # 🔴 Par `super()` : notre `create` refuse la marque à tout le monde.
                # Les champs de cible sont recopiés du parent, comme il l'aurait fait.
                folder = super().create(dict(
                    root._target_vals(), name=browser_root_name(self.env, kind),
                    parent_id=root.id, browser_root=kind))
            elif folder and not folder.active and kind in wanted:
                # 🔴 `kind in wanted` : sans lui, un dossier marqué qu'on archive se
                # rallumait à la page suivante même pour une racine que le navigateur
                # n'a pas. Un `mobile` créé une fois par un poste qui l'annonçait ne
                # pouvait plus être rangé : ni archivé, ni supprimé depuis le
                # navigateur, ni démarqué.
                folder.active = True
            if folder:
                marked |= folder
        # Les dossiers marqués passent avant ce qu'on ajouterait au Perso, et gardent
        # entre eux l'ordre des racines du navigateur.
        for position, folder in enumerate(marked):
            if folder.sequence != position + 1:
                folder.sequence = position + 1
        return marked

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        # 🔴 Les défauts sont ajoutés APRÈS le garde de `create` (`_add_missing_default_
        # values`) : un `ir.default` par usager poserait donc la marque sans jamais
        # passer devant lui. C'est le contournement trouvé sur les
        # propositions.
        vals.pop("browser_root", None)
        # 🔴 Le PARENT se redirige ici aussi. `create` ne redirige que ce qui est dans
        # `vals`, et les défauts, eux, sont ajoutés DANS `super().create()`, donc après
        # le garde : `default_parent_id` dans le contexte d'un appel RPC, ou un
        # `ir.default` posé par l'usager, déposaient un dossier à la racine du Perso,
        # que ne reflète aucune racine du navigateur.
        if vals.get("parent_id"):
            parent = self.browse(vals["parent_id"])
            # Un défaut qui nomme un dossier illisible : `create` le refusera de
            # lui-même, et `_mirror_target` n'a pas à lire la fiche d'autrui.
            if parent.exists() and parent.has_access("read"):
                vals["parent_id"] = self._mirror_target(parent).id
        return vals

    @api.model
    def _default_folder(self):
        """Le dossier proposé pour un signet neuf : la barre de favoris du Perso.

        La racine perso serait acceptée puis redirigée, et le formulaire d'ajout
        rapide afficherait un dossier qui n'est pas celui où le signet atterrit.
        """
        return self._mirror_target(self._personal_root())

    @api.model
    def _mirror_target(self, folder):
        """Où va vraiment ce qu'on range dans une racine perso : sa barre de favoris.

        Depuis cette version, une racine perso ne porte que ses dossiers marqués. Un signet ou
        un dossier posé à la racine ne serait reflété par aucune racine du navigateur,
        donc invisible là où la personne l'attend : on le range dans « Barre de
        favoris ». La redirection vaut pour tous les chemins d'écriture (page Signets,
        bouton « + », assistant d'import, opérations de l'extension).
        """
        if not folder or folder.parent_id or folder.scope != "personal":
            return folder
        toolbar = self._ensure_browser_roots_on(folder, ["toolbar"]).filtered(
            lambda f: f.browser_root == "toolbar")
        return toolbar or folder

    @api.model
    def _migrate_browser_roots(self):
        """Donne sa barre de favoris à chaque Perso, et y descend ce qui était
        à la racine, dans le même ordre.

        Les nœuds ARCHIVÉS descendent aussi : restaurés plus tard à la racine du Perso,
        ils ne seraient reflétés par rien, donc invisibles dans le navigateur.
        """
        Folder = self.sudo().with_context(active_test=False)
        moved = 0
        for root in Folder.search([("parent_id", "=", False), ("scope", "=", "personal")]):
            if not root.owner_id:
                # 🔴 Un `res.users` effacé laisse `scope = 'personal'` avec `owner_id`
                # nul : la clé étrangère est en `SET NULL`. Créer une barre sous cette
                # racine ferait lever `_check_target` (« une cible est obligatoire »)
                # en pleine fenêtre de pose, pour une racine qui n'est à personne.
                _logger.warning(
                    "bf_bookmarks Perso root %s has no owner, skipped",
                    root.id)
                continue
            # Le dossier porte un nom, et ce nom est celui de SA personne : une
            # migration n'a pas de langue du tout, et c'est celle du propriétaire qui
            # est la bonne.
            chez_elle = Folder.with_context(
                lang=root.owner_id.lang or self.env.lang or "en_US")
            toolbar = chez_elle._ensure_browser_roots_on(root, ["toolbar"]).filtered(
                lambda f: f.browser_root == "toolbar")
            items = [(f.sequence, 0, f.id, f) for f in root.child_ids if not f.browser_root]
            items += [(b.sequence, 1, b.id, b) for b in root.bookmark_ids]
            for position, record in enumerate(r[3] for r in sorted(items, key=lambda i: i[:3])):
                field = "parent_id" if record._name == self._name else "folder_id"
                record.write({field: toolbar.id, "sequence": (position + 1) * 10})
                moved += 1
        return moved

    # ------------------------------------------------------------------
    # L'extension
    # ------------------------------------------------------------------

    @api.model
    def extension_tree(self, browser_roots=None):
        """L'arbre que l'extension recopie dans le navigateur.

        Une section par racine visible, dans l'ordre entreprise, départements,
        projets, perso. Le droit d'écrire se lit UNE fois par section : tous les
        dossiers d'une racine ont la même cible, donc les mêmes règles.

        `browser_roots` nomme les racines de signets du navigateur qui appelle
        (`toolbar`, `other`, `mobile`, `menu`). Les dossiers marqués du Perso sont
        créés au besoin, et chacun porte sa marque dans l'arbre rendu : c'est elle
        qui dit à l'extension quelle racine du navigateur reflète quel dossier.
        """
        self._ensure_browser_roots(browser_roots)
        self._ensure_company_roots(self.env.user.company_id)
        folders = self.search([])
        bookmarks = self.env["bf.bookmark"].search([("folder_id", "in", folders.ids)])
        by_parent = {}
        for folder in folders:
            by_parent.setdefault(folder.parent_id.id, []).append(folder)
        marks_by_folder = {}
        for mark in bookmarks:
            marks_by_folder.setdefault(mark.folder_id.id, []).append(mark)

        def node(folder, writable):
            items = [(f.sequence, 0, f.id, f) for f in by_parent.get(folder.id, [])]
            items += [(b.sequence, 1, b.id, b) for b in marks_by_folder.get(folder.id, [])]
            children = []
            for _seq, kind, _id, rec in sorted(items, key=lambda i: i[:3]):
                if kind == 0:
                    children.append(node(rec, writable))
                else:
                    children.append({"id": f"b{rec.id}", "kind": "bookmark",
                                     "title": rec.name, "url": rec.url})
            node_vals = {"id": f"f{folder.id}", "kind": "folder", "title": folder.name,
                         "children": children}
            if folder.browser_root:
                node_vals["browser_root"] = folder.browser_root
            return node_vals

        roots = sorted(by_parent.get(False, []),
                       key=lambda f: (SCOPE_ORDER[f.scope], f.sequence, f.name, f.id))
        sections = []
        for root in roots:
            writable = root.has_access("write")
            section = node(root, writable)
            section.update({"scope": root.scope, "writable": writable})
            sections.append(section)
        body = json.dumps(sections, sort_keys=True, ensure_ascii=False)
        return {
            "schema": 1,
            "personal_root": f"f{self._personal_root().id}",
            "sections": sections,
            "hash": hashlib.sha256(body.encode()).hexdigest(),
        }

    @api.model
    def widget_data(self):
        """Ce que l'icône de la barre et la page Signets affichent.

        L'arbre de l'extension (mêmes droits), plus mes favoris et mes récents, et
        l'icône de chaque signet. Les icônes ne sont rendues que pour des signets
        que la personne vient de lire avec ses droits.
        """
        tree = self.extension_tree()
        Bookmark = self.env["bf.bookmark"]
        favorites, recents = Bookmark._favorites_and_recents()
        ids = set(favorites.ids) | set(recents.ids)

        def collect(node):
            if node["kind"] == "bookmark":
                ids.add(int(node["id"][1:]))
            for child in node.get("children", []):
                collect(child)

        for section in tree["sections"]:
            collect(section)
        marks = Bookmark.browse(list(ids))
        icons = marks._icons()
        fav_ids = set(favorites.ids)

        def decorate(node):
            if node["kind"] == "bookmark":
                rid = int(node["id"][1:])
                node["icon"] = icons.get(rid)
                node["favorite"] = rid in fav_ids
            for child in node.get("children", []):
                decorate(child)

        for section in tree["sections"]:
            decorate(section)

        def flat(bookmark):
            return {"id": f"b{bookmark.id}", "kind": "bookmark", "title": bookmark.name,
                    "url": bookmark.url, "icon": icons.get(bookmark.id),
                    "favorite": bookmark.id in fav_ids}

        tree["favorites"] = [flat(b) for b in favorites]
        tree["recents"] = [flat(b) for b in recents]
        return tree

    @api.model
    def _parse_node_id(self, node_id, kind=None):
        """« f12 » → dossier 12, « b7 » → signet 7. Refuse tout le reste.

        « Introuvable » et « pas à vous » rendent le MÊME message : sinon l'appel
        dirait quels identifiants existent chez les autres.
        """
        if not isinstance(node_id, str) or len(node_id) < 2 or not node_id[1:].isdigit():
            raise UserError(_("Invalid node identifier."))
        prefix, rid = node_id[0], int(node_id[1:])
        if prefix == "f" and kind in (None, "folder"):
            record = self.browse(rid)
        elif prefix == "b" and kind in (None, "bookmark"):
            record = self.env["bf.bookmark"].browse(rid)
        else:
            raise UserError(_("Invalid node identifier."))
        if not record.exists() or not record.has_access("read"):
            raise UserError(_("Node not found."))
        return record

    @api.model
    def _place(self, record, parent, index):
        """Met `record` à la position `index` parmi les enfants de `parent`.

        🔴 Les dossiers marqués ne se renumérotent pas : leur rang dit l'ordre des
        racines du navigateur, et un `_place` dans la racine perso les mélangerait.
        """
        siblings = [(f.sequence, 0, f.id, f) for f in parent.child_ids
                    if f != record and not f.browser_root]
        siblings += [(b.sequence, 1, b.id, b) for b in parent.bookmark_ids if b != record]
        ordered = [s[3] for s in sorted(siblings, key=lambda s: s[:3])]
        if not isinstance(index, int) or index < 0 or index > len(ordered):
            index = len(ordered)
        ordered.insert(index, record)
        for position, sibling in enumerate(ordered):
            if sibling.sequence != (position + 1) * 10:
                sibling.sequence = (position + 1) * 10

    @api.model
    def _deleted_node_count(self, node_id):
        """Combien de NŒUDS une suppression emporte : le nœud visé et sa descendance.

        🔴 Le plafond comptait des OPÉRATIONS : un `delete` sur un dossier archive tout
        son sous-arbre, donc 50 dossiers de 20 signets valaient 50 opérations et
        1 000 signets partaient à l'archive sans que rien ne soit demandé. C'est exactement le scénario que le
        commentaire du plafond disait attraper. L'extension compte de la même façon, de
        son côté : des nœuds, pas des gestes.

        Ne compte que ce qui part VRAIMENT à l'archive, c'est-à-dire l'actif : un
        sous-arbre déjà archivé ne disparaît de nulle part, et c'est aussi ce que le
        navigateur voit, donc les deux comptes concordent.

        Un identifiant illisible pèse 1 : le plafond ne doit rien dire de ce qui existe
        chez les autres, et une passe de 51 identifiants inconnus reste une passe folle.
        """
        try:
            record = self._parse_node_id(node_id)
        except (UserError, ValidationError):
            return 1
        if record._name != self._name:
            return 1
        folders = self.search([("id", "child_of", record.id)])
        marks = self.env["bf.bookmark"].search_count([("folder_id", "in", folders.ids)])
        # Le nœud visé compte pour lui-même, même déjà archivé (rejeu d'un `delete`).
        return max(1, len(folders) + marks)

    @api.model
    def _refuse_under_archived(self, record):
        """Rien ne s'écrit sous un parent archivé, et rien n'y vit d'actif.

        🔴 `extension_tree` ne rend que l'actif : un `create` sous un dossier archivé
        réussissait, rendait son identifiant au client, et plus rien ne montrait le
        nœud — ni le navigateur, ni la page Signets, ni « Supprimés depuis le
        navigateur ». Un identifiant rendu au client doit
        désigner un nœud que le prochain `extension_tree` rendra.
        """
        folder = record if record._name == self._name else record.folder_id
        if record._name != self._name and not record.active:
            raise UserError(_("This node is archived: restore it first."))
        hidden = folder.with_context(active_test=False).search_count([
            ("id", "parent_of", folder.id), ("active", "=", False)])
        if hidden:
            raise UserError(_(
                "\"%s\" is archived: restore it before writing into it.",
                folder.with_context(active_test=False).complete_name))

    def _archive_subtree(self):
        """Archive ce qui vit encore sous ces dossiers : sous-dossiers ET signets.

        🔴 Le bouton Archiver ordinaire (vue liste, fiche, `toggle_active`) n'écrivait
        que sur la ligne visée : archiver un dossier laissait ses signets ACTIFS
        sous un parent archivé. `extension_tree` ne les rend pas, « Supprimés depuis le
        navigateur » ne les montre pas, et `_refuse_under_archived` refuse ensuite toute
        écriture dessus — un sous-arbre fantôme. Le modèle descend maintenant
        de lui-même.

        ⚠️ Sans `archived_from_browser` ni `archived_date` : ce n'est pas le navigateur
        qui archive, et « Restaurer » ne doit pas ressortir ce que la personne a rangé
        elle-même. `_archive_from_browser`, lui, marque l'ACTIF AVANT de passer par ici
        — le drapeau se pose donc une fois, et une seule.

        Le désarchivage ne fait pas le chemin inverse : restaurer un dossier ne
        ressuscite pas ce qui avait été archivé avant lui.
        """
        if not self:
            return
        # 🔴 Le sous-arbre se lit en `active_test=False`, et ce qui est ACTIF part. Un
        # sous-dossier déjà archivé par la personne peut porter un signet encore actif
        # (le fantôme) ; cherché parmi les actifs, il serait sauté.
        subtree = self.with_context(active_test=False).search(
            [("id", "child_of", self.ids)])
        marks = self.env["bf.bookmark"].with_context(active_test=False).search(
            [("folder_id", "in", subtree.ids), ("active", "=", True)])
        # Les signets d'abord : la ligne suivante repasse par `write`, donc par ici, et
        # un signet laissé actif sous un dossier qu'elle archive serait le défaut même.
        marks.write({"active": False})
        (subtree - self).filtered("active").write({"active": False})

    def _archive_from_browser(self):
        """Archive un dossier, toute sa descendance et leurs signets, en le marquant.

        🔴 La descendance se cherche en `active_test=False`. Un sous-dossier DÉJÀ
        archivé était exclu du balayage, et ses signets restaient ACTIFS sous un parent
        archivé : `extension_tree` ne les rendait pas, la liste « Supprimés depuis le
        navigateur » ne les montrait pas, et le serveur répondait succès. Seul l'ACTIF est marqué : un nœud que la personne avait archivé à la
        main de son côté ne devient pas une suppression du navigateur, et ne remonterait
        donc pas avec un « Restaurer ».
        """
        self.ensure_one()
        folders = self.with_context(active_test=False).search(
            [("id", "child_of", self.id)])
        mark = {"active": False, "archived_from_browser": True,
                "archived_date": fields.Datetime.now()}
        folders.bookmark_ids.filtered("active").write(mark)
        folders.filtered("active").write(mark)

    def action_restore_from_browser(self):
        """Restaure ce que le navigateur a supprimé : le dossier, ses ancêtres
        archivés (sinon il resterait invisible sous un parent archivé), et ce qui a
        été archivé avec lui."""
        restore = {"active": True, "archived_from_browser": False, "archived_date": False}
        Folder = self.with_context(active_test=False)
        for folder in Folder.browse(self.ids):
            ancestors = Folder.search([("id", "parent_of", folder.id), ("active", "=", False)])
            ancestors.write(restore)
            batch = Folder.search([("id", "child_of", folder.id), ("active", "=", False),
                                   ("archived_from_browser", "=", True)])
            batch.write(restore)
            self.env["bf.bookmark"].with_context(active_test=False).search([
                ("folder_id", "in", batch.ids), ("active", "=", False),
                ("archived_from_browser", "=", True)]).write(restore)
        return True

    @api.model
    def extension_apply(self, ops, confirmed=False):
        """Applique les changements faits dans le navigateur, un par un.

        Chaque opération a son point de reprise : une opération refusée (droit,
        adresse invalide, nœud disparu) n'emporte pas les autres. Le navigateur
        reçoit la liste des refus et resynchronise, ce qui remet en place ce qui
        n'est pas passé.

        `confirmed` lève le plafond de suppressions. 🔴 C'est un ARGUMENT de méthode,
        jamais une clé de contexte : le contexte d'un appel RPC est fourni par
        l'appelant, et c'est par là qu'un employé publiait dans la section Entreprise
        avant ce correctif. Argument ou contexte, le client reste celui qui l'envoie :
        le plafond attrape une passe folle, pas un client hostile. Ce qui protège
        vraiment, c'est que toute suppression ARCHIVE.
        """
        if not isinstance(ops, list):
            raise UserError(_("The operations must be a list."))
        if len(ops) > MAX_OPS:
            raise UserError(_(
                "Too many changes at once (%s at most). Synchronise more "
                "often.",
                MAX_OPS))
        if not confirmed:
            # 🔴 Des NŒUDS, pas des opérations : voir `_deleted_node_count`. Compté
            # avant d'appliquer quoi que ce soit, donc sur l'arbre d'avant la passe.
            deletes = sum(
                self._deleted_node_count(op.get("id"))
                for op in ops if isinstance(op, dict) and op.get("op") == "delete")
            if deletes > MAX_DELETES:
                raise UserError(_(
                    "%(count)s nodes to delete in a single pass, past the "
                    "ceiling of %(max)s. Confirm them in the extension.",
                    count=deletes, max=MAX_DELETES))
        created, errors = {}, []
        Bookmark = self.env["bf.bookmark"]
        for position, op in enumerate(ops):
            try:
                with self.env.cr.savepoint():
                    if not isinstance(op, dict):
                        raise UserError(_("Invalid operation."))
                    action = op.get("op")
                    if action == "create":
                        parent_ref = created.get(op.get("parent"), op.get("parent"))
                        # La racine perso ne porte que ses dossiers marqués.
                        parent = self._mirror_target(
                            self._parse_node_id(parent_ref, "folder"))
                        # Aucun nœud actif sous un parent archivé.
                        self._refuse_under_archived(parent)
                        title = (op.get("title") or "").strip() or _("Untitled")
                        if op.get("kind") == "folder":
                            record = self.create({"name": title, "parent_id": parent.id})
                            node_id = f"f{record.id}"
                        elif op.get("kind") == "bookmark":
                            record = Bookmark.create({
                                "name": title, "url": op.get("url"),
                                "folder_id": parent.id})
                            node_id = f"b{record.id}"
                        else:
                            raise UserError(_("Unknown node kind."))
                        self._place(record, parent, op.get("index"))
                        if op.get("tmp"):
                            created[op["tmp"]] = node_id
                    elif action == "update":
                        record = self._parse_node_id(created.get(op.get("id"), op.get("id")))
                        if record._name == self._name and record.browser_root:
                            # 🔴 Le déplacement d'un dossier marqué était bien refusé,
                            # le RENOMMAGE non : « PWNED », marque intacte.
                            # Une racine du navigateur ne se renomme ni ne
                            # se déplace, et l'extension n'envoie ni l'un ni l'autre :
                            # l'opération ne peut venir que d'un défaut.
                            raise UserError(_(
                                "A browser root is not renamed."))
                        self._refuse_under_archived(record)
                        vals = {}
                        if "title" in op:
                            vals["name"] = (op["title"] or "").strip() or _("Untitled")
                        if "url" in op and record._name == "bf.bookmark":
                            vals["url"] = op["url"]
                        if vals:
                            record.write(vals)
                    elif action == "move":
                        record = self._parse_node_id(created.get(op.get("id"), op.get("id")))
                        parent = self._mirror_target(self._parse_node_id(
                            created.get(op.get("parent"), op.get("parent")), "folder"))
                        # Ni vers un parent archivé, ni depuis l'archive.
                        self._refuse_under_archived(parent)
                        self._refuse_under_archived(record)
                        field = "parent_id" if record._name == self._name else "folder_id"
                        if record[field] != parent:
                            record.write({field: parent.id})
                        self._place(record, parent, op.get("index"))
                    elif action == "delete":
                        record = self._parse_node_id(created.get(op.get("id"), op.get("id")))
                        if record._name == self._name and not record.parent_id:
                            raise UserError(_("A section is not deleted "
                                              "from the browser."))
                        if record._name == self._name and record.browser_root:
                            # Une racine du navigateur ne se supprime pas dans le
                            # navigateur : l'opération ne peut venir que d'un défaut.
                            raise UserError(_(
                                "A browser root is not deleted."))
                        # Archivé, pas effacé : une passe fautive (conflit entre
                        # deux postes, défaut du moteur) se rattrape par « Archivés ».
                        record._archive_from_browser()
                    else:
                        raise UserError(_("Unknown operation."))
                    self.env.flush_all()
            except AccessError:
                # Le message d'Odoo nomme les fiches refusées : pas ici.
                errors.append({"index": position, "message": _("Refused: "
                                                               "not "
                                                               "enough "
                                                               "rights.")})
            except (UserError, ValidationError, ValueError) as error:
                errors.append({"index": position, "message": str(error)[:200]})
        return {"created": created, "errors": errors}
