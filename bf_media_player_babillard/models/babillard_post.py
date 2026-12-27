"""Une publication « Musique » : une piste, par sa référence (bf_media_player).

La publication ne porte que la RÉFÉRENCE de la piste, jamais son adresse. Chaque
personne qui lit la fait résoudre pour elle-même, sous ses droits : une
publication adressée à tous peut donc nommer une piste que certains ne peuvent
pas ouvrir, et la carte le leur dit.

On ne publie qu'une piste qu'on peut soi-même écouter : la référence est
résolue pour l'auteur à l'enregistrement, et réécrite dans sa forme propre.
"""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class BabillardPost(models.Model):
    _inherit = "bf.babillard.post"

    type_publication = fields.Selection(
        selection_add=[("musique", "Music")], ondelete={"musique": "set default"})
    piste_ref = fields.Json("Track", copy=False)
    piste_titre = fields.Char("Track title", copy=False)

    def _piste_verifiee(self, vals):
        """`vals` avec la piste résolue pour qui écrit, ou une ValidationError."""
        if not vals.get("piste_ref"):
            return vals
        reference = self.env["bf.media.player.reference"]
        piste = reference._resoudre([vals["piste_ref"]])[0]
        if not piste:
            raise ValidationError(_("You can only share a track you can play yourself."))
        titre = vals.get("piste_titre") if isinstance(vals.get("piste_titre"), str) else ""
        return dict(vals, piste_ref=piste["ref"], piste_titre=(titre.strip() or piste["titre"])[:200])

    @api.model_create_multi
    def create(self, vals_list):
        # Une piste donnée par le contexte (`default_piste_ref`) passe par la
        # même vérification : Odoo poserait la valeur par défaut APRÈS elle.
        defaut = self.env.context.get("default_piste_ref")
        if defaut:
            vals_list = [vals if "piste_ref" in vals else dict(vals, piste_ref=defaut)
                         for vals in vals_list]
        return super().create([self._piste_verifiee(vals) for vals in vals_list])

    def write(self, vals):
        if "piste_ref" in vals:
            vals = self._piste_verifiee(vals)
        return super().write(vals)
