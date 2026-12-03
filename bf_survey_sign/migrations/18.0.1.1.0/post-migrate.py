from odoo import SUPERUSER_ID, api

from odoo.addons.bf_survey_sign.models.survey_user_input import _reseal_with_own_key


def migrate(cr, version):
    """1.0 keyed the fingerprints with database.secret. The module's own key
    is random: a copy of the database carries it, and database.secret must
    not go with it. The fingerprints that still match under database.secret
    are taken again with the new key; the others keep reading as changed."""
    if not version:
        return
    _reseal_with_own_key(api.Environment(cr, SUPERUSER_ID, {}))
