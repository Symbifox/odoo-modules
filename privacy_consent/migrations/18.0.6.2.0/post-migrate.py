"""18.0.6.2.0 : un consentement qui a déjà sa tâche d'expiration est réputé averti.

Sans cette reprise, le premier passage du travail planifié après la montée ne verrait aucune
trace d'avertissement et, la tâche une fois faite, la recréerait encore une fois. On retient donc
l'échéance pour laquelle LA tâche du travail planifié (sa note « Consentement expirant le
<date> », à la date courante) existe encore, ouverte ou archivée, ou a été faite : une tâche faite
est consignée au fil avec sa note. Une tâche « À faire » posée à la main ne compte pas : elle
n'a jamais retenu l'avis qu'un temps. Une tâche annulée ne laisse aucune trace. Rejouable.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("SELECT res_id FROM ir_model_data WHERE module = 'mail' AND name = 'mail_activity_data_todo'")
    ligne = cr.fetchone()
    if not ligne:
        return
    cr.execute("""
        UPDATE privacy_consent c
           SET expiry_warning_for = c.expires_at
         WHERE c.status = 'granted'
           AND c.expires_at IS NOT NULL
           AND c.expiry_warning_for IS DISTINCT FROM c.expires_at
           AND (EXISTS (SELECT 1 FROM mail_activity a
                         WHERE a.res_model = 'privacy.consent'
                           AND a.res_id = c.id
                           AND a.activity_type_id = %(todo)s
                           AND position(%(note)s || to_char(c.expires_at, 'YYYY-MM-DD') IN a.note::text) > 0)
                OR EXISTS (SELECT 1 FROM mail_message m
                            WHERE m.model = 'privacy.consent'
                              AND m.res_id = c.id
                              AND m.mail_activity_type_id = %(todo)s
                              AND position(%(note)s || to_char(c.expires_at, 'YYYY-MM-DD') IN m.body::text) > 0))
    """, {"todo": ligne[0], "note": "Consentement expirant le "})
    _logger.info("privacy_consent 18.0.6.2.0 : %s consentement(s) réputé(s) déjà averti(s)", cr.rowcount)
