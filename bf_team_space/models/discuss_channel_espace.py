"""L'écran d'équipe : l'en-tête du canal d'équipe dans Discuss.

Le canal dit ce qu'il offre (`bf_espace`, poussé par `_to_store`) ; chaque bouton
demande ensuite au serveur, au nom de la personne qui clique, ce qu'elle a le droit
de voir. 🔴 `_to_store` n'est PAS calculé pour qui le reçoit : Odoo le diffuse aussi
à tous les membres tel que calculé pour la personne qui a déclenché l'envoi (une
invitation d'appel, `discuss_channel_member.py`). Rien de propre à une personne
(nombre de tâches, droits) n'y entre donc ; ce qui y entre est pareil pour tous.
"""

from odoo import _, models
from odoo.exceptions import UserError


class DiscussChannel(models.Model):
    _inherit = "discuss.channel"

    def _bf_espace_infos(self):
        """Ce que l'en-tête offre, PAREIL pour tous les membres (voir plus haut).
        Les ponts (dossier Nextcloud, appel Talk) ajoutent leurs clés."""
        self.ensure_one()
        canal = self.sudo()
        return {
            "source": canal.bf_equipe_source,
            "taches": True,
            "babillard": canal.bf_equipe_source == "department"
                         and "bf.babillard.post" in self.env,
        }

    def _to_store(self, store):
        super()._to_store(store)
        for canal in self:
            if canal.sudo().bf_equipe_source and not canal.sudo().parent_channel_id:
                store.add(canal, {"bf_espace": canal._bf_espace_infos()})

    def _bf_espace_canal(self):
        """Le canal d'équipe lu par la personne qui clique, ou un refus. Lire le canal
        suffit : un canal réservé ne se lit que par ses membres (règles du module)."""
        self.ensure_one()
        self.check_access("read")
        canal = self.sudo()
        if not canal.bf_equipe_source or canal.parent_channel_id:
            raise UserError(_("This is not a team channel."))
        if not canal.active:
            raise UserError(_("This team channel is archived."))
        return canal

    def _bf_espace_domaine_taches(self, canal):
        """Les tâches ouvertes de l'équipe : celles du projet, ou celles des personnes
        du département (sous-départements compris, comme le canal). Les tâches
        personnelles, sans projet, n'en sont pas."""
        ouvertes = [("is_closed", "=", False), ("project_id", "!=", False)]
        if canal.bf_equipe_source == "project":
            return [("project_id", "=", canal.bf_project_id.id), *ouvertes]
        # Les mêmes gens que le canal : employés du département et de ses
        # sous-départements, et leurs gestionnaires.
        # ⚠️ `_bf_equipe_membres_departement` rend des PARTENAIRES (les membres du canal).
        partenaires = canal._bf_equipe_membres_departement(canal.bf_department_id)
        return [("user_ids.partner_id", "in", partenaires.ids), *ouvertes]

    def bf_espace_nombre_taches(self):
        """Le nombre de tâches ouvertes de l'équipe que la PERSONNE voit."""
        canal = self._bf_espace_canal()
        if canal.bf_equipe_source == "department" and not canal.bf_department_id:
            return 0
        if canal.bf_equipe_source == "project" and not canal.bf_project_id:
            return 0
        return self.env["project.task"].search_count(self._bf_espace_domaine_taches(canal))

    def bf_espace_action_taches(self):
        canal = self._bf_espace_canal()
        source = canal.bf_project_id if canal.bf_equipe_source == "project" else canal.bf_department_id
        if not source:
            raise UserError(_("The team of this channel no longer exists."))
        contexte = {}
        if canal.bf_equipe_source == "project":
            contexte["default_project_id"] = canal.bf_project_id.id
        # Une action NEUVE, pas `project.action_view_all_task` : les favoris par
        # défaut suivent l'identifiant de l'action (« Toutes les tâches par jour »).
        # 🔴 Le client web titre par `display_name`, pas par `name`.
        titre = _("Open tasks · %s", source.display_name)
        liste = self.env.ref("bf_team_space.view_task_list_equipe").id
        if canal.bf_equipe_source == "project" and canal.bf_project_id.type_ids:
            # Un projet à étapes : son tableau, colonne par étape.
            ordre = [(False, "kanban"), (liste, "list"), (False, "form")]
        else:
            # Plusieurs projets, ou un projet sans étapes (son tableau n'aurait
            # qu'une colonne « Aucun », repliée) : la liste groupée par projet,
            # groupes ouverts.
            ordre = [(liste, "list"), (False, "kanban"), (False, "form")]
        vues = ",".join(vue for _vue_id, vue in ordre)
        action = {
            "type": "ir.actions.act_window",
            "res_model": "project.task",
            "name": titre,
            "display_name": titre,
            "domain": self._bf_espace_domaine_taches(canal),
            "context": contexte,
            "view_mode": vues,
            "views": [(vue_id, vue) for vue_id, vue in ordre],
            "target": "current",
        }
        return action

    def bf_espace_action_babillard(self):
        """Le babillard de l'équipe : les annonces publiées adressées au département
        ou à un département au-dessus de lui (l'audience descend aux
        sous-départements). Les règles du babillard gardent la lecture."""
        canal = self._bf_espace_canal()
        if canal.bf_equipe_source != "department" or "bf.babillard.post" not in self.env:
            raise UserError(_("Only a department channel has a noticeboard."))
        dep = canal.bf_department_id
        if not dep:
            raise UserError(_("The team of this channel no longer exists."))
        action = self.env["ir.actions.act_window"]._for_xml_id("bf_babillard.action_babillard_fil")
        titre = _("Noticeboard · %s", dep.display_name)
        # Sans l'identifiant du fil : un favori par défaut posé sur le fil
        # regrouperait ou filtrerait aussi le babillard de l'équipe.
        action.pop("id", None)
        action.update({
            "name": titre,
            "display_name": titre,
            "domain": [
                ("state", "=", "publie"),
                ("audience", "=", "departements"),
                ("department_ids", "parent_of", dep.id),
            ],
        })
        return action
