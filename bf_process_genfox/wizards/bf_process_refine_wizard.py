# -*- coding: utf-8 -*-
"""Les consignes libres, recueillies avant de lancer la passe.

Reprise de `meeting.refine.wizard`, et pour la même raison : un dialogue
oui/non ne laisse pas dire ce que la passe automatique a raté. Ici, ce qui
se dit typiquement est ce que le verbatim ne pouvait pas donner — un chiffre
confirmé depuis, une décision prise après la séance, une hypothèse qu'on
sait maintenant fausse.
"""
from odoo import _, api, fields, models

MAX_INSTRUCTIONS = 4000


class BfProcessRefineWizard(models.TransientModel):
    _name = "bf.process.refine.wizard"
    _description = "Raffiner la prose d'une cartographie avec Gen"

    process_id = fields.Many2one(
        "bf.process", string="Cartographie", required=True,
        ondelete="cascade", readonly=True)
    instructions = fields.Text(
        string="Points à regarder",
        help="Facultatif. Une passe complète est faite de toute façon : ce"
             " texte s'y ajoute, il ne la remplace pas.")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if "process_id" in fields_list and not res.get("process_id"):
            if self.env.context.get("active_model") == "bf.process":
                res["process_id"] = self.env.context.get("active_id")
        return res

    def action_launch(self):
        self.ensure_one()
        consignes = (self.instructions or "").strip()[:MAX_INSTRUCTIONS]
        action = self.process_id.action_raffiner_genfox(instructions=consignes)
        # ⚠️ `display_notification` ne referme PAS le dialogue : le client
        # action ne rend que `params.next`. Sans ce chaînage, la passe part
        # mais la fenêtre reste ouverte, ce qui se lit comme un échec.
        if isinstance(action, dict) and action.get("tag") == "display_notification":
            action.setdefault("params", {})["next"] = {
                "type": "ir.actions.act_window_close",
            }
        return action
