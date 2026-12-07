# -*- coding: utf-8 -*-
from odoo import _, api, fields, models

from odoo.addons.bf_floorplan.models.genres import taille_element

# La nature de la forme, d'après le type de l'appareil.
GENRE_PAR_TYPE = {
    "workstation": "poste", "laptop": "poste", "server": "serveur",
    "vm": "serveur", "mobile": "autre", "other": "autre",
}

# Du plus doux au plus grave : `_teinte` garde le pire.
GRAVITE_TEINTE = {"": 0, "ok": 1, "attention": 2, "alerte": 3}


class BfFloorplanElement(models.Model):
    _inherit = "bf.floorplan.element"

    endpoint_id = fields.Many2one(
        "hosting.endpoint", string="Appareil du parc", ondelete="set null",
        tracking=True, index=True,
        help="L'appareil que cette forme représente. Cliquer la forme ouvre sa fiche.")
    server_id = fields.Many2one(
        "hosting.server", string="Serveur", ondelete="set null", tracking=True,
        index=True, help="Le serveur que cette forme représente.")

    _sql_constraints = [
        ("endpoint_unique", "unique(endpoint_id)",
         "Cet appareil est déjà posé sur un plan."),
        ("server_unique", "unique(server_id)",
         "Ce serveur est déjà posé sur un plan."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        # le nom se recopie seulement si on a le droit de lire la fiche :
        # sinon la création serait un moyen d'apprendre le nom d'un appareil
        # par son identifiant
        Endpoint = self.env["hosting.endpoint"]
        Server = self.env["hosting.server"]
        for vals in vals_list:
            if vals.get("endpoint_id") and not vals.get("name"):
                ep = Endpoint.browse(vals["endpoint_id"])
                if ep.has_access("read"):
                    vals["name"] = ep.name
            if vals.get("server_id") and not vals.get("name"):
                srv = Server.browse(vals["server_id"])
                if srv.has_access("read"):
                    vals["name"] = srv.name
        return super().create(vals_list)

    @api.onchange("endpoint_id")
    def _onchange_endpoint_id(self):
        for el in self:
            if not el.endpoint_id:
                continue
            el.name = el.name or el.endpoint_id.name
            genre = GENRE_PAR_TYPE.get(el.endpoint_id.endpoint_type, "autre")
            if el.genre != genre:
                el.genre = genre
                el.w, el.h = taille_element(genre)

    @api.onchange("server_id")
    def _onchange_server_id(self):
        for el in self:
            if not el.server_id:
                continue
            el.name = el.name or el.server_id.name
            if el.genre != "serveur":
                el.genre = "serveur"
                el.w, el.h = taille_element("serveur")

    # --- crochets -----------------------------------------------------------

    # Le plan se lit sans les droits de la gestion d'hébergement : ce qu'il
    # montre d'un appareil (nom, état, système) se lit donc en sudo, comme un
    # tableau d'affichage. La FICHE, elle, ne s'ouvre que si on y a accès :
    # sans accès, la forme n'annonce pas de cible et le clic ouvre l'élément.
    def _cible(self):
        self.ensure_one()
        if self.endpoint_id and self.endpoint_id.has_access("read"):
            return {"modele": "hosting.endpoint", "id": self.endpoint_id.id,
                    "nom": self.endpoint_id.display_name}
        if self.server_id and self.server_id.has_access("read"):
            return {"modele": "hosting.server", "id": self.server_id.id,
                    "nom": self.server_id.display_name}
        return super()._cible()

    def _teinte(self):
        # Le pire des deux : un autre module (le planogramme) peut colorer la
        # même forme, et un appareil en bon état ne doit pas éteindre son alerte.
        self.ensure_one()
        return max(self._teinte_hebergement(), super()._teinte(),
                   key=lambda t: GRAVITE_TEINTE.get(t, 0))

    def _teinte_hebergement(self):
        ep = self.endpoint_id.sudo()
        if ep:
            if ep.lifecycle_state in ("in_repair", "retired") or ep.os_eol_tag:
                return "alerte"
            if ep.warranty_end and ep.warranty_end < fields.Date.context_today(self):
                return "attention"
            return ""
        srv = self.server_id.sudo()
        if srv:
            if srv.state == "decommissioned":
                return "alerte"
            if srv.state == "maintenance":
                return "attention"
        return ""

    def _infos(self):
        infos = super()._infos()
        ep = self.endpoint_id.sudo()
        if ep:
            # la personne est une donnée nominative : seulement avec le droit
            # de lire l'appareil. L'état et le système, eux, s'affichent.
            if ep.assigned_display and self.endpoint_id.has_access("read"):
                infos.append(ep.assigned_display)
            if ep.os:
                infos.append(dict(ep._fields["os"]._description_selection(self.env)).get(ep.os, ep.os))
            if ep.os_eol_tag:
                infos.append(_("Système en fin de vie"))
            if ep.lifecycle_state != "deployed":
                infos.append(dict(ep._fields["lifecycle_state"]._description_selection(self.env))
                             .get(ep.lifecycle_state, ep.lifecycle_state))
            if ep.warranty_end and ep.warranty_end < fields.Date.context_today(self):
                infos.append(_("Garantie échue le %s") % ep.warranty_end.isoformat())
        srv = self.server_id.sudo()
        if srv:
            if srv.hostname:
                infos.append(srv.hostname)
            infos.append(_("%s service(s)") % srv.service_count)
            if srv.state != "active":
                infos.append(dict(srv._fields["state"]._description_selection(self.env)).get(srv.state, srv.state))
        return infos
