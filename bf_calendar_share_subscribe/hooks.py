# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""À l'installation, les liens qui choisissent leurs agendas reçoivent leurs abonnements.

Avant cette colle, un créneau importé (rangé dans aucune config Nextcloud) paraissait
sur un lien par sa case « hors de tout agenda ». Désormais la famille des
abonnements le juge en premier : un lien reçoit TOUS les abonnements de son
propriétaire, archivés compris, si cette case était cochée, et AUCUN sinon :
sinon les heures prises chez les organisations externes devenaient libres.
"""


def post_init_hook(env):
    Link = env["bf.calendar.share.link"].sudo().with_context(active_test=False)
    Sub = env["bf.calendar.subscription"].sudo().with_context(active_test=False)
    for link in Link.search([]):
        if not link.bf_scope_restricted:
            # Sans effet tant que le choix est éteint.
            abonnements = Sub.with_context(active_test=True).search(
                [("owner_id", "=", link.owner_id.id), ("bf_share_default", "=", True)])
        elif link.include_unfiled:
            abonnements = Sub.search([("owner_id", "=", link.owner_id.id)])
        else:
            abonnements = Sub.browse()
        link.write({"subscription_ids": [(6, 0, abonnements.ids)]})
