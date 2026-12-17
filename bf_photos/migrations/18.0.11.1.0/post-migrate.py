# The retouch (🪄, Adjust, Ask Gen again) now shows only where a retouch service runs
# (bf_photos.retouch_service). Until this version it was always offered: an install that
# upgrades keeps it, unless the parameter already says otherwise. A new install starts without.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    icp = env["ir.config_parameter"]
    if icp.search_count([("key", "=", "bf_photos.retouch_service")]):
        return
    icp.set_param("bf_photos.retouch_service", "1")  # through the ORM: get_param's cache is cleared
