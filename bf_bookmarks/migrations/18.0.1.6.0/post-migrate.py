# -*- coding: utf-8 -*-
"""18.0.1.6.0 : chaque Perso reçoit sa « Barre de favoris », et ce qui était
à la racine du Perso y descend, dans le même ordre.

Avant cette version, l'extension se tenait dans un dossier « Symbifox » de la barre, avec un
sous-dossier par portée : les signets de la personne arrivaient deux niveaux plus bas.
Le Perso ne porte désormais que ses dossiers marqués, un par racine du navigateur.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    moved = env["bf.bookmark.folder"]._migrate_browser_roots()
    _logger.info("bf_bookmarks %s noeud(s) descendu(s) sous la barre de favoris", moved)
