# -*- coding: utf-8 -*-
"""L'édition depuis le tracé : chaque geste est une écriture ORM, et le
serveur renvoie le plan entier ensuite. Le composant ne rejoue rien."""
from odoo import _, models
from odoo.exceptions import UserError

from .genres import (GENRES_LIEN, libelles,
                     selection_elements, selection_zones, taille_element)

SORTES = {"zone": "bf.floorplan.zone", "element": "bf.floorplan.element"}

# La taille de pose d'une zone, en centimètres. ⚠️ C'est celle de l'ÉDITEUR, la MÊME
# pour les dix natures de `GENRES_ZONE` : une zone est une surface qu'on étire ensuite,
# alors que `GENRES_ELEMENT` porte la taille réelle de chaque objet. Nommée ici pour
# qu'on ne la prenne pas pour celle d'une nature.
TAILLE_ZONE = (400.0, 300.0)


class BfFloorplanEdition(models.Model):
    _inherit = "bf.floorplan"

    # --- géométrie ----------------------------------------------------------

    def _caler(self, valeur):
        """Recale sur la grille du plan."""
        self.ensure_one()
        pas = self.pas or 25.0
        return float(round(round(valeur / pas) * pas, 2))

    def _borner(self, x, y, w, h):
        """Garde la forme dans le plan, en gardant sa taille si elle y tient."""
        self.ensure_one()
        pas = self.pas or 25.0
        w = min(max(w, pas), self.largeur)
        h = min(max(h, pas), self.profondeur)
        x = min(max(x, 0.0), self.largeur - w)
        y = min(max(y, 0.0), self.profondeur - h)
        return x, y, w, h

    def _enregistrement(self, sorte, rid):
        modele = SORTES.get(sorte)
        if not modele:
            raise UserError(_("Unknown kind of shape: %s") % sorte)
        rec = self.env[modele].browse(self._entier(rid)).exists()
        if not rec or rec.plan_id != self:
            raise UserError(_("This shape is not on this plan."))
        return rec

    @staticmethod
    def _flottant(valeur):
        try:
            return float(valeur)
        except (TypeError, ValueError):
            raise UserError(_("Invalid coordinate: %s") % (valeur,))

    def _nom_libre(self, sorte, base, n):
        """« Poste de travail 3 », et 4 si le 3 existe déjà : un retrait ne
        doit pas faire renaître un nom déjà pris."""
        pris = set((self.zone_ids if sorte == "zone" else self.element_ids).mapped("name"))
        nom = _("%(nature)s %(n)s") % {"nature": base, "n": n}
        while nom in pris:
            n += 1
            nom = _("%(nature)s %(n)s") % {"nature": base, "n": n}
        return nom

    @staticmethod
    def _entier(valeur):
        try:
            return int(valeur)
        except (TypeError, ValueError):
            raise UserError(_("Invalid shape identifier: %s") % (valeur,))

    # --- gestes -------------------------------------------------------------

    def deplacer(self, sorte, rid, x, y):
        """Nouveau coin haut-gauche, en centimètres du plan."""
        self.ensure_one()
        self._exiger_modifiable()
        rec = self._enregistrement(sorte, rid)
        x, y = self._flottant(x), self._flottant(y)
        x, y, _w, _h = self._borner(self._caler(x), self._caler(y), rec.w, rec.h)
        rec.write({"x": x, "y": y})
        return self.rendu()

    def redimensionner(self, sorte, rid, w, h):
        self.ensure_one()
        self._exiger_modifiable()
        rec = self._enregistrement(sorte, rid)
        w, h = self._caler(self._flottant(w)), self._caler(self._flottant(h))
        pas = self.pas or 25.0
        w = min(max(w, pas), self.largeur - rec.x)
        h = min(max(h, pas), self.profondeur - rec.y)
        rec.write({"w": w, "h": h})
        return self.rendu()

    def tourner(self, rid):
        self.ensure_one()
        self._exiger_modifiable()
        self._enregistrement("element", rid).action_tourner()
        return self.rendu()

    def poser(self, sorte, genre, cx, cy):
        """Pose une forme centrée sur le point cliqué, puis l'annonce."""
        self.ensure_one()
        self._exiger_modifiable()
        if sorte == "zone":
            if genre not in dict(selection_zones()):
                raise UserError(_("Unknown zone type: %s") % genre)
            w, h = TAILLE_ZONE
            nom = self._nom_libre("zone", libelles(self.env, "bf.floorplan.zone").get(genre, genre),
                                  len(self.zone_ids.filtered(lambda z: z.genre == genre)) + 1)
        elif sorte == "element":
            if genre not in dict(selection_elements()):
                raise UserError(_("Unknown item type: %s") % genre)
            w, h = taille_element(genre)
            nom = self._nom_libre("element", libelles(self.env, "bf.floorplan.element").get(genre, genre),
                                  len(self.element_ids.filtered(lambda e: e.genre == genre)) + 1)
        else:
            raise UserError(_("Unknown kind of shape: %s") % sorte)
        cx, cy = self._flottant(cx), self._flottant(cy)
        defaut_w, defaut_h = w, h
        x, y, w, h = self._borner(self._caler(cx - w / 2.0),
                                  self._caler(cy - h / 2.0), w, h)
        vals = {"plan_id": self.id, "name": nom, "genre": genre,
                "x": x, "y": y, "w": w, "h": h}
        rec = self.env[SORTES[sorte]].create(vals)
        # `_borner` rognait la taille par défaut d'une nature plus grande que le plan
        # sans rien en dire : un « Mur de rayonnage » (300 cm) posé sur un plan de
        # 200 cm devenait un mur de 200 cm, et rien ne disait pourquoi. Le plan le
        # consigne, comme il consigne un retrait.
        if w < defaut_w - 1e-6 or h < defaut_h - 1e-6:
            commun = {"nom": rec.display_name, "w": int(w), "h": int(h),
                      "dw": int(defaut_w), "dh": int(defaut_h),
                      "l": int(self.largeur), "p": int(self.profondeur)}
            if sorte == "zone":
                # La phrase nommait la nature de la zone comme si le
                # 400 × 300 venait d'elle. Il vient de l'éditeur, et il est le même
                # pour les dix. Dire la nature ici lui attribuait une taille qui n'est
                # pas la sienne, pour qui lit ce journal.
                corps = _(
                    "\"%(nom)s\" placed at %(w)s × %(h)s cm: the "
                    "placement size of a zone (%(dw)s × %(dh)s cm, the "
                    "same one for all ten types) does not fit in this "
                    "plan (%(l)s × %(p)s cm).") % commun
            else:
                corps = _(
                    "\"%(nom)s\" placed at %(w)s × %(h)s cm: the default "
                    "size of \"%(nature)s\" (%(dw)s × %(dh)s cm) does not "
                    "fit in this plan (%(l)s × %(p)s cm).") % dict(
                        commun,
                        nature=libelles(self.env, "bf.floorplan.element").get(genre, genre))
            self._message_log(body=corps)
        d = self.rendu()
        d["neuf"] = {"sorte": sorte, "id": rec.id}
        return d

    def retirer(self, sorte, rid):
        self.ensure_one()
        self._exiger_modifiable()
        rec = self._enregistrement(sorte, rid)
        nom = rec.display_name
        rec.unlink()
        self._message_log(body=_("\"%s\" removed from the plan.") % nom)
        return self.rendu()

    def lier(self, src, dst, genre="reseau"):
        self.ensure_one()
        self._exiger_modifiable()
        if genre not in dict(GENRES_LIEN):
            raise UserError(_("Unknown link type: %s") % genre)
        a = self._enregistrement("element", src)
        b = self._enregistrement("element", dst)
        self.env["bf.floorplan.lien"].create({
            "plan_id": self.id, "src_id": a.id, "dst_id": b.id, "genre": genre})
        return self.rendu()

    def delier(self, lien_id):
        self.ensure_one()
        self._exiger_modifiable()
        lien = self.env["bf.floorplan.lien"].browse(self._entier(lien_id)).exists()
        if not lien or lien.plan_id != self:
            raise UserError(_("This link is not on this plan."))
        lien.unlink()
        return self.rendu()
