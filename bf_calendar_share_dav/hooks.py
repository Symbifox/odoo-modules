# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""À l'installation, les liens qui choisissent leurs agendas reçoivent leurs agendas Odoo.

Avant cette colle, les événements rangés dans aucune config Nextcloud ACTIVE
paraissaient sur un lien par sa case « hors de tout agenda » (« seulement dans
Odoo » avant 1.3.0). Désormais les agendas Odoo les jugent : pour qu'un lien
montre exactement ce qu'il montrait, il reçoit TOUS les agendas Odoo de son
propriétaire, archivés compris (leurs événements restent actifs), si cette case
était cochée, et AUCUN sinon. Les configs Nextcloud actives jugent leurs
événements avant les agendas Odoo, donc leur choix ne change pas.

Pas de repli sur les agendas « montrés par défaut » : un repli élargissait un
lien au-delà de ce qu'il montrait.
"""


def post_init_hook(env):
    Link = env["bf.calendar.share.link"].sudo().with_context(active_test=False)
    Agenda = env["bf.dav.calendar"].sudo().with_context(active_test=False)
    for link in Link.search([]):
        if not link.bf_scope_restricted:
            # Sans effet tant que le choix est éteint ; si l'usager l'allume, ses
            # agendas ordinaires sont déjà cochés au lieu de tout décochés.
            agendas = Link.with_context(active_test=True)._bf_agendas_odoo_par_defaut(link.owner_id)
        elif link.include_unfiled:
            agendas = Agenda.search([("owner_id", "=", link.owner_id.id)])
        else:
            agendas = Agenda.browse()
        link.write({"dav_calendar_ids": [(6, 0, agendas.ids)]})
