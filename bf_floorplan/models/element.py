# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .genres import selection_elements, taille_element, libelles, ROTATIONS


class BfFloorplanElement(models.Model):
    """Ce qui est posé sur le plan : un poste, un appareil, une prise.

    Chaque élément est un enregistrement sur discussion : il porte ses
    photos, son fil et son historique. Les ponts y accrochent ce qu'ils
    savent d'autre (un appareil du parc, par exemple) par les trois
    crochets `_cible`, `_teinte` et `_infos`.
    """

    _name = "bf.floorplan.element"
    _description = "Item on a floor plan"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "plan_id, zone_id, genre, name, id"

    plan_id = fields.Many2one("bf.floorplan", string="Plan", required=True,
                              ondelete="cascade", index=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True)
    name = fields.Char(string="Label", tracking=True,
                       help="What gets written on the plan: \"P-12\", "
                            "\"HR printer\"…")
    genre = fields.Selection(selection_elements(), string="Type", required=True,
                             default="poste", tracking=True)
    x = fields.Float(string="X (cm)", default=0.0)
    y = fields.Float(string="Y (cm)", default=0.0)
    w = fields.Float(string="Width (cm)")
    h = fields.Float(string="Depth (cm)")
    rotation = fields.Selection(ROTATIONS, string="Rotation", default="0",
                                required=True)
    zone_id = fields.Many2one(
        "bf.floorplan.zone", string="Zone", compute="_compute_zone_id", store=True,
        help="Worked out from the position: the zone that contains the "
             "centre of the item, the smallest one if there are several.")
    employee_id = fields.Many2one("hr.employee", string="Occupant", tracking=True,
                                  help="Who works there.")
    active = fields.Boolean(default=True)
    notes = fields.Text(string="Notes")
    lien_count = fields.Integer(compute="_compute_lien_count", string="Links")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            genre = vals.get("genre") or "poste"
            w, h = taille_element(genre)
            vals.setdefault("w", w)
            vals.setdefault("h", h)
            if not vals.get("w"):
                vals["w"] = w
            if not vals.get("h"):
                vals["h"] = h
        return super().create(vals_list)

    @api.onchange("genre")
    def _onchange_genre(self):
        for el in self:
            if el.genre:
                el.w, el.h = taille_element(el.genre)

    # ⚠️ `depends_context=("lang",)` : sans lui, le cache d'un calculé NON stocké
    # ignore la langue, et la PREMIÈRE lecture gagne pour toutes les autres. Odoo
    # ne le pose pas sur le `display_name` automatique. Depuis que le libellé de
    # genre se lit par le catalogue, ça se voit : un rapport rendu dans
    # une autre langue que celle de la session recevait la valeur déjà calculée.
    display_name = fields.Char(
        compute="_compute_display_name", search="_search_display_name",
        depends_context=("lang",))

    @api.depends("name", "genre", "plan_id")
    def _compute_display_name(self):
        noms = libelles(self.env, self._name)
        for el in self:
            el.display_name = el.name or noms.get(el.genre, el.genre)

    @api.depends("x", "y", "w", "h", "plan_id",
                 "plan_id.zone_ids.x", "plan_id.zone_ids.y",
                 "plan_id.zone_ids.w", "plan_id.zone_ids.h")
    def _compute_zone_id(self):
        for el in self:
            cx, cy = el._centre()
            dedans = el.plan_id.zone_ids.filtered(lambda z: z._contient(cx, cy))
            el.zone_id = dedans.sorted(lambda z: z._aire())[:1] if dedans else False

    def _compute_lien_count(self):
        Lien = self.env["bf.floorplan.lien"]
        for el in self:
            el.lien_count = Lien.search_count(
                ["|", ("src_id", "=", el.id), ("dst_id", "=", el.id)])

    @api.constrains("x", "y", "w", "h", "plan_id")
    def _check_geometrie(self):
        for el in self:
            if el.w <= 0 or el.h <= 0:
                raise ValidationError(_("\"%s\" has a positive width and "
                                        "a positive depth.") % el.display_name)
            plan = el.plan_id
            if (el.x < 0 or el.y < 0 or el.x + el.w > plan.largeur + 1e-6
                    or el.y + el.h > plan.profondeur + 1e-6):
                raise ValidationError(_(
                    "\"%(el)s\" sticks out of the plan (%(l)s × %(p)s cm).")
                    % {"el": el.display_name, "l": int(plan.largeur),
                       "p": int(plan.profondeur)}
                    + el._pourquoi_cette_taille())

    def _pourquoi_cette_taille(self):
        """La phrase qui dit que la taille n'a pas été tapée, mais héritée.

        Trois natures de commerce sont plus grandes que les plans étroits
        (mur de rayonnage 300, chambre froide 240, comptoir 200) : sur un
        plan de 200 × 200, la fiche refusait « sort du plan » sans jamais
        dire que ce 300 venait du défaut de la nature. Vide dès que la
        taille a été changée à la main, ou que le défaut tient dans le plan :
        c'est alors la position qui fait sortir la forme, pas sa taille.
        """
        self.ensure_one()
        w, h = taille_element(self.genre)
        if abs(self.w - w) > 1e-6 or abs(self.h - h) > 1e-6:
            return ""
        if (w <= self.plan_id.largeur + 1e-6
                and h <= self.plan_id.profondeur + 1e-6):
            return ""
        return _(" This size is the default for a \"%(nature)s\" (%(w)s × "
                 "%(h)s cm), larger than the plan: reduce it, or make the "
                 "plan bigger.") % {
            "nature": libelles(self.env, self._name).get(self.genre, self.genre),
            "w": int(w), "h": int(h)}

    def _centre(self):
        self.ensure_one()
        return self.x + self.w / 2.0, self.y + self.h / 2.0

    # --- crochets pour les ponts --------------------------------------------

    def _cible(self):
        """L'enregistrement que la forme représente, s'il y en a un.

        `False`, ou `{"modele", "id", "nom"}`. Le module seul n'en connaît
        aucun ; un pont en pose. Le clic sur la forme ouvre la cible plutôt
        que l'élément, parce que c'est elle qu'on est venu chercher.
        """
        self.ensure_one()
        return False

    def _teinte(self):
        """Ce que le plan signale : '', 'alerte', 'attention' ou 'ok'."""
        self.ensure_one()
        return ""

    def _infos(self):
        """Les phrases de l'infobulle, dans l'ordre."""
        self.ensure_one()
        infos = [libelles(self.env, self._name).get(self.genre, self.genre)]
        if self.employee_id:
            infos.append(self.employee_id.name)
        if self.zone_id:
            infos.append(self.zone_id.name)
        return infos

    def action_tourner(self):
        for el in self:
            el.rotation = str((int(el.rotation) + 90) % 360)

    def action_ouvrir_plan(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.floorplan",
            "res_id": self.plan_id.id,
            "views": [[False, "form"]],
            "target": "current",
            "context": {"bf_floorplan_surligne": self.id},
        }
