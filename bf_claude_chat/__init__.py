from . import controllers
from . import models


def uninstall_hook(env):
    """Les tuiles et actions des portes n'ont pas d'identifiant XML ;
    sans ce crochet, elles survivraient au module et ouvriraient une action morte."""
    doors = env["claude.chat.door"].sudo().with_context(active_test=False).search([])
    menus, actions = doors.menu_id, doors.action_id
    menus.unlink()
    actions.unlink()
