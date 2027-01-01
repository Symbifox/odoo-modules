"""« Suivi » : le drapeau IMAP ``\\Flagged``, dans les deux sens.

C'est l'étoile de Gmail et le « Suivi » de Thunderbird : un seul drapeau au
serveur, que tous les clients de la boîte lisent. Une ligne ``bf.email`` le
recopie dans ``is_flagged``, et le geste de la boîte le renvoie au serveur.

Serveur vers Odoo :

* l'INBOX, toutes les cinq minutes, par le miroir (`_imap_mirror_account`) :
  un ``UID SEARCH FLAGGED`` dans la connexion qu'il tient déjà ;
* chaque dossier relu, aux six heures, par la réconciliation
  (`_bf_suivi_dossier`) : un ``SEARCH FLAGGED`` par dossier, puis le
  Message-ID des seuls messages étoilés. Tout l'historique, pas seulement
  les trente jours que la réconciliation relit pour la capture.

Odoo vers le serveur : le geste pose ``is_flagged`` tout de suite et
``imap_flag_pending``, puis un cron déclenché à l'instant fait le ``STORE``
quelques secondes plus tard. Même forme que « Traité » : une écriture
IMAP coûte une à deux secondes, et le clic n'a pas à les attendre.

🔴 Tant qu'une écriture attend, la lecture du serveur ne touche pas la ligne :
elle y lirait l'ancien état et défairait le clic. Le miroir et la
réconciliation écartent donc ``imap_flag_pending``.

⚠️ Un message rangé ailleurs que dans l'INBOX ne garde pas l'UID de la ligne :
`_imap_writeback_move` recopie l'UID d'INBOX avec le dossier de destination.
L'UID n'est donc qu'un raccourci, vérifié par Message-ID avant usage, et la
recherche par en-tête prend le relais. ``COPY`` garde les drapeaux (RFC 3501,
§6.4.7) : une étoile posée avant le rangement suit le message.
"""
import imaplib
import logging

import psycopg2
from collections import defaultdict
from datetime import timedelta

from odoo import api, fields, models

from . import bf_email_imap

_logger = logging.getLogger(__name__)

FLAG_BATCH = 500
# Un message introuvable juste après le clic est peut-être en train d'être
# rangé (« Traité » dans la même seconde : COPY puis EXPUNGE, la ligne prend
# son dossier neuf APRÈS). On lui laisse le passage suivant avant d'abandonner.
FLAG_GRACE = timedelta(minutes=20)


def dossier_connu(rec):
    """Le dossier de la ligne est-il celui où le message se trouve ?

    Un message sorti de l'INBOX par un autre client (téléphone, webmail)
    garde ``imap_folder = INBOX`` avec ``imap_in_inbox = False`` : on ne sait
    plus où il est. Rangé par Odoo, il porte son dossier de destination.
    """
    dossier = rec.imap_folder or "INBOX"
    return dossier.upper() != "INBOX" or bool(rec.imap_in_inbox)


