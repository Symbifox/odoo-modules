"""Installer le pont optionnel du clavier (bf_softphone_dav) avec cette montée.

Le pont (``auto_install``) fait proposer au clavier du téléphone les cartes des
carnets personnels. Sur une base existante, rien ne l'installe de lui-même : un
``-u`` ne pose pas un module neuf. On le marque « to install » là où
bf_softphone ET bf_dav_server sont installés, et Odoo l'installe dans la même
passe, après les montées (``load_marked_modules``), comme le pont bf_sms_dav en
18.0.5.32.0. Si l'arbre ne porte pas le pont (pas de fiche : ``update_list``,
qui tourne avant les migrations, ne l'a pas vu sur le disque), rien ne
l'installera plus tard : un avertissement le dit.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        "UPDATE ir_module_module SET state = 'to install'"
        " WHERE name = 'bf_softphone_dav' AND state = 'uninstalled'"
        " AND EXISTS (SELECT 1 FROM ir_module_module"
        "             WHERE name = 'bf_softphone' AND state IN ('installed', 'to upgrade'))"
        " AND EXISTS (SELECT 1 FROM ir_module_module"
        "             WHERE name = 'bf_dav_server' AND state IN ('installed', 'to upgrade'))"
        " RETURNING id")
    if cr.fetchall():
        _logger.info("bf_sms_archive 18.0.5.34.0 : le pont bf_softphone_dav sera installé dans cette passe")
        return
    # Les deux modules sont là mais l'arbre ne porte pas le pont : cette
    # migration ne se rejouera pas, et un -u n'installe pas un module neuf.
    # On le dit, pour qu'il soit posé à la main (-i) avec son dossier.
    cr.execute(
        "SELECT name FROM ir_module_module"
        " WHERE name IN ('bf_softphone_dav', 'bf_softphone', 'bf_dav_server')"
        " AND (name = 'bf_softphone_dav' OR state IN ('installed', 'to upgrade'))")
    presents = {nom for (nom,) in cr.fetchall()}
    if presents == {"bf_softphone", "bf_dav_server"}:
        _logger.warning(
            "bf_sms_archive 18.0.5.34.0 : bf_softphone et bf_dav_server sont installés, mais le pont"
            " bf_softphone_dav n'est pas dans l'arbre : le clavier ne lira pas les carnets. Poser le"
            " dossier du pont puis l'installer (-i bf_softphone_dav).")
