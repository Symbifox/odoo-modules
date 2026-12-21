"""Carry the old installable-app list over to the Settings screen.

Until 18.0.3.36.0 the choice was the system parameter
``bluefox_branding.scoped_app_modules``: module names separated by commas, empty
meaning every application. It becomes one ``bluefox_branding.pwa_app`` per tile
(``models/pwa_app.py``) and a switch in Settings.

- Every tile gets its record, unticked.
- Parameter empty or absent: nothing else, the switch stays off and every
  application stays installable, as before.
- Parameter set: the switch goes on and the tiles of the modules it names are
  ticked, with no group, which is exactly what it meant. A name with no active
  tile (never had one, or archived, like Discuss on some databases) is logged and
  dropped: the menu entry could not offer it.

The parameter itself is left in place, unread: going back to an older version
(with its database) restores the list as it was at the upgrade. Run again on the
same base, the migration changes nothing: ticks are only ever added, and a switch
already on stays on. (Turning the switch off deletes its parameter, so a re-run
after that would turn it back on; Odoo runs a version's migration once.)
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

RESTRICT_PARAM = "bluefox_branding.scoped_app_restrict"
LEGACY_MODULES_PARAM = "bluefox_branding.scoped_app_modules"


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Apps = env["bluefox_branding.pwa_app"]
    created = Apps._sync()
    params = env["ir.config_parameter"].sudo()
    raw = params.get_param(LEGACY_MODULES_PARAM) or ""
    wanted = {name.strip() for name in raw.split(",") if name.strip()}
    _logger.info(
        "bluefox_branding 18.0.3.36.0: %s tile(s) listed, old list of %s module(s)",
        len(created), len(wanted),
    )
    if not wanted:
        return
    if params.get_param(RESTRICT_PARAM) is False:
        params.set_param(RESTRICT_PARAM, "True")
    apps = Apps.search([("module", "in", sorted(wanted))])
    apps.filtered(lambda app: not app.installable).write({"installable": True})
    missing = wanted - set(apps.mapped("module"))
    if missing:
        _logger.warning(
            "bluefox_branding 18.0.3.36.0: no tile for %s, dropped from the list",
            ", ".join(sorted(missing)),
        )
