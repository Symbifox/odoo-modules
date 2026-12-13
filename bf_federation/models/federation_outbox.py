import json
import logging
from datetime import timedelta

import psycopg2

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import transport

_logger = logging.getLogger(__name__)

BACKOFF_MINUTES = (1, 5, 15, 60, 240)
MAX_AGE_DAYS = 14          # on insiste deux semaines, puis on abandonne
KEEP_SENT_DAYS = 7         # les envois réussis, charge comprise, sont purgés après
#: Ce qui remplace la charge d'un envoi abandonné : la ligne reste, les octets partent.
PAYLOAD_RETIREE = '{"_retiree": true}'
# Les genres génériques, valables pour tout objet fédéré. Les genres propres à un
# modèle (`task.share`, `document.share`, …) s'ajoutent par `selection_add` depuis
# le module qui apporte le modèle : le socle n'a pas à les connaître.
KINDS = [
    ("ping", "Contact"), ("message.new", "Message"),
    ("link.archive", "Removal"), ("link.restore", "Delivery"), ("mirror.dropped", "Mirror "
                                                                                "removed"),
    ("task.share", "Sharing a task"), ("task.card", "Task card"),
    ("task.state", "State"), ("task.day", "Deadline day"),
]


class FederationOutbox(models.Model):
    _name = "federation.outbox"
    _description = "Federation outbox"
    _order = "id"

    peer_id = fields.Many2one("federation.peer", string="Peer", required=True, ondelete="cascade", index=True)
    link_id = fields.Many2one("federation.link", string="Link", ondelete="set null", index=True)
    kind = fields.Selection(KINDS, string="Kind", required=True)
    payload = fields.Text(string="Payload", required=True)
    state = fields.Selection([("pending", "To send"), ("sent", "Sent"), ("failed", "Abandoned")],
                             string="State", default="pending", required=True, index=True)
    attempts = fields.Integer(string="Attempts", default=0)
    next_attempt = fields.Datetime(string="Next attempt", default=fields.Datetime.now, index=True)
    sent_at = fields.Datetime(string="Sent on")
    last_error = fields.Text(string="Last error")
    response = fields.Text(string="Peer answer")
    sender_ref = fields.Char(string="Reference of the object here", compute="_compute_sender_ref")

    def _compute_sender_ref(self):
        for entry in self:
            try:
                entry.sender_ref = json.loads(entry.payload or "{}").get("_sender_ref") or ""
            except ValueError:
                entry.sender_ref = ""

    @api.model
    def _cron_send(self, limit=200):
        """Envoie ce qui est dû, dans l'ordre, une file par tâche : une entrée n'est traitée
        que si aucune entrée plus ancienne de la même tâche n'attend encore. Un pair qui ne
        répond pas au réseau est laissé de côté pour le reste de la passe."""
        due = self.search([("state", "=", "pending"), ("next_attempt", "<=", fields.Datetime.now()),
                           ("peer_id.state", "=", "active")], limit=limit, order="id")
        blocked_keys, blocked_peers, sent = set(), set(), 0
        for entry in due:
            key = (entry.peer_id.id, entry.sender_ref)
            if entry.peer_id.id in blocked_peers or key in blocked_keys:
                continue
            older = self.search_count([("peer_id", "=", entry.peer_id.id), ("state", "=", "pending"), ("id", "<", entry.id),
                                       ("payload", "like", '"_sender_ref": "%s"' % entry.sender_ref)]) if entry.sender_ref else 0
            if older:
                blocked_keys.add(key)
                continue
            ok, status = entry._deliver()
            if ok:
                sent += 1
            else:
                blocked_keys.add(key)
                if status == 0:
                    blocked_peers.add(entry.peer_id.id)
            if not self.env.registry.in_test_mode():
                self.env.cr.commit()  # chaque envoi est acquis ou rejoué seul
        return sent

    def _envelope(self):
        self.ensure_one()
        data = json.loads(self.payload or "{}")
        sender_ref = data.pop("_sender_ref", None)
        link = self.link_id
        return {
            "protocol": transport.PROTOCOL, "kind": self.kind,
            "sender_ref": sender_ref or (str(link.res_id) if link else None),
            "remote_ref": link.remote_ref if link else None,
            "data": data, "sent_at": fields.Datetime.now().isoformat(),
        }

    def _deliver(self):
        self.ensure_one()
        status, data = self.peer_id._post("/federation/v1/inbox", self._envelope())
        if status == 200 and data.get("ok"):
            self.write({"state": "sent", "sent_at": fields.Datetime.now(), "response": json.dumps(data, ensure_ascii=False)[:2000],
                        "last_error": False})
            self._clear_peer_error()
            link = self.link_id
            if link and self.kind.endswith(".share") and data.get("ref"):
                link.sudo().write({"remote_ref": str(data["ref"])[:64], "remote_url": self.env["federation.link"]._safe_url(data.get("url"))})
            if link and self.kind == "message.new" and data.get("ref"):
                ref = str(json.loads(self.payload).get("sender_message_ref"))
                link.message_ids.filtered(lambda m: m.direction == "out" and not m.remote_ref and str(m.local_message_id.id) == ref)\
                    .sudo().write({"remote_ref": str(data["ref"])[:64]})
            return True, status
        # Un lien que le pair ne connaît pas ne se rejouera jamais, SAUF si le partage lui-même
        # n'est pas encore passé : on attend alors que la file rattrape.
        share_pending = self.link_id and not self.link_id.remote_ref and self.kind != "task.share"
        definitive = status in (404, 409, 410, 422) and not share_pending
        attempts = self.attempts + 1
        vals = {"attempts": attempts, "last_error": (_("%s: %s") % (status, transport.clean_text(data.get("error")) or _("no "
                                                                                                                          "answer")))[:500]}
        too_old = self.create_date and self.create_date < fields.Datetime.now() - timedelta(days=MAX_AGE_DAYS)
        if definitive or too_old:
            vals["state"] = "failed"
        else:
            minutes = BACKOFF_MINUTES[min(attempts, len(BACKOFF_MINUTES)) - 1]
            vals["next_attempt"] = fields.Datetime.now() + timedelta(minutes=minutes)
        self.write(vals)
        self.peer_id.sudo().write({"last_error": vals["last_error"]})
        return False, status

    def _clear_peer_error(self):
        """Le pair répond : l'erreur affichée sur sa fiche est d'avant.

        Seul un test de contact l'effaçait, et la fiche montrait des semaines une panne
        finie. Un envoi abandonné depuis moins d'un jour la garde : c'est le seul signal
        visible d'une perte. ⚠️ Dans un point de sauvegarde, sans l'ORM : la ligne du pair
        peut être écrite au même moment par un test de contact, et une erreur de
        sérialisation ferait rejouer un envoi déjà parti.
        """
        self.ensure_one()
        peer = self.peer_id
        if not peer.last_error:
            return
        # ⚠️ Le ménage réécrit la charge des vieux envois abandonnés, et leur `write_date`.
        if self.sudo().search_count([("peer_id", "=", peer.id), ("state", "=", "failed"),
                                     ("payload", "!=", PAYLOAD_RETIREE),
                                     ("write_date", ">=", fields.Datetime.now() - timedelta(days=1))]):
            return
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute("UPDATE federation_peer SET last_error = NULL "
                                    "WHERE id = %s AND last_error IS NOT NULL", [peer.id],
                                    log_exceptions=False)
        except psycopg2.Error:
            _logger.info("federation: peer %s error not cleared (row busy)", peer.id)
            return
        peer.invalidate_recordset(["last_error"])

    def action_retry(self):
        vides = self.filtered(lambda e: e.payload == PAYLOAD_RETIREE)
        if vides:
            raise UserError(_("The payload of %s send(s) was removed "
                              "after they were abandoned: there is "
                              "nothing left to replay. Share the object "
                              "again.") % len(vides))
        self.filtered(lambda e: e.state != "sent").write({"state": "pending", "attempts": 0, "next_attempt": fields.Datetime.now()})


