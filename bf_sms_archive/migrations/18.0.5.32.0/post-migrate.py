"""Installer le pont optionnel des carnets (bf_sms_dav) avec cette montée.

Le pont (``auto_install``) suit en direct les carnets de bf_dav_server pour le
nom des fils. Sur une base existante, rien ne l'installe de lui-même : un
``-u`` ne pose pas un module neuf, même quand toutes ses dépendances sont là.
On le marque donc « to install », et Odoo l'installe dans la même passe, après
les montées (``load_marked_modules``). Rien à faire sans bf_dav_server, ou si
l'arbre ne porte pas le pont (pas de fiche : ``update_list``, qui tourne avant
les migrations, ne l'a pas vu sur le disque).
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        "UPDATE ir_module_module SET state = 'to install'"
        " WHERE name = 'bf_sms_dav' AND state = 'uninstalled'"
        " AND EXISTS (SELECT 1 FROM ir_module_module"
        "             WHERE name = 'bf_dav_server' AND state = 'installed')"
        " RETURNING id")
    if cr.fetchall():
        _logger.info("bf_sms_archive 18.0.5.32.0 : le pont bf_sms_dav sera installé dans cette passe")
