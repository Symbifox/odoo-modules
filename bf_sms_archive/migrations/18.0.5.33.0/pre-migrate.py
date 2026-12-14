"""La société sur les SMS.

Avant le chargement du module, les colonnes ``company_id`` sont créées et
remplies ICI, en SQL : l'ORM recalcule un à un tout champ calculé stocké dont il
crée lui-même la colonne (un par message, des milliers). Il pose ensuite la clé
étrangère, l'index et, pour la ligne, le NOT NULL.

1. ligne : la société principale de son propriétaire (si elle n'en a pas) ;
2. fil : celle de sa ligne d'origine ; vide sans ligne (archive importée) ;
3. message : celle de SA ligne seulement ; vide sans ligne (archive importée,
   même dans un fil ouvert sur une ligne) ;
4. pièce MMS et rattachement : celle de leur message (vide pour un appel).

Générique : aucun cas propre à une base ici ; une
ligne à rendre à une autre société se change à la pose, ou par un gestionnaire
(le changement se propage par l'ORM). Rejouable : une ligne qui a déjà une
société la garde, le reste ne réécrit que ce qui diffère. Le journal ne porte
que des comptes.
"""

import logging

_logger = logging.getLogger(__name__)

TABLES = (
    "sms_archive_line",
    "sms_archive_thread",
    "sms_archive_message",
    "sms_archive_mms_part",
    "sms_archive_link",
)


def _existe(cr, table):
    cr.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
    return cr.fetchone()[0]


def migrate(cr, version):
    presentes = [t for t in TABLES if _existe(cr, t)]
    for table in presentes:
        # Identifiant de table tiré de TABLES, jamais d'une donnée.
        cr.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS company_id integer")
    comptes = {}
    if "sms_archive_line" in presentes:
        cr.execute("""
            UPDATE sms_archive_line l
               SET company_id = u.company_id
              FROM res_users u
             WHERE u.id = l.owner_id
               AND l.company_id IS NULL
        """)
        comptes["lignes"] = cr.rowcount
    if "sms_archive_thread" in presentes:
        cr.execute("""
            UPDATE sms_archive_thread t
               SET company_id = l.company_id
              FROM sms_archive_line l
             WHERE l.id = t.line_id
               AND t.company_id IS DISTINCT FROM l.company_id
        """)
        comptes["fils"] = cr.rowcount
        cr.execute("""
            UPDATE sms_archive_thread
               SET company_id = NULL
             WHERE line_id IS NULL
               AND company_id IS NOT NULL
        """)
        comptes["fils"] += cr.rowcount
    if "sms_archive_message" in presentes:
        cr.execute("""
            UPDATE sms_archive_message m
               SET company_id = l.company_id
              FROM sms_archive_line l
             WHERE l.id = m.line_id
               AND m.company_id IS DISTINCT FROM l.company_id
        """)
        comptes["messages"] = cr.rowcount
        cr.execute("""
            UPDATE sms_archive_message
               SET company_id = NULL
             WHERE line_id IS NULL
               AND company_id IS NOT NULL
        """)
        comptes["messages"] += cr.rowcount
        for table, nom in (("sms_archive_mms_part", "pieces"), ("sms_archive_link", "rattachements")):
            if table not in presentes:
                continue
            cr.execute(f"""
                UPDATE {table} p
                   SET company_id = m.company_id
                  FROM sms_archive_message m
                 WHERE m.id = p.message_id
                   AND p.company_id IS DISTINCT FROM m.company_id
            """)
            comptes[nom] = cr.rowcount
    _logger.info(
        "bf_sms_archive 18.0.5.33.0 : société posée (%s)",
        ", ".join(f"{n} {nom}" for nom, n in comptes.items()) or "rien à faire")
