from . import controllers, models


def post_init_hook(env):
    """Turn the page on at INSTALL only.

    A Boolean `config_parameter` deletes its row when unticked, so a data file
    (even noupdate) would bring the page back at every upgrade once its xmlid is
    gone. The hook runs once, and unticking then stays unticked.
    """
    env["ir.config_parameter"].sudo().set_param("bf_meeting_landing.enabled", "True")
