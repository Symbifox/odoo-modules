"""Caméra : le registre d'une caméra d'immeuble, sans aucune image.

Symbifox ne lit pas les flux, ne garde aucune image et ne parle à aucun
enregistreur. Il tient ce que la Loi 25 et le guide de la CAI sur la
vidéosurveillance demandent de pouvoir montrer : ce qui est filmé et ce qui ne
l'est pas, l'affiche, la conservation, qui a accès aux images, qui les a
consultées ou extraites, et les demandes d'accès des personnes filmées.

Le lien vers le flux n'est qu'une adresse. Il ne doit porter aucun secret : une
adresse se recopie dans l'historique du navigateur, les journaux du serveur et
tout ce qui la cite.
"""
import ipaddress
import re
from urllib.parse import parse_qsl, unquote, urlsplit

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

RECORDING_MODES = [
    ("continuous", "En continu"),
    ("motion", "Sur détection de mouvement"),
    ("live_only", "En direct seulement (rien n'est enregistré)"),
]

STORAGE_LOCATIONS = [
    ("local", "Enregistreur sur place"),
    ("cloud_quebec", "Nuage hébergé au Québec"),
    ("cloud_canada", "Nuage hébergé au Canada, hors Québec"),
    ("cloud_abroad", "Nuage hébergé hors du Canada"),
    ("unknown", "À vérifier auprès du fournisseur"),
]

# Noms de paramètres qui portent d'ordinaire un secret dans une adresse. On
# compare en minuscules, sans tirets ni soulignés ni points : un nom composé
# (api_token, x-auth-token, AccessKeyId) est attrapé par la racine qu'il
# contient ; un nom court ne l'est qu'exact, pour ne pas refuser « design » ou
# « keyframe ». Refuser une adresse de trop coûte de retirer un paramètre ;
# en laisser passer une coûte un secret recopié partout.
SECRET_ROOTS = (
    "accesskey", "apikey", "appkey", "secretkey", "privatekey", "clientkey", "authkey",
    "sessionkey", "token", "passw", "passcode", "passphrase", "loginpas", "pwd",
    "secret", "authorization", "authtoken", "oauth", "jwt", "credential",
    "sessionid", "sessid", "signature", "hmac", "motdepasse", "bearer", "nonce",
    "accesscode", "authcode",
)
SECRET_EXACT = {
    "u", "pw", "pass", "pin", "otp", "sid", "sig", "key", "auth", "cred", "user",
    "username", "login", "usr", "mdp", "code", "basic", "ticket", "session",
}
# Un segment de chemin qui annonce le secret qui le suit (/token/abcdef). Liste
# courte et exacte : /login ou /auth mènent à une page de connexion, pas à un
# secret.
PATH_SECRETS = {
    "token", "accesstoken", "apikey", "key", "secret", "password", "passwd",
    "jwt", "signature", "sig", "sessionid", "sid",
}
# Un jeton JWT a toujours cette forme : en-tête JSON encodé, point, charge.
JWT = re.compile(r"eyJ[\w-]{5,}\.[\w-]{5,}")


DOOR_WORDS = {"porte", "portes", "door", "doors"}


def excluded_is_declared(text):
    """L'exclusion d'une caméra de couloir nomme les portes (des logements) :
    « Aucune », « Néant » ou « . » ne disent pas ce qui est protégé."""
    from .bf_property_camera_area import words
    return bool(DOOR_WORDS & set(words(text)))


def _is_secret_name(name):
    norm = "".join(c for c in name.lower() if c.isalnum())
    return norm in SECRET_EXACT or any(root in norm for root in SECRET_ROOTS)


