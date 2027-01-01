"""Registre des Message-ID de l'INBOX, par compte.

Le miroir (``bf.email._imap_mirror_account``) relisait à chaque passe les
en-têtes de TOUS les UID de l'INBOX qu'aucune ligne ne revendique. Une boîte
qu'on n'archive jamais en compte des dizaines de milliers, et plus de trois
minutes par passe toutes les cinq minutes,
sur l'unique fil de cron qui vide aussi la file d'envoi.

Un UID ne change pas de message tant que l'``UIDVALIDITY`` de la boîte tient
(RFC 3501, §2.3.1.1). On note donc une fois pour toutes le Message-ID de chaque
UID lu, et la passe suivante le résout en base au lieu de le redemander au
serveur. Seuls les UID neufs sont lus.

C'est le Message-ID qu'on garde, pas un simple « déjà vu » : une ligne qui naît
APRÈS la lecture de son UID (passerelle ou chatter en retard sur l'IMAP) se
rattache à la passe suivante par jointure, comme si l'en-tête avait été relu.

Le registre ne sert qu'au miroir et ne décide de rien : on peut le vider sans
rien perdre, la passe suivante le reconstruit en relisant les en-têtes. C'est
pourquoi toute écriture qui échoue ici est avalée : le pire cas redevient
« relire comme avant », jamais « plus de miroir ».

Vie privée : la table porte le Message-ID de courriels jamais ingérés. Aucun
groupe ne la lit par l'ORM (tout passe par SQL sous le cron), elle se vide quand
le compte est désactivé, change de boîte ou disparaît, et un UID sorti de
l'INBOX la quitte à la passe suivante.
"""

import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

# Les UID IMAP sont des entiers non signés de 32 bits ; la colonne est un int4.
# Un UID au-delà n'est pas inscrit : il est relu à chaque passe, comme avant.
UID_MAX = 2 ** 31 - 1
# Bien en deçà de ce qu'accepte PostgreSQL ; un Message-ID normal tient en 100.
MESSAGE_ID_MAX = 1000


def inscriptible(uid, message_id):
    """Vrai si la paire peut entrer au registre sans faire lever l'INSERT."""
    try:
        if not 0 < int(uid) <= UID_MAX:
            return False
    except (TypeError, ValueError):
        return False
    message_id = message_id or ""
    return len(message_id) <= MESSAGE_ID_MAX and "\x00" not in message_id


