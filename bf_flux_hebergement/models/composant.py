# -*- coding: utf-8 -*-
"""Ce qu'un service embarque, version comprise : nginx et OpenSSL dans le
proxy, PostgreSQL sous un Odoo, PHP sous un Nextcloud.

Un avis qui nomme un composant (« nginx avant 1.27.4 ») ne se tranche pas sur
la version de l'hôte (Nginx Proxy Manager 2.17.1) : il lui faut celle du
composant. Odoo ne peut pas la lire, elle vit dans les conteneurs ; un relevé
fait sur l'hôte la pose ici (`_flux_poser_composants`, chaque jour par exemple).
"""
import re
from datetime import timedelta

from odoo import api, fields, models

from .exposition import plat

GROUPE = "hosting_management.group_hosting_manager"
ETATS_EN_SERVICE = ("active", "to_disconnect")
# Un relevé plus vieux ne tranche plus rien : « possible ».
FRAICHEUR = timedelta(days=3)
VERSION = re.compile(r"^\d+(?:\.\d+){0,3}[\w.+~-]*$")


class FluxComposant(models.Model):
    _name = "bf.flux.composant"
    _description = "Composant embarqué d'un service, pour la veille"
    _order = "service_id, nom"

    service_id = fields.Many2one(
        "hosting.service", string="Service", required=True, ondelete="cascade", index=True)
    nom = fields.Char("Composant", required=True, help="Le nom sous lequel la veille le cite (nginx, openssl).")
    version = fields.Char("Version", required=True)
    releve_le = fields.Datetime("Relevé le", readonly=True)

    _sql_constraints = [
        ("service_nom_unique", "unique(service_id, nom)", "Un composant par nom et par service."),
    ]


class HostingService(models.Model):
    _inherit = "hosting.service"

    flux_composant_ids = fields.One2many(
        "bf.flux.composant", "service_id", string="Composants (veille)", groups=GROUPE)

    @api.model
    def _flux_a_relever(self, hote=None):
        """[{"service", "conteneur", "noms"}] : les services en service dont le
        logiciel déclare des composants (ses noms dans la veille). `hote` : les
        seuls services de cet hôte Docker (le relevé lit les conteneurs locaux)."""
        sortie = []
        domaine = [
            ("state", "in", ETATS_EN_SERVICE), ("docker_container", "!=", False),
            ("software_id.flux_alias", "!=", False), ("software_id.flux_ignorer", "=", False)]
        if hote:
            # « srv1 » couvre « srv1.example.com », pas « srv10 ».
            hote = hote.replace("%", "").replace("_", "")
            domaine += ["|", ("docker_host", "=ilike", hote), ("docker_host", "=ilike", f"{hote}.%")]
        services = self.sudo().search(domaine)
        for srv in services:
            noms = sorted(srv.software_id._flux_noms(alias=True))
            if noms:
                sortie.append({"service": srv.id, "conteneur": srv.docker_container.strip(), "noms": noms})
        return sortie

    @api.model
    def _flux_poser_composants(self, releves):
        """Pose les versions relevées : {id de service: {nom: version}}. Un
        composant absent du relevé reste tel quel (une sonde ratée n'efface
        rien). Rend le nombre de versions neuves ou changées."""
        Composant = self.env["bf.flux.composant"].sudo()
        maintenant = fields.Datetime.now()
        changes = 0
        for sid, composants in (releves or {}).items():
            srv = self.sudo().browse(int(sid)).exists()
            if not srv:
                continue
            existants = {c.nom: c for c in srv.flux_composant_ids}
            for nom, version in (composants or {}).items():
                nom, version = plat(nom).strip(), (version or "").strip()
                if not nom or not VERSION.match(version):
                    continue
                comp = existants.get(nom)
                if comp and comp.version == version:
                    comp.releve_le = maintenant
                elif comp:
                    comp.write({"version": version, "releve_le": maintenant})
                    changes += 1
                else:
                    Composant.create({"service_id": srv.id, "nom": nom, "version": version,
                                      "releve_le": maintenant})
                    changes += 1
        return changes

    def _flux_composant(self, noms):
        """Le premier composant de ce service qui porte l'un de ces noms, s'il a
        été relevé récemment : une sonde qui ne répond plus (image changée,
        conteneur renommé) ne laisse pas une vieille version trancher."""
        self.ensure_one()
        frais = fields.Datetime.now() - FRAICHEUR
        return self.sudo().flux_composant_ids.filtered(
            lambda c: c.nom in noms and c.releve_le and c.releve_le >= frais)[:1]
