"""Aire filmée : une partie commune de l'immeuble sous l'œil d'une ou de
plusieurs caméras (hall, stationnement, couloir, local à colis).

L'aire porte ce que les caméras d'un même lieu partagent : la raison de filmer
ce lieu, et l'affiche qui avise avant d'y entrer. Une caméra de portier n'a pas
besoin d'aire (son point d'accès suffit) ; une caméra qui ne surveille aucune
porte en a une.

Jamais une toilette, une douche ni un vestiaire : ces lieux ne figurent pas
parmi les types offerts, et une aire qui les nomme est refusée. Les logements
se protègent autrement : une caméra de couloir dit ce qu'elle ne filme pas
(les portes des logements), et aucune caméra ne surveille la porte d'un
logement.
"""
import re
import unicodedata

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

AREA_TYPES = [
    ("entrance", "Entrée"),
    ("hall", "Hall"),
    ("corridor", "Couloir"),
    ("parking", "Stationnement"),
    ("parcel_room", "Local à colis"),
    ("elevator", "Ascenseur"),
    ("laundry", "Buanderie commune"),
    ("storage", "Rangement commun"),
    ("exterior", "Abords de l'immeuble"),
    ("other", "Autre aire commune"),
]

# Ce qui ne se filme jamais, même dans une aire commune. Comparé sans accents,
# en minuscules, au nom de l'aire, mot par mot, chaque mot au singulier ou au
# pluriel en « s » : « salles de bains » attrapé, « bainville » non. Chaque
# expression est aussi cherchée collée, contre un mot ou deux ou trois mots
# voisins réunis : « salledebain », « Bath room », « Toil ettes » attrapés,
# « salle de toilettage » non.
# Les logements, eux, se protègent par le champ exclu : un couloir « des
# logements 201 à 210 » est une aire commune légitime.
FORBIDDEN_WORDS = (
    "toilette", "wc", "w c", "salle de bain", "chambre de bain", "sdb", "salle d eau",
    "sanitaire", "lavabo", "urinoir", "cabinet d aisance", "douche", "vestiaire",
    "cabine d essayage", "sauna", "bathroom", "washroom", "restroom", "lavatory",
    "lavatories", "toilet", "urinal", "shower", "changing room", "change room",
    "locker room", "dressing room", "fitting room", "men s room", "women s room",
    "ladies room", "powder room",
)
# Caractères invisibles qui couperaient un mot sans se voir : espace sans
# chasse, trait d'union conditionnel, liants.
INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\u00ad\ufeff"))
_FORBIDDEN_RE = [
    (word,
     re.compile(r"\b" + r" ".join(re.escape(w) + "s?" for w in word.split()) + r"\b"),
     re.compile("".join(re.escape(w) + "s?" for w in word.split())))
    for word in FORBIDDEN_WORDS
]


def _plain(text):
    text = unicodedata.normalize("NFKD", (text or "").translate(INVISIBLE))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def words(text):
    """Les mots d'un texte, sans accents ni ponctuation ni caractère invisible."""
    return re.sub(r"[^a-z0-9]+", " ", _plain(text)).split()


def forbidden_place(name):
    """Le mot interdit que nomme ce lieu, ou None."""
    found = words(name)
    plain = " ".join(found)
    # Un mot, ou deux ou trois mots voisins réunis : un mot coupé par une
    # espace se recolle, sans qu'un mot interdit soit cherché DANS un autre.
    glued = {"".join(found[i:i + n]) for n in (1, 2, 3) for i in range(len(found))}
    for word, spaced, together in _FORBIDDEN_RE:
        if spaced.search(plain) or any(together.fullmatch(g) for g in glued):
            return word
    return None