class BfEmailImapIndex(models.Model):
    _name = "bf.email.imap.index"
    _description = "Message-ID of each INBOX UID, read once per account"
    _log_access = False

    account_id = fields.Many2one(
        "bf.email.account", string="Account", required=True,
        ondelete="cascade")
    uidvalidity = fields.Char(string="UIDVALIDITY", required=True)
    uid = fields.Integer(string="IMAP UID", required=True)
    # Vide quand le message n'en porte pas : il ne se rattache à rien, mais
    # il n'est plus redemandé au serveur à chaque passe. Pas d'index : on ne
    # le cherche jamais seul, toujours par (compte, UIDVALIDITY, UID).
    message_id = fields.Char(string="Message-ID")

    _sql_constraints = [
        ("account_uid_uniq", "unique(account_id, uidvalidity, uid)",
         "One entry per UID of a mailbox."),
    ]

    # ------------------------------------------------------------------
    # Tout passe par SQL : la table compte des dizaines de milliers de
    # lignes par boîte, et rien d'autre que le miroir ne la lit. Le cache
    # de l'ORM n'en porte jamais rien.
    # ------------------------------------------------------------------

    @staticmethod
    def _bf_entiers(uids):
        return [int(u) for u in uids if str(u).isdigit() and int(u) <= UID_MAX]

    @api.model
    def _bf_connus(self, account, uidvalidity, uids):
        """Les UID (texte) déjà inscrits pour cette boîte."""
        entiers = self._bf_entiers(uids)
        if not entiers:
            return set()
        self.env.cr.execute(
            """SELECT uid FROM bf_email_imap_index
                WHERE account_id = %s AND uidvalidity = %s
                  AND uid = ANY(%s)""",
            (account.id, uidvalidity, entiers),
        )
        return {str(row[0]) for row in self.env.cr.fetchall()}

    @api.model
    def _bf_connus_avec_ligne(self, account, uidvalidity, uids, user_id):
        """``{uid (texte): Message-ID}`` des UID inscrits dont le Message-ID a
        une ligne chez ``user_id`` — d'ordinaire presque aucun. La jointure se
        fait en base : les Message-ID ne font pas l'aller-retour."""
        entiers = self._bf_entiers(uids)
        if not entiers:
            return {}
        self.env.cr.execute(
            """SELECT i.uid, i.message_id
                 FROM bf_email_imap_index i
                WHERE i.account_id = %s AND i.uidvalidity = %s
                  AND i.uid = ANY(%s)
                  AND i.message_id IS NOT NULL
                  AND EXISTS (SELECT 1 FROM bf_email e
                               WHERE e.user_id = %s
                                 AND e.message_id_header = i.message_id)""",
            (account.id, uidvalidity, entiers, user_id),
        )
        return {str(uid): mid for uid, mid in self.env.cr.fetchall()}

    @api.model
    def _bf_inscrire(self, account, uidvalidity, pairs):
        """Inscrire ``{uid: message_id}`` ; un UID déjà inscrit est laissé.

        Ne lève jamais. Rend le nombre de paires proposées à l'INSERT.
        """
        rows = [(account.id, uidvalidity, int(uid), mid or None)
                for uid, mid in pairs.items() if inscriptible(uid, mid)]
        if not rows:
            return 0
        try:
            with self.env.cr.savepoint():
                for start in range(0, len(rows), 1000):
                    chunk = rows[start:start + 1000]
                    self.env.cr.execute(
                        "INSERT INTO bf_email_imap_index "
                        "(account_id, uidvalidity, uid, message_id) "
                        "SELECT * FROM unnest(%s::int[], %s::varchar[], "
                        "%s::int[], %s::varchar[]) "
                        "ON CONFLICT (account_id, uidvalidity, uid) DO NOTHING",
                        ([r[0] for r in chunk], [r[1] for r in chunk],
                         [r[2] for r in chunk], [r[3] for r in chunk]),
                    )
        except Exception:
            _logger.warning(
                "bf.email IMAP mirror (%s) : registre non écrit, ces en-têtes "
                "seront relus", account.display_name, exc_info=True)
            return 0
        return len(rows)

    @api.model
    def _bf_elaguer(self, account, uidvalidity, live_uids):
        """Retirer ce qui a quitté l'INBOX, et tout d'une autre UIDVALIDITY.

        Ne lève jamais. Rend le nombre de lignes retirées.
        """
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute(
                    """DELETE FROM bf_email_imap_index
                        WHERE account_id = %s
                          AND (uidvalidity <> %s OR NOT (uid = ANY(%s)))""",
                    (account.id, uidvalidity, self._bf_entiers(live_uids)),
                )
                return self.env.cr.rowcount
        except Exception:
            _logger.warning(
                "bf.email IMAP mirror (%s) : registre non élagué",
                account.display_name, exc_info=True)
            return 0

    @api.model
    def _bf_purger(self, accounts):
        """Vider le registre de ces comptes (désactivés, ou autre boîte)."""
        if not accounts:
            return
        self.env.cr.execute(
            "DELETE FROM bf_email_imap_index WHERE account_id = ANY(%s)",
            (list(accounts.ids),),
        )

    @api.model
    def _bf_purger_inactifs(self):
        """Le registre d'un compte désactivé sans passer par ``write`` (SQL,
        import) : le cron du miroir le ramasse."""
        self.env.cr.execute(
            """DELETE FROM bf_email_imap_index i
                USING bf_email_account a
                WHERE a.id = i.account_id AND NOT a.active""")
        return self.env.cr.rowcount
