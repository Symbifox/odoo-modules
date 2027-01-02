# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Filigranes des synchros planifiées, gardés HORS du cache de ``get_param``.

``ir.config_parameter.set_param`` appelle ``registry.clear_cache()`` : chaque
écriture signale le vidage de tous les caches à TOUS les workers, dont la page
suivante coûte alors une à deux secondes de plus (la synchro VOIP.ms aux 6 h,
son alerte de solde et la synchro Cloudflare suffisaient à refroidir tous
les workers). Même parade que pour les filigranes
Outreach : lecture et écriture en SQL paramétré, sans signal.

🔴 Conséquence à tenir : le cache de ``get_param`` d'un worker peut garder une
ANCIENNE valeur de ces clés. Tout lecteur passe donc par ``read_watermarks`` :
jamais par ``get_param`` ni par un champ ``config_parameter=`` de la page
Paramètres (son enregistrement réécrirait la valeur périmée à la source).
"""

# Champ en lecture seule de la page Paramètres → clé du filigrane.
SETTINGS_WATERMARKS = {
    "hosting_last_cloudflare_sync": "hosting.last_cloudflare_sync",
    "hosting_action1_last_sync": "hosting.action1_last_sync",
    "hosting_voipms_last_sync": "hosting.voipms_last_sync",
    "hosting_voipms_last_balance": "hosting.voipms_last_balance",
    "hosting_voipms_last_balance_date": "hosting.voipms_last_balance_date",
}


def read_watermarks(env, keys):
    """``{clé: valeur}`` lu en SQL ; une clé absente vaut ``False``."""
    keys = list(keys)
    env["ir.config_parameter"].flush_model(["key", "value"])
    env.cr.execute(
        "SELECT key, value FROM ir_config_parameter WHERE key = ANY(%s)", [keys]
    )
    found = dict(env.cr.fetchall())
    return {key: found.get(key, False) for key in keys}


def write_watermarks(env, values):
    """Écrit ``{clé: valeur}`` SANS vider le cache des autres processus.

    Une valeur inchangée n'est pas réécrite (``write_date`` ne bouge pas).
    """
    if not values:
        return
    env["ir.config_parameter"].flush_model(["key", "value"])
    # Point de sauvegarde : une erreur SQL ici (sérialisation, verrou) que
    # l'appelant avale ne doit pas laisser la transaction de la synchro avortée.
    # flush=False : le modèle est flushé plus haut, le corps n'est que du SQL.
    with env.cr.savepoint(flush=False):
        for key, value in values.items():
            env.cr.execute(
                """
                INSERT INTO ir_config_parameter
                       (key, value, create_uid, create_date, write_uid, write_date)
                VALUES (%(key)s, %(value)s, %(uid)s, now() AT TIME ZONE 'UTC',
                        %(uid)s, now() AT TIME ZONE 'UTC')
                ON CONFLICT (key) DO UPDATE
                   SET value = EXCLUDED.value,
                       write_uid = EXCLUDED.write_uid,
                       write_date = EXCLUDED.write_date
                 WHERE ir_config_parameter.value IS DISTINCT FROM EXCLUDED.value
                """,
                {"key": key, "value": value, "uid": env.uid},
            )
    # Les enregistrements déjà lus DANS cette transaction se relisent en base.
    env["ir.config_parameter"].invalidate_model(["value"])