class BfPropertyCameraArea(models.Model):
    _name = "bf.property.camera.area"
    _description = "Aire filmée"
    _inherit = ["mail.thread"]
    _order = "building_id, sequence, name"

    name = fields.Char(string="Nom", required=True, tracking=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, tracking=True)
    building_id = fields.Many2one(
        "bf.property.building", string="Immeuble", required=True,
        ondelete="restrict", index=True, tracking=True,
    )
    organisation_id = fields.Many2one(
        related="building_id.organisation_id", store=True, string="Organisation",
    )
    company_id = fields.Many2one(
        related="building_id.company_id", store=True, string="Société",
    )
    area_type = fields.Selection(
        AREA_TYPES, string="Type d'aire", required=True, tracking=True,
        help="Jamais l'intérieur d'un logement, une toilette ni un vestiaire.",
    )
    reason = fields.Text(
        string="Pourquoi filmer cette aire", required=True, tracking=True,
        help="Le problème réel que les caméras règlent ici : vols de colis, "
             "intrusions au stationnement, méfaits répétés. La Loi 25 ne permet "
             "de recueillir que ce qui est nécessaire (LPRPSP, art. 4 et 5) : "
             "« par prudence » ne suffit pas. Sans nommer personne : ce texte "
             "est recopié dans l'EFVP.",
    )
    alternatives = fields.Text(
        string="Solutions moins intrusives envisagées", tracking=True,
        help="Éclairage, serrure, casiers, présence d'un concierge : ce qui a été "
             "essayé ou écarté avant de filmer, et pourquoi.",
    )
    sign_date = fields.Date(
        string="Affiche posée le", tracking=True,
        help="Une affiche à l'entrée de l'aire avise avant qu'on entre dans le "
             "champ de ses caméras. Elle vaut pour toutes les caméras de l'aire.",
    )
    sign_location = fields.Char(string="Emplacement de l'affiche", tracking=True)
    sign_photo = fields.Image(
        string="Photo de l'affiche", max_width=1600, max_height=1600, attachment=True,
    )
    camera_ids = fields.One2many("bf.property.camera", "area_id", string="Caméras")
    camera_count = fields.Integer(compute="_compute_camera_count", string="Nombre de caméras")
    note = fields.Text(string="Note")

    @api.depends("camera_ids")
    def _compute_camera_count(self):
        data = self.env["bf.property.camera"]._read_group(
            [("area_id", "in", self.ids)], ["area_id"], ["__count"])
        counts = {area.id: n for area, n in data}
        for area in self:
            area.camera_count = counts.get(area.id, 0)

    @api.constrains("name", "area_type")
    def _check_place(self):
        for area in self:
            word = forbidden_place(area.name)
            if word:
                raise ValidationError(_(
                    "« %(name)s » nomme un lieu où l'on ne filme jamais (%(word)s) : "
                    "une toilette, une douche ou un vestiaire. Une caméra ne s'y "
                    "déclare pas.")
                    % {"name": area.name, "word": word})

    def _all_cameras(self):
        # Archivées comprises : désarchiver ne repasse pas par les gardes de l'aire.
        return self.env["bf.property.camera"].with_context(active_test=False).search(
            [("area_id", "in", self.ids)])

    @api.constrains("area_type")
    def _check_corridor_cameras(self):
        # Le même contrôle que sur la caméra, quand c'est l'aire qui devient
        # un couloir.
        from .bf_property_camera import excluded_is_declared
        for area in self.filtered(lambda a: a.area_type == "corridor"):
            if area._all_cameras().filtered(lambda c: not excluded_is_declared(c.field_excluded)):
                raise ValidationError(_(
                    "Une caméra de couloir dit ce qu'elle ne filme pas : les portes "
                    "des logements, au moins. Nommez-les dans « Ce qui est exclu "
                    "du champ » de chaque caméra de l'aire %s.") % area.display_name)

    @api.constrains("reason")
    def _check_reason(self):
        # Quatre mots au moins : « Par prudence », « Pour sécurité », « Au cas
        # où » ne disent pas quel problème les caméras règlent.
        for area in self:
            found = words(area.reason)
            if len(found) < 4 or sum(len(w) for w in found) < 15:
                raise ValidationError(_(
                    "Dites pourquoi filmer cette aire : le problème réel que les "
                    "caméras y règlent, en une phrase. « Par prudence » ne suffit pas."))

    @api.constrains("active")
    def _check_archive(self):
        # Une aire archivée ne couvre plus rien : ni affiche, ni raison à l'EFVP.
        for area in self.filtered(lambda a: not a.active):
            if area.camera_ids:
                raise ValidationError(_(
                    "L'aire %s a encore des caméras actives : archivez-les, ou "
                    "rattachez-les ailleurs, avant d'archiver l'aire.") % area.display_name)

    @api.constrains("building_id")
    def _check_cameras_building(self):
        for area in self:
            if area._all_cameras().filtered(lambda c: c.building_id != area.building_id):
                raise ValidationError(_(
                    "Les caméras de l'aire %s sont dans un autre immeuble : une aire "
                    "ne change pas d'immeuble avec ses caméras.") % area.display_name)

    def unlink(self):
        # Une caméra archivée compte aussi : son journal tient à elle.
        if self.env["bf.property.camera"].sudo().with_context(active_test=False).search_count(
                [("area_id", "in", self.ids)], limit=1):
            raise UserError(_("Une aire qui a des caméras ne se supprime pas : "
                              "archivez-la, ou rattachez ses caméras ailleurs."))
        return super().unlink()

    def action_view_cameras(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Caméras : %s") % self.display_name,
            "res_model": "bf.property.camera",
            "view_mode": "list,form",
            "domain": [("area_id", "=", self.id)],
            "context": {"default_area_id": self.id,
                        "default_building_id": self.building_id.id},
        }
