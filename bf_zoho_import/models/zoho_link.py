# -*- coding: utf-8 -*-
from odoo import api, fields, models


class BfZohoLink(models.Model):
    """Correspondance d'un enregistrement Zoho vers son enregistrement Odoo.

    C'est la clé d'idempotence de toute passe : une seconde importation de la
    même sauvegarde met à jour au lieu de dupliquer, et on remonte toujours de
    la fiche Odoo à sa fiche d'origine. Une table unique plutôt qu'un champ par
    modèle : les notes, appels et courriels deviennent des `mail.message`, qui
    n'ont pas de champ où ranger une clé.
    """

    _name = "bf.zoho.link"
    _description = "Zoho record link"
    _order = "id desc"
    _rec_name = "zoho_id"

    app = fields.Selection([("crm", "Zoho CRM")], required=True, index=True)
    zoho_module = fields.Char(required=True, index=True)
    zoho_id = fields.Char(string="Zoho ID", required=True, index=True)
    res_model = fields.Char(string="Odoo model", required=True, index=True)
    res_id = fields.Many2oneReference(string="Odoo record", model_field="res_model",
                                      required=True, index=True)
    company_id = fields.Many2one("res.company", required=True, index=True,
                                 default=lambda self: self.env.company)
    run_id = fields.Many2one("bf.zoho.import", string="Created by import",
                             ondelete="set null", index=True)
    fingerprint = fields.Char(readonly=True, help="Fingerprint of the Zoho values last written: "
                              "a later pass rewrites the record only when they change.")

    _sql_constraints = [
        ("zoho_unique", "unique(app, zoho_module, zoho_id, company_id)",
         "A Zoho record can only be linked once per company."),
    ]

    @api.model
    def _lookup(self, app, module, zoho_id, company):
        """Rend l'enregistrement Odoo lié, ou None si le lien manque ou si la
        fiche Odoo a été supprimée depuis (le lien mort est alors retiré)."""
        lien = self.search([("app", "=", app), ("zoho_module", "=", module),
                            ("zoho_id", "=", zoho_id), ("company_id", "=", company.id)],
                           limit=1)
        if not lien:
            return None
        rec = self.env[lien.res_model].with_context(active_test=False).browse(lien.res_id).exists()
        if not rec:
            lien.unlink()
            return None
        return rec

    @api.model
    def _store(self, app, module, zoho_id, record, company, run=None, fingerprint=None):
        lien = self.search([("app", "=", app), ("zoho_module", "=", module),
                            ("zoho_id", "=", zoho_id), ("company_id", "=", company.id)],
                           limit=1)
        vals = {"res_model": record._name, "res_id": record.id}
        if fingerprint:
            vals["fingerprint"] = fingerprint
        if lien:
            if (lien.res_model, lien.res_id) != (record._name, record.id):
                # Autre fiche : l'empreinte de l'ancienne ne vaut plus.
                lien.write(dict(vals, fingerprint=fingerprint or False))
            elif fingerprint and lien.fingerprint != fingerprint:
                lien.write({"fingerprint": fingerprint})
            return lien
        vals.update(app=app, zoho_module=module, zoho_id=zoho_id,
                    company_id=company.id, run_id=run.id if run else False)
        return self.create(vals)
