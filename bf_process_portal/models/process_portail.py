# -*- coding: utf-8 -*-
"""La cartographie devient un document de portail.

Deux ajouts, et pas un de plus :

* `portal.mixin` sur `bf.process`, qui apporte le jeton et l'adresse. C'est
  ce que `_document_check_access` exige, et c'est ce qui permet de coller un
  lien dans un courriel sans créer de compte ;
* `portail_publie`, une case à cocher. Sans elle, poser des routes suffirait
  à exposer au client **toute** carte qui porte son nom, y compris un
  brouillon de travail. Une carte ne part pas au portail parce qu'elle a un
  client : elle part parce qu'on l'a décidé.
"""
from odoo import _, api, fields, models


class BfProcessPortail(models.Model):
    _name = "bf.process"
    _inherit = ["bf.process", "portal.mixin"]

    portail_publie = fields.Boolean(
        string="Visible au portail", default=False, tracking=True,
        help="Rend la cartographie visible au client dans son portail, et"
             " active le lien à jeton. Une carte non publiée reste"
             " consultable par l'équipe, jamais par le client.")

    def _compute_access_url(self):
        super()._compute_access_url()
        for rec in self:
            rec.access_url = "/my/cartographies/%s" % rec.id

    def action_portail_lien(self):
        """L'adresse complète à coller dans un courriel, jeton compris."""
        self.ensure_one()
        self._portal_ensure_token()
        base = self.env["ir.config_parameter"].sudo().get_param("web.base.url")
        return "%s%s?access_token=%s" % (base.rstrip("/"), self.access_url,
                                         self.access_token)

    def action_ouvrir_portail(self):
        self.ensure_one()
        return {"type": "ir.actions.act_url", "url": self.action_portail_lien(),
                "target": "new"}

    # ------------------------------------------------------------------ vues
    def _portail_niveaux(self):
        """Les niveaux, pour la barre de navigation du portail."""
        self.ensure_one()
        # le titre seul : « Niveau 2 — Facturer un client et encaisser le
        # paiement » fait un bouton qu'on ne lit pas. Le niveau se voit à la
        # place du bouton dans la barre, et les titres sont uniques par
        # construction — c'est par le titre que l'enfant est raccordé.
        return [{"id": d.id, "titre": d.title or d.level or "",
                 "niveau": d.level or ""} for d in self.diagram_ids]


class BfProcessNodePortail(models.Model):
    _inherit = "bf.process.node"

    def _portail_pourquoi(self):
        """Le « pourquoi » d'une étape, en lecture blanche.

        Ce qui sort de la matrice de connaissances est choisi champ par
        champ. Les notes internes n'en font pas partie : une décision se
        présente au client, les brouillons qui l'ont précédée non.
        """
        self.ensure_one()
        sortie = []
        for item in self.knowledge_item_ids:
            sortie.append({
                "titre": item.name or "",
                "decision": item.decision_text or "",
                "rationnel": item.rationale or "",
                "alternatives": item.alternatives_considered or "",
                "consequences": item.consequences or "",
                "decideur": item.decision_maker_id.display_name or "",
                "date": item.decision_date or False,
            })
        return sortie
