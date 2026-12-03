import logging
from datetime import datetime

from odoo import fields
from odoo.tools.convert import convert_file

from . import models

_logger = logging.getLogger(__name__)

# Posé par la pré-migration de bf_gamification 18.0.3.3.0 quand les enregistrements du
# helpdesk déménagent du cœur. Sa valeur : l'heure UTC du déménagement, à partir de
# laquelle le cœur a cessé de créditer les tickets.
MIGRATED_KEY = 'bf_gamification_helpdesk.moved_from_core'
MIGRATED_FORMAT = '%Y-%m-%d %H:%M:%S'
BACKFILL_HOURS = 96

CORE = 'bf_gamification'
BRIDGE = 'bf_gamification_helpdesk'
# Les cinq identifiants XML que le cœur a confiés au pont (bf_gamification 18.0.3.3.0).
MOVED = (
    'xp_rule_ticket_resolve',
    'badge_first_ticket',
    'badge_10_tickets',
    'badge_25_tickets',
    'challenge_resolve_ticket',
)

# Règle, badges et défi : chargés par le crochet, pas par la clé `data` du manifeste.
# Un `-i` charge la clé `data` en mode init, qui RÉÉCRIT les fiches `noupdate` existantes
# depuis le XML ; sur une base migrée, ces fiches existent déjà (la pré-migration du cœur
# leur a donné l'identifiant du pont) et un gestionnaire a pu les ajuster.
DATA_FILES = (
    'data/gamification_xp_rule_data.xml',
    'data/gamification_badge_data.xml',
    'data/gamification_challenge_data.xml',
)


def _take_over_from_core(cr):
    """Le déménagement du cœur vers le pont : rend la liste des noms déplacés.

    DUPLIQUÉ, à dessein, de `bf_gamification/migrations/18.0.3.3.0/pre-migrate.py` :
    toute retouche se reporte des deux côtés. Un identifiant déjà au pont gagne : on ne
    déplace que ce qui n'y est pas, jamais deux lignes pour un même nom (idempotent).
    `noupdate = true` forcé : `_process_end` supprime la fiche d'un identifiant
    `noupdate = false` que le XML du module ne charge plus. S'il a déplacé quelque chose,
    il date le déménagement (même marqueur, même format) ; une heure déjà posée gagne."""
    cr.execute(
        """
        UPDATE ir_model_data core
           SET module = %s, noupdate = true
         WHERE core.module = %s
           AND core.name IN %s
           AND NOT EXISTS (SELECT 1 FROM ir_model_data bridge
                            WHERE bridge.module = %s AND bridge.name = core.name)
        RETURNING core.name
        """,
        (BRIDGE, CORE, MOVED, BRIDGE),
    )
    moved = sorted(row[0] for row in cr.fetchall())
    if moved:
        cr.execute(
            """
            INSERT INTO ir_config_parameter (key, value, create_uid, write_uid,
                                             create_date, write_date)
            VALUES (%s, to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'), 1, 1,
                    now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC')
            ON CONFLICT (key) DO NOTHING
            """,
            (MIGRATED_KEY,),
        )
    return moved


def _pre_init_take_over(env):
    """Avant que le pont ne charge ses données, il reprend les identifiants restés au cœur.

    Deux cas : le pont installé AVANT la montée du cœur en 18.0.3.3.0 (Apps, `-i` seul),
    dont la pré-migration n'a donc pas encore tourné ; et la réinstallation du pont, après
    que sa désinstallation a rendu les identifiants au cœur (`_uninstall_give_back`).
    Sans lui, `_load_bridge_data` créerait cinq doublons et les anciennes fiches
    resteraient au cœur pour toujours (`noupdate`)."""
    moved = _take_over_from_core(env.cr)
    if moved:
        env['ir.model.data'].invalidate_model()
        env.registry.clear_cache()
    _logger.info("Fox Quest : %d identifiant(s) repris du cœur : %s",
                 len(moved), ', '.join(moved) or '-')


def _uninstall_give_back(env):
    """À la désinstallation, le pont rend ses cinq identifiants au cœur.

    Odoo appelle ce crochet AVANT de supprimer les données du module
    (`loading.py`, étape 5 : `uninstall_hook`, puis `module_uninstall`) : rendus au cœur,
    règle, badges et défi ne sont pas supprimés, et avec eux ni les badges obtenus (qui
    partiraient en cascade), ni les lignes de défi. Une ligne déjà au cœur gagne (jamais
    deux lignes pour un même nom). `noupdate = true` : une montée du cœur ne les retire
    pas. À la réinstallation, `_pre_init_take_over` les reprend."""
    cr = env.cr
    cr.execute(
        """
        UPDATE ir_model_data bridge
           SET module = %s, noupdate = true
         WHERE bridge.module = %s
           AND bridge.name IN %s
           AND NOT EXISTS (SELECT 1 FROM ir_model_data core
                            WHERE core.module = %s AND core.name = bridge.name)
        RETURNING bridge.name
        """,
        (CORE, BRIDGE, MOVED, CORE),
    )
    given = sorted(row[0] for row in cr.fetchall())
    env['ir.model.data'].invalidate_model()
    env.registry.clear_cache()
    _logger.info("Fox Quest : %d identifiant(s) rendu(s) au cœur : %s",
                 len(given), ', '.join(given) or '-')


def _load_bridge_data(env):
    """Crée ce qui manque, laisse ce qui existe : le mode update respecte `noupdate`."""
    for filename in DATA_FILES:
        convert_file(env, 'bf_gamification_helpdesk', filename, {},
                     mode='update', noupdate=True, kind='data')


def _backfill_hours(env):
    """Les heures à rattraper, et retire le marqueur du déménagement.

    Sans marqueur (base neuve) : 96 h, comme Fox Quest à son installation. Avec marqueur :
    seulement depuis le déménagement, car avant, le cœur créditait chaque ticket résolu en
    direct ; un rattrapage plus large paierait ceux qu'il avait laissés de côté exprès (Fox
    Quest éteint ce jour-là, par exemple). Plafonné à 96 h. Lu par une recherche et non par
    `get_param` : la pré-migration l'écrit en SQL, hors du cache."""
    param = env['ir.config_parameter'].sudo().search([('key', '=', MIGRATED_KEY)], limit=1)
    if not param:
        return BACKFILL_HOURS
    marker = param.value
    param.unlink()
    try:
        moved_at = datetime.strptime((marker or '').strip(), MIGRATED_FORMAT)
    except ValueError:
        _logger.warning("Fox Quest : marqueur %s illisible (%r), aucun ticket rattrapé.",
                        MIGRATED_KEY, marker)
        return 0
    elapsed = (fields.Datetime.now() - moved_at).total_seconds() / 3600.0
    return min(BACKFILL_HOURS, max(0.0, elapsed))


def _post_init_backfill(env):
    """Charge règle, badges et défi, puis rattrape les tickets résolus (et rien d'autre :
    le cœur a rattrapé ses propres sources à sa propre installation)."""
    _load_bridge_data(env)
    hours = _backfill_hours(env)
    if hours > 0:
        env['bf.gamification.profile']._backfill_recent_xp(hours=hours, extensions_only=True)
