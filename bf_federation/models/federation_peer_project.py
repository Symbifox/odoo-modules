import logging

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from . import transport

_logger = logging.getLogger(__name__)

#: Le pair apprend sa liste de projets par les cartes qu'il nous envoie, à la naissance
#: d'un miroir comme sur une carte rafraîchie : rien ne borne le rythme, une seule tâche
#: suffirait à inventer un numéro par carte. Le plafond borne donc le total.
MAX_REMOTE_PROJECTS = 500


class FederationPeerProject(models.Model):
    """Un projet du pair, et le projet d'ici où naissent ses tâches.

    La table est au receveur, comme celle des personnes appariées : le pair dit de
    quel projet vient une tâche, il ne choisit jamais où elle atterrit. Une ligne
    sans projet d'ici laisse ses tâches dans le projet des tâches reçues, comme avant.
    """

    _name = "federation.peer.project"
    _description = "Project matched between two peers"
    _order = "peer_id, remote_name, id"

    peer_id = fields.Many2one("federation.peer", string="Peer", required=True, ondelete="cascade")
    remote_ref = fields.Char(
        string="Project number on the peer", required=True,
        help="The number of the project at the peer's, as its tasks carry "
             "it. The peer reads it in the address of the project: "
             "…/odoo/project/<number>.")
    remote_name = fields.Char(
        string="Project on the peer",
        help="As the peer names it, refreshed by each task it sends. A "
             "label only: the pairing follows the number.")
    local_project_id = fields.Many2one(
        "project.project", string="Project here", ondelete="set null",
        domain="['|', ('company_id', '=', False), ('company_id', '=', company_id)]",
        help="Where this project's next tasks are born here. Empty: in the "
             "project for received tasks. Tasks already received do not "
             "move. Pairing a project also lets its own tasks be "
             "federated back to this peer; unpairing it does not "
             "withdraw that: remove the peer from the project.")
    company_id = fields.Many2one(related="peer_id.company_id", string="Company")

    _sql_constraints = [("peer_ref_unique", "unique(peer_id, remote_ref)",
                         "This peer's project is already listed.")]

    @api.constrains("local_project_id", "peer_id")
    def _check_local_project_company(self):
        """La tâche reçue naît dans la société du pair : un projet d'une autre société
        la refuserait à la naissance, alors que le pair attend une réponse."""
        for row in self:
            projet = row.local_project_id
            if projet and projet.company_id and projet.company_id != row.peer_id.company_id:
                raise ValidationError(_("Project \"%(projet)s\" belongs to another "
                                        "company than peer %(pair)s.")
                                      % {"projet": projet.display_name, "pair": row.peer_id.name})

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if isinstance(vals.get("remote_ref"), str):
                vals["remote_ref"] = vals["remote_ref"].strip()
        rows = super().create(vals_list)
        rows._open_local_projects()
        return rows

    def write(self, vals):
        if isinstance(vals.get("remote_ref"), str):
            vals = dict(vals, remote_ref=vals["remote_ref"].strip())
        res = super().write(vals)
        if vals.get("local_project_id"):
            self._open_local_projects()
        return res

    def _open_local_projects(self):
        """Apparier, c'est bilatéral : le projet d'ici fédère aussi avec ce pair.

        Sans quoi la tâche reçue serait refusée par la contrainte de la tâche (son pair
        doit figurer au projet), et les tâches nées ici ne pourraient pas repartir.
        Le partage reste un geste par tâche, du gestionnaire de projet.
        """
        for row in self.filtered("local_project_id"):
            projet = row.local_project_id.sudo()
            if row.peer_id not in projet.federation_peer_ids:
                projet.write({"federation_peer_ids": [(4, row.peer_id.id)]})


class FederationPeer(models.Model):
    _inherit = "federation.peer"

    # La table est aux administrateurs, comme le modèle : sans `groups`, un gestionnaire
    # de projet qui ouvre la fiche du pair depuis une tâche tomberait sur un refus d'accès.
    project_ids = fields.One2many("federation.peer.project", "peer_id", string="Paired "
                                                                              "projects",
                                  groups="base.group_system")

    def _remote_project(self, card):
        """La ligne du projet que nomme la carte, apprise ou rafraîchie ; vide sinon.

        Seul le numéro apparie. Le nom n'est qu'une étiquette pour l'administrateur :
        un nom venu du réseau ne rattache jamais rien à une fiche d'ici.
        """
        self.ensure_one()
        Row = self.env["federation.peer.project"].sudo()
        projet = card.get("project") if isinstance(card, dict) else None
        if not isinstance(projet, dict):
            return Row
        ref = transport.clean_text(projet.get("ref"), 64)
        if not ref:
            return Row
        nom = transport.clean_text(projet.get("name"), 200)
        row = Row.search([("peer_id", "=", self.id), ("remote_ref", "=", ref)], limit=1)
        if row:
            if nom and row.remote_name != nom:
                row.remote_name = nom
            return row
        if Row.search_count([("peer_id", "=", self.id)]) >= MAX_REMOTE_PROJECTS:
            _logger.warning("federation: peer %s already has %s projects listed; "
                            "project %r not added", self.id, MAX_REMOTE_PROJECTS, ref)
            return Row
        return Row.create({"peer_id": self.id, "remote_ref": ref, "remote_name": nom or False})

    def _project_for(self, card):
        """Où naît la tâche que décrit la carte : le projet apparié, sinon le projet des
        tâches reçues.

        Le projet apparié ne vaut que s'il peut encore recevoir : actif, de la société
        du pair, et fédéré avec lui. Retirer le pair du projet, c'est refuser ses
        prochaines tâches ICI : elles retombent dans le projet des tâches reçues.
        """
        self.ensure_one()
        row = self._remote_project(card)
        projet = row.local_project_id.sudo() if row else self.env["project.project"]
        if (projet and projet.active and self in projet.federation_peer_ids
                and (not projet.company_id or projet.company_id == self.company_id)):
            return projet
        return self._ensure_mirror_project()