class FederationNonce(models.Model):
    _name = "federation.nonce"
    _description = "Nonce received (replay protection)"

    peer_id = fields.Many2one("federation.peer", string="Peer", required=True, ondelete="cascade", index=True)
    nonce = fields.Char(string="Nonce", required=True)
    received_at = fields.Datetime(string="Received on", default=fields.Datetime.now)

    _sql_constraints = [("peer_nonce_unique", "unique(peer_id, nonce)", "Message "
                                                                        "already "
                                                                        "received.")]

    @api.model
    def _cron_prune(self):
        """Ménage : nonces d'une semaine, envois réussis d'une semaine, et charges des abandons.

        🔴 Un envoi abandonné n'était JAMAIS purgé. Sa charge porte un message et,
        pour les genres qui en transportent, des fichiers en base64 : ils restaient
        indéfiniment dans une table que personne ne regarde, longtemps après que
        l'objet lui-même ait pu être retiré. La ligne reste, parce qu'elle est la
        trace que quelque chose n'est pas parti ; c'est la charge qui s'en va.
        """
        Outbox = self.env["federation.outbox"]
        self.search([("received_at", "<", fields.Datetime.now() - timedelta(days=7))]).unlink()
        Outbox.search([("state", "=", "sent"),
                       ("sent_at", "<", fields.Datetime.now() - timedelta(days=KEEP_SENT_DAYS))]).unlink()
        perimees = Outbox.search([
            ("state", "=", "failed"),
            ("create_date", "<", fields.Datetime.now() - timedelta(days=KEEP_SENT_DAYS)),
            ("payload", "!=", PAYLOAD_RETIREE)])
        if perimees:
            perimees.write({"payload": PAYLOAD_RETIREE})
