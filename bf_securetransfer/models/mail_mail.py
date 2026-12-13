"""Post-send hook: stop the share link from living on in the chatter.

``mail.template.send_mail`` stores the rendered body on the record (mail.mail
_inherits mail.message), so the transfer's own chatter kept a readable copy of
the tokenized link — bypassing both the manager-only ``token`` field and the
journaled reveal wizard. The body has to hold the real link until the queue has
actually sent it; the moment it has, we blot the token out.

Scoped to secure.transfer mails: every other model's mail is untouched.

Le courriel qui porte le lien complet d'un message à
connaissance nulle est stocké SANS la clé. Elle n'est ajoutée qu'au moment de
partir, dans ce qui va au serveur de courriel, depuis le contexte de
``secure.transfer._zk_deliver`` ; sans elle, le courriel ne part pas.
"""
from odoo import _, fields, models
from odoo.exceptions import UserError

from . import zk


class MailMail(models.Model):
    _inherit = "mail.mail"

    st_zk_transfer_id = fields.Many2one(
        "secure.transfer",
        string="Encrypted message (full link)",
        readonly=True,
        index="btree_not_null",
        ondelete="cascade",
        help="This email carries the full link of a message encrypted in the "
             "browser. Its key is added only as the email leaves, and is "
             "never stored: without it, the email does not leave.",
    )

    def _prepare_outgoing_list(self, mail_server=False, recipients_follower_status=None):
        """Ajouter la clé aux liens du message chiffré, dans ce qui part seulement.

        🔴 Échec fermé : sans clé (le cron de la file, un « Réessayer » à la
        main, un processus qui a perdu sa mémoire) ou sans lien à compléter, le
        courriel lève et ne part pas. Un lien sans sa clé n'ouvre rien, et un
        courriel qui l'aurait perdue en route ne doit pas faire croire le
        contraire."""
        res = super()._prepare_outgoing_list(
            mail_server=mail_server,
            recipients_follower_status=recipients_follower_status,
        )
        transfer = self.st_zk_transfer_id
        if not transfer:
            return res
        key = (self.env.context.get("st_zk_keys") or {}).get(self.id)
        if not zk.valid_key(key):
            raise UserError(_(
                "This email carries the link of a message encrypted in the "
                "browser, and its key is gone: it cannot leave."))
        token = transfer.sudo().token
        for email in res:
            body, count = zk.add_key_to_links(email.get("body"), token, key)
            if not count:
                raise UserError(_(
                    "This email should carry the link of an encrypted "
                    "message, but the link is not in it: it does not leave."))
            email["body"] = body
            email["body_alternative"] = zk.add_key_to_links(
                email.get("body_alternative"), token, key)[0]
        return res

    def _postprocess_sent_message(self, success_pids, failure_reason=False,
                                  failure_type=None):
        res = super()._postprocess_sent_message(
            success_pids, failure_reason=failure_reason,
            failure_type=failure_type,
        )
        # super() unlinks the auto_delete mails, so re-check existence before
        # reading anything back.
        sent = self.exists().filtered(
            lambda m: m.model == "secure.transfer" and m.res_id
            and m.state == "sent"
        )
        if sent:
            self.env["secure.transfer"].sudo().browse(
                sorted(set(sent.mapped("res_id")))
            ).exists()._redact_chatter_links()
        return res
