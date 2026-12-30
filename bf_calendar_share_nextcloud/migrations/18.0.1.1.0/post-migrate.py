# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Le choix d'agendas Nextcloud des liens passe au choix commun.

Avant : une liste vide voulait dire « tous », et une case « événements
seulement dans Odoo » à part. Maintenant : « seulement les agendas cochés »
et « rencontres hors de tout agenda », sur bf_calendar_share. Chaque lien
garde exactement ce qu'il montrait :

- liste vide et Odoo seul coché : tout (rien ne change, choix éteint) ;
- liste vide sans Odoo seul : tous ses agendas Nextcloud, sans les autres ;
- liste remplie : la même liste, Odoo seul selon la case d'avant.

Seules les configs ACTIVES comptent : Odoo 18 retire les fiches archivées à la
lecture d'un Many2many, donc l'ancien pont voyait une liste vide (« tous ») là
où il ne restait que des configs archivées. Un NULL se lit faux, comme l'ORM
le lisait.

Limite connue : un événement rangé dans une
config ARCHIVÉE n'est plus jugé par Nextcloud mais par la famille suivante
(agenda Odoo, ou « hors de tout agenda »). Un lien qui choisit ses configs, et
dont le propriétaire a de tels événements, peut donc en montrer qu'il cachait,
ou en cacher qu'il montrait. La migration nomme ces liens au journal, à revoir.

La colonne ``include_odoo_only`` est lue ici, une fois : Odoo la retire à la fin
de la montée, après les migrations.
"""


import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        SELECT column_name FROM information_schema.columns
         WHERE table_name = 'bf_calendar_share_link' AND column_name = 'include_odoo_only'
    """)
    if not cr.fetchone():
        return
    cr.execute("""
        SELECT l.id, l.owner_id, COALESCE(l.include_odoo_only, FALSE),
               ARRAY(SELECT r.nextcloud_calendar_sync_config_id
                       FROM bf_calendar_share_link_nextcloud_calendar_sync_config_rel r
                       JOIN nextcloud_calendar_sync_config c
                         ON c.id = r.nextcloud_calendar_sync_config_id AND c.active
                      WHERE r.bf_calendar_share_link_id = l.id)
          FROM bf_calendar_share_link l
    """)
    for link_id, owner_id, odoo_seul, agendas in cr.fetchall():
        if not agendas and odoo_seul:
            continue  # tout : le choix reste éteint (bf_calendar_share 1.3.0 l'a éteint)
        if not agendas:
            cr.execute("""
                INSERT INTO bf_calendar_share_link_nextcloud_calendar_sync_config_rel
                       (bf_calendar_share_link_id, nextcloud_calendar_sync_config_id)
                SELECT %s, c.id FROM nextcloud_calendar_sync_config c
                 WHERE c.active AND (c.calendar_owner_id IS NULL OR c.calendar_owner_id = %s)
                ON CONFLICT DO NOTHING
            """, (link_id, owner_id))
        cr.execute("""
            UPDATE bf_calendar_share_link
               SET bf_scope_restricted = TRUE, include_unfiled = %s
             WHERE id = %s
        """, (odoo_seul, link_id))
    cr.execute("""
        SELECT l.id, count(e.id)
          FROM bf_calendar_share_link l
          JOIN calendar_event e ON e.user_id = l.owner_id AND e.active
          JOIN nextcloud_calendar_sync_config c ON c.id = e.x_nc_calendar_id AND NOT c.active
         WHERE l.bf_scope_restricted
         GROUP BY l.id
    """)
    for link_id, nombre in cr.fetchall():
        _logger.warning(
            "Lien de partage %s : %s événement(s) du propriétaire sont dans une config Nextcloud "
            "archivée ; ils suivent désormais l'agenda Odoo ou « hors de tout agenda ». "
            "Vérifier les agendas cochés de ce lien.", link_id, nombre)
