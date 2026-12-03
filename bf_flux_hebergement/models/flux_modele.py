# -*- coding: utf-8 -*-
"""Un modèle de liste dont les sources viennent de notre pile."""
import re

from odoo import _, fields, models
from odoo.exceptions import AccessError

from .flux_retenue import ETATS_EN_SERVICE, GROUPE

DEPOT = re.compile(r"^[\w.-]+/[\w.-]+$")


class FluxModele(models.Model):
    _inherit = "bf.flux.modele"

    generateur = fields.Selection(
        selection_add=[("pile_github", "Versions publiées des logiciels de notre pile (GitHub)")],
        ondelete={"pile_github": "set default"})

    def _flux_sources_calculees(self):
        sortie = super()._flux_sources_calculees()
        if self.generateur != "pile_github":
            return sortie
        # La liste des logiciels en service est une donnée de l'Hébergement.
        if not (self.env.su or self.env.user.has_group(GROUPE)):
            raise AccessError(_("Ce modèle lit la pile : il est réservé à la gestion de l'Hébergement."))
        services = self.env["hosting.service"].sudo().search([
            ("state", "in", ETATS_EN_SERVICE), ("software_id.github_repo", "!=", False),
            ("software_id.flux_ignorer", "=", False)])
        for logiciel in services.software_id.sorted("name"):
            depot = (logiciel.github_repo or "").strip().strip("/")
            depot = re.sub(r"^https?://github\.com/", "", depot)
            if DEPOT.match(depot):
                sortie.append({
                    "name": _("%s : versions publiées", logiciel.name),
                    "url": f"https://github.com/{depot}/releases.atom",
                    "entiere": True,
                })
        return sortie
