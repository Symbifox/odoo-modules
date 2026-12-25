from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """La case « Canal d'équipe » du projet suit désormais le réglage : un locataire qui a
    déjà allumé les canaux par projet garde la case visible."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    Canal = env["discuss.channel"]
    Canal._bf_equipe_groupe_projet(Canal._bf_equipe_reglages()["project"])
