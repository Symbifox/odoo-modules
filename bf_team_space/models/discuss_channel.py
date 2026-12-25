"""Canaux d'équipe tenus à jour.

Un canal par département et un canal par projet, réservés à leurs membres. Les
membres posés par ce module portent `bf_equipe_geree` : un membre ajouté à la main
n'est jamais retiré par la synchronisation, et qui quitte un canal d'équipe (ou en
est retiré par quelqu'un) n'y est pas réinscrit tant qu'il fait partie de l'équipe.

La synchronisation est regroupée en fin de transaction (pré-commit) : cent tâches
réassignées d'un coup ne font qu'un passage par projet. Elle tourne dans un point de
sauvegarde : une erreur de synchronisation ne fait jamais échouer le geste de
l'usager ; la passe de nuit rattrape.
"""
import logging
from contextlib import contextmanager

from odoo import Command, _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY
from odoo.tools import str2bool

from odoo.addons.mail.tools.discuss import Store

_logger = logging.getLogger(__name__)

PARAM_DEPARTEMENT = "bf_team_space.canaux_departement"
PARAM_PROJET = "bf_team_space.canaux_projet"
PARAM_SEUIL = "bf_team_space.seuil"
SEUIL_DEFAUT = 2
CLE_FILE = "bf_team_space.file"
# project.task : CLOSED_STATES du module project (18.0)
ETATS_FERMES = ("1_done", "1_canceled")
# Ce qui fait d'un canal un canal d'équipe : seul Symbifox (ou un administrateur) le
# pose. Sinon un usager pourrait créer un canal « du département X », prendre la place
# unique du vrai et y rester membre non géré, donc lire l'équipe.
CHAMPS_PROTEGES = frozenset({
    "bf_equipe_source", "bf_department_id", "bf_project_id",
    "bf_equipe_privee", "bf_equipe_retrait_partner_ids",
})


def _seuil(valeur):
    try:
        return max(1, int(valeur))
    except (TypeError, ValueError):
        return SEUIL_DEFAUT



@contextmanager
def point_isole(env, quoi):
    """Un essai qui peut échouer sans emporter le geste de l'usager.

    - vide l'ORM d'abord, puis un point de sauvegarde qui ne vide PAS : un point « qui
      vide » lancerait `cr.flush()`, donc les pré-commits de tous les modules ;
    - une collision avec une requête voisine REMONTE : Odoo rejoue toute la requête ;
    - toute autre panne est consignée ; le cache est effacé (`clear()`, pas
      `invalidate_all()`, qui écrirait d'abord en base ce que l'annulation a défait) ;
    - les notifications du bus posées pendant l'essai annulé sont retirées :
      `ROLLBACK TO SAVEPOINT` ne touche pas `cr.precommit.data`.
    """
    env.flush_all()
    data = env.cr.precommit.data
    bus_avant = data.get("bus.bus.values")
    n_avant = len(bus_avant) if bus_avant is not None else 0
    try:
        with env.cr.savepoint(flush=False):
            yield
            env.flush_all()
    except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
        raise
    except Exception:
        env.clear()
        bus_apres = data.get("bus.bus.values")
        if bus_apres is not None:
            del bus_apres[n_avant if bus_apres is bus_avant else 0:]
        _logger.exception("%s : en échec, rien n'en reste", quoi)