def _is_local_host(host):
    """Un hôte du réseau local : adresse privée, ou nom sans domaine public."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host or host.endswith((
            ".local", ".lan", ".internal", ".home.arpa", ".home", ".localdomain", ".ts.net"))
    # 100.64.0.0/10 : l'espace partagé des réseaux superposés (Tailscale).
    return (ip.is_private or ip.is_loopback or ip.is_link_local
            or ip in ipaddress.ip_network("100.64.0.0/10"))


def stream_url_problem(env, url):
    """Pourquoi cette adresse est refusée, ou None si elle passe.

    Sans état : appelée par la contrainte et par les essais. Elle attrape ce
    qui a la forme d'un secret, pas un lien de partage opaque
    (/s/AbCdEf123456) : celui-là, l'aide du champ l'interdit."""
    if not url:
        return None
    if url != url.strip() or any(ord(c) < 33 or c in "\\\x7f" for c in url):
        return env._("L'adresse du flux ne doit contenir ni espace, ni caractère de "
                     "contrôle, ni barre oblique inverse.")
    try:
        parts = urlsplit(url)
        port = parts.port  # lève ValueError sur un port invalide
    except ValueError:
        return env._("L'adresse du flux est mal formée.")
    del port
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return env._("L'adresse du flux doit commencer par https:// (ou http:// pour un "
                     "enregistreur du réseau local). Un flux RTSP ou une autre adresse "
                     "ne s'ouvre pas dans le navigateur.")
    if not parts.hostname:
        return env._("L'adresse du flux n'a pas de nom d'hôte.")
    if "@" in parts.netloc:
        return env._("L'adresse du flux contient un identifiant ou un mot de passe "
                     "(« nom:secret@ »). Un secret ne se met jamais dans une adresse : "
                     "chacun ouvre l'interface du fabricant avec son propre compte.")
    if scheme == "http" and not _is_local_host(parts.hostname):
        return env._("Une adresse en http:// ne vaut que pour un enregistreur du réseau "
                     "local. Sur Internet, l'adresse doit être en https://.")
    if ";" in parts.path:
        return env._("L'adresse du flux porte des paramètres « ; » (p. ex. "
                     "jsessionid), qui contiennent d'ordinaire une session. Retirez-les.")
    if JWT.search(unquote(url)):
        return env._("L'adresse du flux contient un jeton (JWT). Retirez-le : chacun "
                     "ouvre l'interface du fabricant avec son propre compte.")
    for segment in unquote(parts.path).split("/"):
        # « /token=abc » : le nom est avant le « = ».
        if "".join(c for c in segment.split("=")[0].lower() if c.isalnum()) in PATH_SECRETS:
            return env._("Le chemin de l'adresse contient « %s », qui annonce "
                         "d'ordinaire un secret. Retirez-le : chacun ouvre l'interface "
                         "du fabricant avec son propre compte.") % segment
    # Une application à route dans le fragment (#/live?key=…) porte une
    # deuxième requête après le « ? » du fragment.
    chunks = [parts.query, parts.fragment]
    if "?" in parts.fragment:
        chunks.append(parts.fragment.split("?", 1)[1])
    for chunk in chunks:
        pairs = parse_qsl(chunk, keep_blank_values=True)
        # « a=1;token=x » : le « ; » n'est plus un séparateur pour parse_qsl.
        pairs += [tuple(piece.split("=", 1)) for _n, v in list(pairs)
                  for piece in v.split(";")[1:] if "=" in piece]
        for name, value in pairs:
            if _is_secret_name(name):
                return env._("L'adresse du flux porte un paramètre « %s », qui contient "
                             "d'ordinaire un secret. Retirez-le : chacun ouvre "
                             "l'interface du fabricant avec son propre compte.") % name
            if "://" in value or "@" in value:
                return env._("Le paramètre « %s » porte une autre adresse ou un "
                             "identifiant. Retirez-le : il peut contenir un secret.") % name
    return None


class BfPropertyCamera(models.Model):
    _name = "bf.property.camera"
    _description = "Caméra"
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
        tracking=False,
    )
    company_id = fields.Many2one(
        related="building_id.company_id", store=True, string="Société",
    )
    access_point_id = fields.Many2one(
        "bf.property.access.point", string="Point d'accès",
        ondelete="restrict", tracking=True,
        domain="[('building_id', '=', building_id)]",
        help="La porte ou le portier que la caméra surveille, s'il y en a un.",
    )
    area_id = fields.Many2one(
        "bf.property.camera.area", string="Aire filmée",
        ondelete="restrict", index=True, tracking=True,
        domain="[('building_id', '=', building_id)]",
        help="La partie commune que la caméra filme : hall, stationnement, "
             "couloir, local à colis. Elle porte la raison de filmer ce lieu et "
             "son affiche. Une caméra de portier peut s'en passer.",
    )
    area_type = fields.Selection(related="area_id.area_type", string="Type d'aire")
    field_of_view = fields.Text(
        string="Ce qui est filmé", required=True, tracking=True,
        help="Décrire le champ : p. ex. « le vestibule, de la porte extérieure à "
             "la porte intérieure ». Le guide de la CAI demande un champ limité "
             "à ce que la finalité exige.",
    )
    field_excluded = fields.Text(
        string="Ce qui est exclu du champ", tracking=True,
        help="Ce que la caméra ne doit pas voir : portes de logement, fenêtres, "
             "voie publique, clavier du portier.",
    )
    records_audio = fields.Boolean(
        string="Capte le son", tracking=True,
        help="Le son est plus intrusif que l'image et rarement nécessaire. À "
             "justifier dans l'EFVP.",
    )
    recording_mode = fields.Selection(
        RECORDING_MODES, string="Enregistrement", required=True,
        default="continuous", tracking=True,
    )
    retention_days = fields.Integer(
        string="Conservation des images (jours)", default=30, tracking=True,
        help="Réglage de l'enregistreur ou du service infonuagique, pas du "
             "logiciel : Symbifox ne garde aucune image. Le guide de la CAI "
             "propose une trentaine de jours, sauf incident.",
    )
    storage_location = fields.Selection(
        STORAGE_LOCATIONS, string="Où sont gardées les images", required=True,
        default="unknown", tracking=True,
    )
    provider = fields.Char(
        string="Fabricant ou service", tracking=True,
        help="Le nom seulement. Aucun identifiant, aucun mot de passe.",
    )
    sign_date = fields.Date(
        string="Affiche posée le", tracking=True,
        help="L'affiche avise les personnes avant qu'elles entrent dans le champ.",
    )
    sign_location = fields.Char(string="Emplacement de l'affiche", tracking=True)
    sign_photo = fields.Image(
        string="Photo de l'affiche", max_width=1600, max_height=1600, attachment=True,
    )
    sign_missing = fields.Boolean(compute="_compute_sign_missing", string="Affiche manquante")
    area_sign_date = fields.Date(related="area_id.sign_date", string="Affiche de l'aire posée le")
    user_id = fields.Many2one(
        "res.users", string="Responsable", required=True,
        default=lambda self: self.env.user,
        domain=[("share", "=", False)], tracking=True,
        help="Reçoit les demandes d'accès aux images de cette caméra.",
    )
    viewer_ids = fields.Many2many(
        "res.users", "bf_property_camera_viewer_rel", "camera_id", "user_id",
        string="Qui a accès aux images", domain=[("share", "=", False)],
        tracking=True,
        help="Seules ces personnes ouvrent le flux depuis Symbifox, et chaque "
             "ouverture est consignée au journal.",
    )
    # ⚠️ Jamais de tracking : le suivi recopierait l'adresse au chatter, que
    # tout le groupe Consultation lit.
    stream_url = fields.Char(
        string="Lien vers le flux",
        groups="bf_property_core.group_bf_property_manager",
        help="L'adresse de l'interface du fabricant ou de l'enregistreur, "
             "sans identifiant ni mot de passe. Elle s'ouvre dans un nouvel "
             "onglet, et chacun s'y connecte avec son propre compte. Jamais un "
             "lien de partage, qui donne accès aux images sans connexion : "
             "c'est un secret.",
    )
    has_stream_url = fields.Boolean(compute="_compute_has_stream_url", string="A un lien")
    can_view_images = fields.Boolean(compute="_compute_can_view_images")
    log_ids = fields.One2many("bf.property.camera.log", "camera_id", string="Journal")
    log_count = fields.Integer(compute="_compute_log_count", string="Consultations")
    note = fields.Text(string="Note")

    @api.depends("sign_date", "active", "area_id.sign_date")
    def _compute_sign_missing(self):
        # L'affiche de l'aire vaut pour toutes ses caméras.
        for cam in self:
            cam.sign_missing = cam.active and not (cam.sign_date or cam.area_id.sign_date)

    def _compute_has_stream_url(self):
        for cam in self:
            cam.has_stream_url = bool(cam.sudo().stream_url)

    @api.depends_context("uid")
    def _compute_can_view_images(self):
        for cam in self:
            cam.can_view_images = self.env.user in cam.viewer_ids

    def _compute_log_count(self):
        if not self.env.user.has_group("bf_property_core.group_bf_property_manager"):
            for cam in self:
                cam.log_count = 0
            return
        data = self.env["bf.property.camera.log"]._read_group(
            [("camera_id", "in", self.ids)], ["camera_id"], ["__count"])
        counts = {cam.id: n for cam, n in data}
        for cam in self:
            cam.log_count = counts.get(cam.id, 0)

    @api.constrains("stream_url")
    def _check_stream_url(self):
        for cam in self.sudo():
            problem = stream_url_problem(self.env, cam.stream_url)
            if problem:
                raise ValidationError(problem)

    @api.constrains("access_point_id", "building_id")
    def _check_access_point(self):
        for cam in self:
            if cam.access_point_id and cam.access_point_id.building_id != cam.building_id:
                raise ValidationError(_(
                    "Le point d'accès %(point)s n'est pas dans l'immeuble %(building)s.")
                    % {"point": cam.access_point_id.display_name,
                       "building": cam.building_id.display_name})

    @api.constrains("access_point_id", "area_id", "building_id", "active")
    def _check_place(self):
        for cam in self:
            if cam.access_point_id.point_type == "unit_door":
                raise ValidationError(_(
                    "Une caméra ne surveille jamais la porte d'un logement (%s) : "
                    "l'avis aux résidents le promet.") % cam.access_point_id.display_name)
            if cam.active and cam.area_id and not cam.area_id.active:
                raise ValidationError(_(
                    "L'aire %s est archivée : rattachez la caméra à une aire active.")
                    % cam.area_id.display_name)
            if not cam.access_point_id and not cam.area_id:
                raise ValidationError(_(
                    "Dites ce que la caméra %s surveille : un point d'accès (le "
                    "portier, une porte) ou une aire filmée (le hall, le "
                    "stationnement).") % cam.name)
            if cam.area_id and cam.area_id.building_id != cam.building_id:
                raise ValidationError(_(
                    "L'aire %(area)s n'est pas dans l'immeuble %(building)s.")
                    % {"area": cam.area_id.display_name,
                       "building": cam.building_id.display_name})

    @api.constrains("area_id", "field_excluded")
    def _check_corridor_exclusion(self):
        # Un couloir mène aux logements : la caméra dit ce qu'elle ne filme pas.
        # Une caméra archivée y est tenue aussi : l'aire qui devient un couloir
        # la contrôle (_check_corridor_cameras), et désarchiver ne change rien
        # à ce qu'elle exclut.
        for cam in self:
            if cam.area_id.area_type == "corridor" and not excluded_is_declared(cam.field_excluded):
                raise ValidationError(_(
                    "Une caméra de couloir dit ce qu'elle ne filme pas : les portes "
                    "des logements, au moins. Nommez-les dans « Ce qui est exclu du "
                    "champ »."))

    @api.constrains("retention_days")
    def _check_retention(self):
        for cam in self:
            if cam.retention_days < 0:
                raise ValidationError(_("La conservation ne peut pas être négative."))

    @api.constrains("user_id", "viewer_ids")
    def _check_users_can_read(self):
        # Sans le groupe Consultation, le responsable ne pourrait pas ouvrir les
        # demandes qui lui sont confiées, ni une personne autorisée ouvrir la
        # fiche qui porte le bouton du flux.
        for cam in self:
            for user in cam.user_id | cam.viewer_ids:
                if user.share or not user.has_group("bf_property_core.group_bf_property_user"):
                    raise ValidationError(_(
                        "%s n'a pas l'accès Immobilier / Consultation : il ne "
                        "pourrait pas ouvrir cette caméra.") % user.name)

    @api.model
    def default_get(self, fields_list):
        # Une valeur par défaut (ir.default) posée sur l'adresse serait rendue à
        # quiconque ouvre une fiche neuve, groupe ou pas.
        res = super().default_get(fields_list)
        if not self.env.user.has_group("bf_property_core.group_bf_property_manager"):
            res.pop("stream_url", None)
        return res

    def write(self, vals):
        if "building_id" in vals and self.env["bf.property.camera.log"].sudo().search_count(
                [("camera_id", "in", self.ids),
                 ("building_id", "!=", vals["building_id"])], limit=1):
            raise UserError(_("Une caméra qui a un journal ne change pas d'immeuble : "
                              "archivez-la et déclarez-en une nouvelle."))
        return super().write(vals)

    def unlink(self):
        # Le journal tient à sa caméra (ondelete="restrict") : le dire avant que
        # la base le refuse.
        if self.env["bf.property.camera.log"].sudo().search_count(
                [("camera_id", "in", self.ids)], limit=1):
            raise UserError(_("Une caméra qui a un journal de consultations ne se "
                              "supprime pas : archivez-la."))
        return super().unlink()

    def action_open_stream(self):
        return self._open_wizard("consultation")

    def action_log_extraction(self):
        return self._open_wizard("extraction")

    def _open_wizard(self, kind):
        self.ensure_one()
        self.env["bf.property.camera.open"]._check_viewer(self)
        return {
            "type": "ir.actions.act_window",
            "name": (_("Ouvrir le flux") if kind == "consultation"
                     else _("Consigner une extraction")),
            "res_model": "bf.property.camera.open",
            "view_mode": "form",
            "target": "new",
            "context": {"default_camera_id": self.id, "default_kind": kind},
        }

    def action_view_log(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Journal : %s") % self.display_name,
            "res_model": "bf.property.camera.log",
            "view_mode": "list,form",
            "domain": [("camera_id", "=", self.id)],
        }
