"""Noms lisibles des segments de rencontres, et la source de chaque score."""

from odoo import api, fields, models

from .pulse_campaign import cle_serie, uid_de


class PulseScore(models.Model):
    _inherit = "bf.ex.pulse.score"

    # Stockée pour que l'écran « Mes avis » filtre sans traverser la campagne,
    # que l'organisateur n'a pas le droit de lire.
    bf_pulse_source = fields.Char(
        related="campaign_id.source_key", store=True, string="Source",
    )

    @api.model
    def _segment_labels(self, keys):
        labels = super()._segment_labels(keys)
        Users = self.env["res.users"].sudo()
        for key in set(keys):
            if not key or not key.startswith(("org-", "series-")):
                continue
            user = Users.browse(uid_de(key) or 0).exists()
            if not user:
                continue
            if key.startswith("org-"):
                labels[key] = user.name
                continue
            noms = self.env["meeting.record"].sudo().search([
                "|", ("organizer_id", "=", user.id),
                "&", ("organizer_id", "=", False), ("create_uid", "=", user.id),
                ("series_name", "!=", False),
            ]).mapped("series_name")
            for nom in set(noms):
                if nom.strip() and cle_serie(user, nom) == key:
                    labels[key] = nom
                    break
        return labels
