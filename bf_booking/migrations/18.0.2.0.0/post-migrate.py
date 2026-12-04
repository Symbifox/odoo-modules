# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Remise à niveau d'une base qui avait l'ancien cœur (spec, section 12).

Le renommage du module en base n'est pas fait ici : il précède cette montée.
Ce script fait deux choses, rejouables sans effet de bord.

1. Le nom des combinaisons est stocké : il est recalculé pour toutes,
   archivées comprises, afin que la mention française du calendrier imposé
   apparaisse.

2. Les règles d'accès et le type d'activité sont des données ``noupdate`` :
   une montée ne réécrit pas leurs libellés, et une base migrée garderait
   ceux de l'ancien cœur, en anglais. On leur donne ceux d'une base neuve, lus
   dans nos propres fichiers XML (aucun libellé n'est recopié ici). Pour le type
   d'activité, dont le nom est traduisible, on ne garde que la source
   française : le chargement des traductions qui suit ce script (``en.po``)
   remplit l'anglais, comme sur une base neuve.

Les domaines des règles ne sont pas touchés : ils sont identiques à ceux de
l'ancien cœur, ce que les essais vérifient sur une base neuve et une mesure
sur une base migrée.
"""

import logging

from lxml import etree

from odoo import SUPERUSER_ID, api
from odoo.tools import file_open

_logger = logging.getLogger(__name__)

_FICHIERS = (
    "bf_booking/security/bf_booking_security.xml",
    "bf_booking/data/bf_booking_data.xml",
)
_MODELES = ("ir.rule", "mail.activity.type")


def _libelles_de_nos_fichiers():
    """{xmlid: nom} des enregistrements noupdate visés, lus dans nos XML."""
    libelles = {}
    for chemin in _FICHIERS:
        with file_open(chemin, "rb") as fichier:
            arbre = etree.parse(fichier)
        for record in arbre.iter("record"):
            if record.get("model") not in _MODELES:
                continue
            nom = record.find("field[@name='name']")
            if nom is not None and nom.text:
                libelles[f"bf_booking.{record.get('id')}"] = nom.text.strip()
    return libelles


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})

    combinaisons = (
        env["resource.booking.combination"].with_context(active_test=False).search([])
    )
    combinaisons._compute_name()
    combinaisons.flush_recordset(["name"])
    _logger.info("bf_booking : nom recalculé pour %d combinaison(s)", len(combinaisons))

    for xmlid, nom in _libelles_de_nos_fichiers().items():
        record = env.ref(xmlid, raise_if_not_found=False)
        if not record:
            _logger.warning("bf_booking : %s absent, libellé non réécrit", xmlid)
            continue
        if record._name == "mail.activity.type":
            cr.execute(
                "UPDATE mail_activity_type SET name = jsonb_build_object('en_US', %s)"
                " WHERE id = %s",
                [nom, record.id],
            )
            record.invalidate_recordset(["name"])
        else:
            record.name = nom
        _logger.info("bf_booking : libellé de %s remis à celui d'une base neuve", xmlid)
