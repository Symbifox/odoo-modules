"""L'appli installable d'une porte de Gen.

Odoo sert n'importe quelle application comme appli autonome par
``/scoped_app`` ; son manifeste ne connaît qu'un ``app_id``, et n'en tire que
l'icône. La porte se donne un ``app_id`` à elle (``bf_claude_chat_door_<id>``)
pour que l'appli installée porte SON image et pas celle de Gen.
"""

import base64

from odoo import http
from odoo.http import request
from odoo.tools import file_open, image_process
from odoo.tools.mimetypes import guess_mimetype

from odoo.addons.web.controllers.webmanifest import WebManifest

from ..models.claude_chat_door import DOOR_APP_RE, GEN_ICON

# Les tailles que le manifeste annonce, et les seules que la route rend : elle
# ne doit pas devenir un redimensionneur d'images à la demande.
DOOR_ICON_SIZES = (192, 512)


def _door_for_icon(door_id):
    """La porte active ``door_id``, lue en sudo : la route est publique.

    Rien de plus que son image n'en sort.
    """
    door = request.env["claude.chat.door"].sudo().browse(int(door_id)).exists()
    return door if door and door.active else None


class GenDoorManifest(WebManifest):

    def _get_scoped_app_icons(self, app_id):
        match = DOOR_APP_RE.match(app_id or "")
        if not match or not _door_for_icon(match.group(1)):
            return super()._get_scoped_app_icons(app_id)
        door_id = int(match.group(1))
        return [{
            "src": "/bf_claude_chat/door_icon/%d/%d.png" % (door_id, size),
            "sizes": "%dx%d" % (size, size),
            "type": "image/png",
            "purpose": "any",
        } for size in DOOR_ICON_SIZES]

    @http.route("/bf_claude_chat/door_icon/<int:door_id>/<int:size>.png",
                type="http", auth="public", methods=["GET"], readonly=True)
    def door_icon(self, door_id, size, **kwargs):
        """L'image de la porte, carrée et à la taille demandée.

        Publique comme les icônes de ``bluefox_branding`` : le navigateur lit le
        manifeste et ses icônes sans session. Une porte archivée ou inconnue
        rend 404.
        """
        if size not in DOOR_ICON_SIZES:
            raise request.not_found()
        door = _door_for_icon(door_id)
        if not door:
            raise request.not_found()
        source = base64.b64decode(door.image_1920) if door.image_1920 else b""
        # Seuls PNG et JPEG se redimensionnent ici : `image_process` rend tel
        # quel un SVG ou un WebP, qui partirait à sa taille d'origine sous
        # « image/png ». L'icône de Gen les remplace.
        if guess_mimetype(source) not in ("image/png", "image/jpeg"):
            with file_open(GEN_ICON, "rb") as icon:
                source = icon.read()
        image = image_process(source, size=(size, size), expand=True,
                              output_format="PNG")
        return request.make_response(image, headers=[
            ("Content-Type", "image/png"),
            ("Cache-Control", "public, max-age=3600"),
        ])