class BfEmailSuivi(models.Model):
    _inherit = "bf.email"

    is_flagged = fields.Boolean(
        string="Starred", copy=False,
        help="The server's \\Flagged mark: Gmail's star, Thunderbird's "
             "\"Starred\". Kept in step with the mailbox both ways.")
    imap_flag_pending = fields.Boolean(
        string="Star change pending", index=True, copy=False, readonly=True,
        help="Starred or unstarred here: the change goes to the mail server "
             "within seconds.")

    # ------------------------------------------------------------------
    # Gestes
    # ------------------------------------------------------------------
    def action_flag(self):
        self._bf_poser_suivi(True)

    def action_unflag(self):
        self._bf_poser_suivi(False)

    def _bf_poser_suivi(self, valeur):
        """Pose l'étoile ici, et prépare sa recopie au serveur.

        Seule une ligne qui a un message au serveur (compte et Message-ID),
        dans un dossier connu, attend une écriture : une ligne née dans Odoo,
        ou sortie de l'INBOX par un autre client, garde son étoile pour elle.
        """
        a_changer = self.filtered(lambda r: bool(r.is_flagged) != valeur)
        if not a_changer:
            return False
        serveur = a_changer.filtered(
            lambda r: r._bf_compte_du_proprietaire() and r.message_id_header
            and dossier_connu(r))
        (a_changer - serveur).write({"is_flagged": valeur})
        if serveur:
            serveur.write({"is_flagged": valeur, "imap_flag_pending": True})
            self.env.ref(
                "bf_email_management.ir_cron_bf_email_flag_writeback"
            ).sudo()._trigger()
        return False

    # ------------------------------------------------------------------
    # Odoo vers le serveur
    # ------------------------------------------------------------------
    @api.model
    def _cron_imap_flag_writeback(self):
        """Recopie au serveur les étoiles posées ou retirées dans Odoo.

        La valeur écrite est celle de la ligne lue par le passage, jamais
        celle du clic : un second clic pendant le passage repose l'attente et
        sera écrit au passage suivant.

        Un compte injoignable, ou une connexion perdue en route, garde ses
        lignes en attente : le passage suivant réessaie. Un message
        introuvable (après ``FLAG_GRACE``), ou un ``STORE`` refusé, fait tomber
        l'attente : rejouer ne trouverait pas mieux, et la lecture du serveur
        reprend la main sur la ligne.

        Aucun verrou n'est tenu pendant l'IMAP : l'attente tombe par un
        ``UPDATE`` conditionnel (`_bf_suivi_lacher`). Une ligne recliquée
        pendant le passage le fait échouer en sérialisation et reste en
        attente, pour le passage que son clic a déclenché.
        """
        debut = fields.Datetime.now()
        Rows = self.sudo().with_context(active_test=False)
        self.env.flush_all()
        # Compte par compte, un lot chacun : un compte injoignable garde ses
        # lignes sans priver les autres de leur passage.
        self.env.cr.execute(
            "SELECT DISTINCT account_id FROM bf_email WHERE imap_flag_pending")
        comptes = [r[0] for r in self.env.cr.fetchall()]
        if not comptes:
            return 0
        if None in comptes:
            Rows.search([("imap_flag_pending", "=", True),
                         ("account_id", "=", False)]).write(
                {"imap_flag_pending": False})
        Account = self.env["bf.email.account"].sudo().with_context(
            active_test=False)
        ecrites = 0
        for compte in Account.browse([c for c in comptes if c]).exists():
            lignes = Rows.search([("imap_flag_pending", "=", True),
                                  ("account_id", "=", compte.id)],
                                 limit=FLAG_BATCH, order="id")
            # Jamais dans la boîte d'un autre que le propriétaire
            # de la ligne ; une ligne confiée lâche son attente.
            a_ecrire = lignes.filtered(
                lambda r: compte.active and r.message_id_header
                and dossier_connu(r) and r.user_id == compte.user_id)
            for rec in lignes - a_ecrire:
                self._bf_suivi_lacher(rec)
            if not a_ecrire:
                continue
            try:
                conn = compte._ouvrir_imap()
            except Exception as exc:  # noqa: BLE001 - injoignable : on réessaie
                _logger.warning(
                    "bf.email étoile (%s) : %s ; %s ligne(s) gardées en attente",
                    compte.display_name, exc, len(a_ecrire))
                continue
            try:
                ecrites += self._bf_ecrire_suivi(conn, compte, a_ecrire)
            except Exception:  # noqa: BLE001 - connexion perdue en route
                _logger.warning("bf.email étoile (%s) : passage interrompu, "
                                "le reste attend le suivant",
                                compte.display_name, exc_info=True)
            finally:
                try:
                    conn.logout()
                except Exception:  # noqa: BLE001
                    pass
        self._bf_suivi_rearm(debut)
        return ecrites

    def _bf_suivi_lacher(self, rec, valeur=None):
        """Fait tomber l'attente de ``rec``, si personne ne l'a changée depuis.

        ``valeur`` : l'étoile qu'on vient d'écrire au serveur. Une ligne dont
        l'étoile a changé entre-temps (nouveau clic) garde son attente.
        """
        sql = "UPDATE bf_email SET imap_flag_pending = false WHERE id = %s"
        params = [rec.id]
        if valeur is not None:
            sql += " AND coalesce(is_flagged, false) = %s"
            params.append(bool(valeur))
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute(sql, params)
        except psycopg2.Error:
            _logger.info("bf.email étoile : #%s recliquée pendant le passage, "
                         "gardée en attente", rec.id)
        rec.invalidate_recordset(["imap_flag_pending"])

    def _bf_ecrire_suivi(self, conn, compte, lignes):
        """``STORE ±FLAGS (\\Flagged)`` pour chaque ligne, dossier par dossier.

        Rend le nombre de messages écrits. L'attente tombe sur chaque ligne
        traitée, écrite ou non. Avant de conclure « introuvable », un ``NOOP``
        sans filet : les outils IMAP avalent une connexion morte (``abort``)
        et la feraient passer pour un message absent ; le ``NOOP`` la fait
        remonter, et ce qui n'a pas été vu reste en attente.
        """
        par_dossier = defaultdict(list)
        for rec in lignes:
            par_dossier[rec.imap_folder or "INBOX"].append(rec)
        ecrites = 0
        for dossier, recs in par_dossier.items():
            if not bf_email_imap.select_folder(conn, dossier, readonly=False):
                conn.noop()
                _logger.info(
                    "bf.email étoile (%s) : dossier %r introuvable, %s ligne(s) "
                    "laissées à la lecture du serveur",
                    compte.display_name, dossier, len(recs))
                for rec in recs:
                    self._bf_suivi_lacher(rec)
                continue
            for rec in recs:
                uid = None
                if rec.imap_uid:
                    if bf_email_imap.uid_carries_message_id(
                            conn, rec.imap_uid, rec.message_id_header):
                        uid = rec.imap_uid
                if not uid:
                    uid = self._imap_find_uid(conn, rec.message_id_header)
                valeur = bool(rec.is_flagged)
                if not uid:
                    conn.noop()
                    if rec.write_date and rec.write_date > (
                            fields.Datetime.now() - FLAG_GRACE):
                        _logger.info(
                            "bf.email étoile : #%s pas encore dans %r (%s), "
                            "réessai au passage suivant",
                            rec.id, dossier, compte.display_name)
                        continue
                    _logger.info(
                        "bf.email étoile : #%s introuvable dans %r (%s)",
                        rec.id, dossier, compte.display_name)
                elif bf_email_imap.store_flagged(conn, uid, valeur):
                    ecrites += 1
                else:
                    _logger.warning(
                        "bf.email étoile : STORE refusé pour #%s (UID %s, %r)",
                        rec.id, uid, dossier)
                self._bf_suivi_lacher(rec, valeur)
        return ecrites

    @api.model
    def _bf_suivi_rearm(self, debut):
        """Relance si un clic est arrivé PENDANT ce passage.

        Même raison que `_writeback_pending_rearm` : un déclencheur posé dans
        la seconde du passage serait effacé à sa fin. Un compte injoignable
        attend, lui, le passage régulier : relancer chaque seconde un serveur
        qui refuse ne ferait que du bruit : seul compte ce qui a été posé
        depuis le DÉBUT de ce passage.
        """
        try:
            with self.env.registry.cursor() as cr:
                cr.execute(
                    "SELECT 1 FROM bf_email WHERE imap_flag_pending "
                    "AND write_date >= %s LIMIT 1", (debut,))
                reste = bool(cr.fetchone())
        except Exception:  # noqa: BLE001 - au pire, le passage régulier
            reste = False
        if reste:
            self.env.ref(
                "bf_email_management.ir_cron_bf_email_flag_writeback"
            )._trigger(fields.Datetime.now() + timedelta(seconds=1))

    # ------------------------------------------------------------------
    # Serveur vers Odoo
    # ------------------------------------------------------------------
    def _bf_suivi_depuis_serveur(self, flagged_by_key, key):
        """Aligne ``is_flagged`` des lignes ``self`` sur l'état du serveur.

        ``flagged_by_key`` : ``{clé: bool}`` lu au serveur, ``key`` : la clé
        d'une ligne (UID pour le miroir, Message-ID pour la réconciliation).
        Une ligne absente de la lecture, ou dont une écriture attend, n'est
        pas touchée.

        Dans son propre point de sauvegarde : une ligne étoilée au même
        instant échoue en sérialisation, et cet échec ne doit défaire ni le
        reste du miroir ni la réconciliation. Rend le nombre de lignes
        changées.
        """
        poser, retirer = self.browse(), self.browse()
        for rec in self.with_context(prefetch_fields=False):
            if rec.imap_flag_pending:
                continue
            k = key(rec)
            if k not in flagged_by_key:
                continue
            if flagged_by_key[k] and not rec.is_flagged:
                poser |= rec
            elif not flagged_by_key[k] and rec.is_flagged:
                retirer |= rec
        if not (poser or retirer):
            return 0
        try:
            with self.env.cr.savepoint():
                poser.write({"is_flagged": True})
                retirer.write({"is_flagged": False})
                (poser | retirer).flush_recordset(["is_flagged"])
        except Exception:  # noqa: BLE001 - le passage suivant relira
            _logger.info("bf.email étoile : lecture du serveur reportée "
                         "(ligne modifiée en même temps)", exc_info=True)
            (poser | retirer).invalidate_recordset(["is_flagged"])
            return 0
        return len(poser) + len(retirer)

    def _bf_suivi_dossier(self, conn, account, folder):
        """Aligne l'étoile des lignes de ``folder`` (dossier SÉLECTIONNÉ).

        Appelé par la réconciliation pour chaque dossier qu'elle relit. Le
        serveur dit quels messages du dossier sont étoilés ; on lit le
        Message-ID de ceux-là seulement, puis :

        * une ligne de ce compte et de ce dossier dont le Message-ID est
          étoilé reçoit l'étoile ;
        * une ligne étoilée de ce compte et de ce dossier dont le Message-ID
          ne l'est plus la perd. Seulement quand TOUS les messages étoilés
          ont été lus : un en-tête illisible laisserait croire qu'une étoile
          a disparu.

        Une ligne rangée ailleurs que là où elle croit être n'est pas
        touchée : c'est le dossier de la ligne qui décide. Pour l'INBOX, une
        ligne SORTIE (``imap_in_inbox`` faux, dossier resté « INBOX ») n'y est
        plus : on ne sait pas où elle est, rien ne la décide. Rend le nombre
        de lignes changées.
        """
        try:
            etoiles = bf_email_imap.search_flagged_uids(conn)
            if etoiles is None:
                return 0
            uids = sorted(etoiles, key=int)
            mids, lus = set(), 0
            for i in range(0, len(uids), 200):
                lot = bf_email_imap.fetch_headers_bulk_flags(conn, uids[i:i + 200])
                for msg, _flags in lot.values():
                    lus += 1
                    mid = str(msg.get("Message-ID", "")).strip()
                    if mid:
                        mids.add(mid)
        except (imaplib.IMAP4.error, OSError):
            _logger.info("bf.email étoile (%s) : %r illisible",
                         account.display_name, folder, exc_info=True)
            return 0
        Rows = self.sudo().with_context(active_test=False, prefetch_fields=False)
        base = [
            ("account_id", "=", account.id),
            # Une ligne confiée (« Confier à ») garde ce compte mais se
            # traite dans Odoo : l'étoile du titulaire ne la décide pas.
            ("user_id", "=", account.user_id.id),
            ("imap_folder", "=", folder),
            ("imap_flag_pending", "!=", True),
            # `not in` de l'ORM garde les NULL : une ligne sans Message-ID
            # n'a pas de message au serveur, rien ne doit la décider.
            ("message_id_header", "!=", False),
        ]
        if folder.upper() == "INBOX":
            base.append(("imap_in_inbox", "=", True))
        a_poser = Rows.browse()
        if mids:
            a_poser = Rows.search(base + [
                ("is_flagged", "!=", True),
                ("message_id_header", "in", list(mids)),
            ])
        a_retirer = Rows.browse()
        if lus == len(uids):
            a_retirer = Rows.search(base + [("is_flagged", "=", True)] + (
                [("message_id_header", "not in", list(mids))] if mids else []))
        etat = {mid: True for mid in mids}
        etat.update({r.message_id_header: False for r in a_retirer})
        return (a_poser | a_retirer)._bf_suivi_depuis_serveur(
            etat, lambda r: r.message_id_header)