class DiscussChannel(models.Model):
    _inherit = "discuss.channel"

    bf_equipe_source = fields.Selection(
        [("department", "Department"), ("project", "Project")],
        string="Team channel of", readonly=True, index=True, copy=False,
    )
    bf_department_id = fields.Many2one(
        "hr.department", string="Team department", readonly=True,
        index="btree_not_null", ondelete="set null", copy=False,
    )
    bf_project_id = fields.Many2one(
        "project.project", string="Team project", readonly=True,
        index="btree_not_null", ondelete="set null", copy=False,
    )
    bf_equipe_privee = fields.Boolean(
        "Members only", readonly=True, copy=False,
        help="Only the members of this channel see it, its messages and its members.",
    )
    bf_equipe_retrait_partner_ids = fields.Many2many(
        "res.partner", "bf_team_space_retrait_rel", "channel_id", "partner_id",
        string="Left the team channel", readonly=True, copy=False,
        groups="base.group_system",
        help="People of the team who left this channel or were removed from it: "
             "the synchronisation does not add them back while they stay in the team.",
    )

    _sql_constraints = [  # noqa: RUF012 — forme attendue par l'ORM
        ("bf_department_unique", "unique(bf_department_id)",
         "A department has only one team channel."),
        ("bf_project_unique", "unique(bf_project_id)",
         "A project has only one team channel."),
    ]

    # ------------------------------------------------------------------
    # Garde : la source et la confidentialité ne se posent pas à la main
    # ------------------------------------------------------------------

    def _bf_equipe_garder(self, champs):
        if self.env.su or self.env.user.has_group("base.group_system"):
            return
        champs = set(champs)
        # Archiver un canal d'équipe le retire à toute l'équipe, et la nuit ne le rallume
        # pas : ce geste revient à un administrateur.
        # `group_ids` inscrirait tout un groupe (en sudo, et à chaque nouvel usager),
        # `group_public_id` changerait qui lit : réservés à un administrateur sur un
        # canal d'équipe, comme l'archivage.
        if CHAMPS_PROTEGES & champs or (
                champs & {"active", "group_ids", "group_public_id"} and self.filtered("bf_equipe_source")):
            raise AccessError(_("Only Symbifox keeps the source and the privacy of a team channel."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._bf_equipe_garder(vals)
        return super().create(vals_list)

    def write(self, vals):
        self._bf_equipe_garder(vals)
        return super().write(vals)

    def _bf_equipe_est_privee(self):
        self.ensure_one()
        canal = self.sudo()
        return bool(canal.bf_equipe_privee or canal.parent_channel_id.bf_equipe_privee)

    def _find_or_create_persona_for_channel(self, guest_name, timezone, country_code,
                                            post_joined_message=True):
        """🔴 Le lien d'invitation `/chat/<id>/<uuid>` inscrit en sudo, par-dessus les
        règles : une personne retirée par la synchronisation (elle a gardé le lien) y
        revenait, non gérée, donc pour toujours. Un canal d'équipe ne s'ouvre pas par
        lien : qui n'en est pas membre reçoit « introuvable »."""
        self.ensure_one()
        if self._bf_equipe_est_privee():
            # Un fil : être membre du canal d'équipe suffit (il lit déjà le fil).
            cible = self.sudo().parent_channel_id or self
            deja = self.env["discuss.channel.member"].sudo().search_count([
                ("channel_id", "=", cible.id), ("is_self", "=", True)])
            if not deja:
                raise UserError(_("This team channel is open to its members only."))
        return super()._find_or_create_persona_for_channel(
            guest_name, timezone, country_code, post_joined_message=post_joined_message)

    # ------------------------------------------------------------------
    # File de fin de transaction
    # ------------------------------------------------------------------

    @api.model
    def _bf_equipe_planifier(self, departements=None, projets=None, reactiver=False):
        """Inscrit des départements ou des projets à resynchroniser au pré-commit.

        `reactiver` : la source vient d'être rallumée (désarchivée, réglage remis) ;
        son canal archivé, s'il en a un, revient. Sans lui, un canal archivé reste
        archivé (la passe de nuit ne rallume rien).
        """
        if self.env.context.get("bf_equipe_sync"):
            return
        departements = departements or self.env["hr.department"]
        projets = projets or self.env["project.project"]
        if not departements and not projets:
            return
        precommit = self.env.cr.precommit
        file = precommit.data.get(CLE_FILE)
        if file is None:
            file = precommit.data[CLE_FILE] = {
                "department": set(), "project": set(),
                "reactiver_department": set(), "reactiver_project": set(),
            }
            # Un environnement NEUTRE : celui de l'appelant pouvait porter
            # `active_test=False` (res.users) et faire compter des employés et des tâches
            # archivés.
            env = self.env(context={}, su=True)
            precommit.add(lambda: env["discuss.channel"]._bf_equipe_vider_file())
        file["department"].update(departements.ids)
        file["project"].update(projets.ids)
        if reactiver:
            file["reactiver_department"].update(departements.ids)
            file["reactiver_project"].update(projets.ids)

    @api.model
    def _bf_equipe_vider_file(self):
        file = self.env.cr.precommit.data.pop(CLE_FILE, None)
        if not file:
            return
        # On tourne DANS le pré-commit : un point de sauvegarde « qui vide » relancerait
        # cr.flush(), donc les pré-commits des autres modules, en cascade. On vide l'ORM
        # d'abord (les écritures de l'usager restent hors du point de sauvegarde), puis
        # un point de sauvegarde simple.
        # 🔴 Une collision REMONTE : le pré-commit tourne dans le `cr.flush()` que
        # `retrying()` d'Odoo surveille, qui rejoue alors toute la requête. Chaque source
        # a aussi son propre point (`_bf_equipe_synchroniser`) : celui-ci rattrape le reste.
        with point_isole(self.env, "bf_team_space : synchronisation des canaux d'équipe "
                                   "(la passe de nuit reprendra)"):
            self._bf_equipe_synchroniser(
                departements=self.env["hr.department"].browse(sorted(file["department"])),
                projets=self.env["project.project"].browse(sorted(file["project"])),
                reactiver_departements=file["reactiver_department"],
                reactiver_projets=file["reactiver_project"],
            )

    # ------------------------------------------------------------------
    # Synchronisation
    # ------------------------------------------------------------------

    @api.model
    def _bf_equipe_groupe_projet(self, actif):
        """Accorde aux internes (ou leur retire) le groupe qui montre la case « Canal
        d'équipe » du formulaire de projet : la case ne paraît que réglage allumé."""
        groupe = self.env.ref("bf_team_space.group_canal_projet", raise_if_not_found=False)
        if not groupe:
            return
        internes = self.env.ref("base.group_user").sudo()
        if actif:
            internes._apply_group(groupe.sudo())
        else:
            internes._remove_group(groupe.sudo())

    @api.model
    def _bf_equipe_reglages(self):
        icp = self.env["ir.config_parameter"].sudo()
        return {
            "department": str2bool(icp.get_param(PARAM_DEPARTEMENT, "False"), False),
            "project": str2bool(icp.get_param(PARAM_PROJET, "False"), False),
            "seuil": _seuil(icp.get_param(PARAM_SEUIL, SEUIL_DEFAUT)),
        }

    @api.model
    def _bf_equipe_synchroniser(self, departements=None, projets=None,
                                reactiver_departements=(), reactiver_projets=()):
        # Contexte neutre, quel que soit l'appelant : `active_test` doit valoir vrai.
        moi = self.with_env(self.env(context={"bf_equipe_sync": True}, su=True))
        departements = moi.env["hr.department"].browse(departements.ids if departements else [])
        projets = moi.env["project.project"].browse(projets.ids if projets else [])
        reglages = moi._bf_equipe_reglages()
        # Un point par source : un projet en échec n'empêche ni les autres, ni
        # l'enregistrement des réglages, ni la passe de nuit.
        for dep in departements.exists():
            with point_isole(moi.env, f"bf_team_space : canal du département {dep.id}"):
                eligible = reglages["department"] and dep.active
                moi._bf_equipe_tenir(
                    "department", dep, eligible,
                    moi._bf_equipe_membres_departement(dep) if eligible else None,
                    reglages["seuil"], dep.id in reactiver_departements,
                )
        for prj in projets.exists():
            with point_isole(moi.env, f"bf_team_space : canal du projet {prj.id}"):
                eligible = reglages["project"] and prj.active and prj.bf_canal_equipe
                moi._bf_equipe_tenir(
                    "project", prj, eligible,
                    moi._bf_equipe_membres_projet(prj) if eligible else None,
                    reglages["seuil"], prj.id in reactiver_projets,
                )

    @api.model
    def _bf_equipe_tout_synchroniser(self, reactiver_departements=False, reactiver_projets=False):
        """Toutes les sources, et l'archivage des canaux dont la source a disparu."""
        moi = self.with_env(self.env(context={"bf_equipe_sync": True}, su=True))
        # Chercher les archivées aussi, puis relire sans `active_test=False` : ce
        # contexte suivrait les enregistrements et ferait compter des employés et des
        # tâches archivés dans les équipes.
        dep_ids = moi.env["hr.department"].with_context(active_test=False).search([]).ids
        prj_ids = moi.env["project.project"].with_context(active_test=False).search([]).ids
        moi._bf_equipe_synchroniser(
            departements=moi.env["hr.department"].browse(dep_ids),
            projets=moi.env["project.project"].browse(prj_ids),
            reactiver_departements=set(dep_ids) if reactiver_departements else (),
            reactiver_projets=set(prj_ids) if reactiver_projets else (),
        )
        orphelins = moi.search([
            ("bf_equipe_source", "!=", False),
            ("bf_department_id", "=", False),
            ("bf_project_id", "=", False),
        ])
        if orphelins:
            orphelins.active = False

    @api.model
    def _cron_bf_equipe_synchroniser(self):
        self._bf_equipe_tout_synchroniser()

    @api.model
    def _bf_equipe_filtrer(self, users, company):
        """Internes actifs seulement, et de la société de la source quand elle en a une."""
        users = users.filtered(lambda u: u.active and not u.share)
        if company:
            users = users.filtered(lambda u: company in u.company_ids)
        return users.partner_id

    @api.model
    def _bf_equipe_membres_departement(self, dep):
        """Le département et ses sous-départements (comme bf_flux) : leurs employés
        actifs qui ont un compte, et leurs gestionnaires."""
        arbre = self.env["hr.department"].sudo().search([("id", "child_of", dep.id)])
        employes = self.env["hr.employee"].sudo().search([("department_id", "in", arbre.ids)])
        users = employes.user_id | arbre.manager_id.user_id
        return self._bf_equipe_filtrer(users, dep.company_id)

    @api.model
    def _bf_equipe_membres_projet(self, prj):
        taches = self.env["project.task"].sudo().search([
            ("project_id", "=", prj.id), ("state", "not in", ETATS_FERMES),
        ])
        users = prj.user_id | taches.user_ids | prj.message_partner_ids.user_ids
        return self._bf_equipe_filtrer(users, prj.company_id)

    @api.model
    def _bf_equipe_canal_de(self, source, record):
        champ = "bf_department_id" if source == "department" else "bf_project_id"
        return self.with_context(active_test=False).search([(champ, "=", record.id)], limit=1)

    @api.model
    def _bf_equipe_tenir(self, source, record, eligible, partenaires, seuil, reactiver):
        canal = self._bf_equipe_canal_de(source, record)
        if not eligible:
            if canal.active:
                canal.active = False
            return
        if not canal:
            if len(partenaires) < seuil:
                return
            canal = self._bf_equipe_creer(source, record)
        elif not canal.active:
            if not reactiver:
                return
            canal.active = True
        canal._bf_equipe_tenir_membres(partenaires)

    @api.model
    def _bf_equipe_langue(self, company):
        return (company or self.env.company).partner_id.lang or self.env.lang or "en_US"

    @api.model
    def _bf_equipe_nom(self, source, record):
        """Le nom s'écrit dans la langue de la maison, pas dans celle de qui déclenche
        (un appel sans langue au contexte retombe sur l'anglais)."""
        env = self.with_context(lang=self._bf_equipe_langue(record.company_id)).env
        nom = record.with_env(env).name
        if source == "department":
            return env._("Team · %(name)s", name=nom)
        return env._("Project · %(name)s", name=nom)

    @api.model
    def _bf_equipe_description(self, source, record):
        env = self.with_context(lang=self._bf_equipe_langue(record.company_id)).env
        if source == "department":
            return env._("Kept up to date by Symbifox: the people of this department and of its sub-departments, and their managers.")
        return env._("Kept up to date by Symbifox: the project manager, the people assigned "
                     "to its open tasks and its internal followers.")

    @api.model
    def _bf_equipe_creer(self, source, record):
        vals = {
            "name": self._bf_equipe_nom(source, record),
            "description": self._bf_equipe_description(source, record),
            "channel_type": "channel",
            "bf_equipe_source": source,
            "bf_equipe_privee": True,
        }
        vals["bf_department_id" if source == "department" else "bf_project_id"] = record.id
        canal = self.create(vals)
        # `create()` inscrit toujours l'usager courant (celui qui a déclenché la
        # synchronisation, ou OdooBot la nuit) : le canal appartient à l'équipe seule.
        canal.channel_member_ids.with_context(bf_equipe_sync=True).unlink()
        return canal

    def _bf_equipe_renommer(self):
        for canal in self.sudo():
            source = canal.bf_department_id if canal.bf_equipe_source == "department" else canal.bf_project_id
            if source:
                canal.name = canal._bf_equipe_nom(canal.bf_equipe_source, source)

    def _bf_equipe_tenir_membres(self, partenaires):
        self.ensure_one()
        membres = self.env["discuss.channel.member"].sudo().search([
            ("channel_id", "=", self.id), ("partner_id", "!=", False),
        ])
        presents = membres.partner_id
        geres = membres.filtered("bf_equipe_geree")
        retraits = self.bf_equipe_retrait_partner_ids
        # Qui n'est plus de l'équipe n'a plus de retrait à garder : s'il y revient,
        # il retrouve le canal.
        oublies = retraits - partenaires
        if oublies:
            self.bf_equipe_retrait_partner_ids = [Command.unlink(p.id) for p in oublies]
        a_ajouter = partenaires - presents - retraits
        a_retirer = geres.filtered(lambda m: m.partner_id not in partenaires)
        if a_ajouter:
            nouveaux = self._add_members(partners=a_ajouter, post_joined_message=False)
            nouveaux.bf_equipe_geree = True
        if a_retirer:
            for membre in a_retirer:
                membre._bus_send_store(
                    Store(self, {"is_pinned": False, "isLocallyPinned": False}),
                    notification_type="discuss.channel/leave",
                )
            a_retirer.with_context(bf_equipe_sync=True).unlink()
            self._bus_send_store(self, {
                "channelMembers": Store.many(a_retirer, "DELETE", only_id=True),
                "memberCount": self.member_count,
            })
