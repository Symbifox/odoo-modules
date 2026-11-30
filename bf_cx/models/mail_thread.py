"""Central solicitation guard on rating requests.

The core rating module defines rating_send_request() on mail.thread itself:
project task ratings (stage change + periodic cron) and any other module
using the standard mechanism all funnel through here. Hooking it makes the
anti-oversolicitation guard truly global - without it, enabling project
ratings could email the same client on top of an NPS wave the same day -
and stamps bf_cx_last_solicited so every channel sees every other channel.

Layout: the core posts every rating request under
`mail.mail_notification_light`, whatever the template says. A template that
names its own layout (the bf_cx bridges: `bf_onboarding_base.bf_mail_layout`,
their body being content only) is sent under that layout instead. A template
without one keeps the core's light layout, unchanged. The request stays a
note (followers are not mailed), but the layout is not told so (its preview
would read "Internal communication:" to the client), and it gets no record
header (access button, record name): see `_notify_by_email_render_layout`.
"""
import logging

from odoo import _, models

from .bf_cx_feedback import param_is_true

_logger = logging.getLogger(__name__)


class MailThread(models.AbstractModel):
    _inherit = "mail.thread"

    def rating_send_request(self, template, lang=False, force_send=True):
        partner = None
        try:
            partner = self._rating_get_partner()
        except Exception:  # noqa: BLE001 - models without partner semantics
            partner = None
        guarded = partner and param_is_true(
            self.env, "bf_cx.guard_rating_requests", default=True
        )
        if guarded:
            allowed, blocked = partner._bf_cx_split_solicitable()
            if blocked:
                self.message_post(
                    body=_(
                        "Rating request not sent to %s: solicitation "
                        "guard (account excluded from surveys, cadence, "
                        "do-not-contact list, blocked email or file in "
                        "collections)."
                    )
                    % partner.display_name
                )
                return None
        thread = self
        if template.email_layout_xmlid:
            # Read by message_post_with_source, for THIS template only, and
            # taken out of the context there before anything is posted.
            thread = self.with_context(bf_cx_rating_template=template.id)
        res = super(MailThread, thread).rating_send_request(
            template, lang=lang, force_send=force_send
        )
        # Stamp only AFTER a successful send: a template render error must
        # not freeze the contact for 30 days without any email going out.
        if guarded:
            partner._bf_cx_mark_solicited()
        return res

    def message_post_with_source(self, source_ref, render_values=None,
                                 message_type="notification",
                                 subtype_xmlid=False, subtype_id=False,
                                 **kwargs):
        """The call rating_send_request makes for a template that names its
        own layout: the core hard-codes the light layout, the template's is
        used instead.

        The context key set by rating_send_request is consumed here and
        never travels further. In its place, the post carries a mark naming
        the model, the records and the layout (`bf_cx_rating_post`):
        `_bf_cx_est_demande_d_evaluation` only recognises the rating request
        itself, not another message notified during the same post."""
        thread = self
        template_id = self.env.context.get("bf_cx_rating_template")
        if template_id:
            thread = self.with_context(bf_cx_rating_template=False)
            template, _view = self._get_source_from_ref(source_ref)
            if (template and template.id == template_id
                    and template.email_layout_xmlid
                    and kwargs.get("email_layout_xmlid") == "mail.mail_notification_light"):
                kwargs["email_layout_xmlid"] = template.email_layout_xmlid
                thread = thread.with_context(bf_cx_rating_post=(
                    self._name, tuple(self.ids), template.email_layout_xmlid))
        return super(MailThread, thread).message_post_with_source(
            source_ref,
            render_values=render_values,
            message_type=message_type,
            subtype_xmlid=subtype_xmlid,
            subtype_id=subtype_id,
            **kwargs,
        )

    def _bf_cx_est_demande_d_evaluation(self, message, msg_vals=False):
        """True for the rating request marked by message_post_with_source:
        same model, one of its records, the template's layout."""
        marque = self.env.context.get("bf_cx_rating_post")
        if not marque:
            return False
        modele, ids, layout = marque
        valeurs = msg_vals or {}
        return (
            (valeurs.get("model") or message.model) == modele
            and (valeurs.get("res_id") or message.res_id) in ids
            and (valeurs.get("email_layout_xmlid") or message.email_layout_xmlid) == layout
        )

    def _notify_by_email_render_layout(self, message, recipients_group,
                                       msg_vals=False, render_values=None):
        """A rating request sent under its template's layout (the bf_cx
        bridges) reaches the layout without two things meant for staff:

        * the note's subtype. A rating request is a NOTE (`mail.mt_note`, so
          the record's followers are not mailed), sent to the client. The
          common layout reads the subtype and writes "Internal
          communication:" at the head of the hidden preview, the line an
          inbox shows under the subject; the light layout did not;
        * the record header. The request already carries its own buttons
          (the three smileys); the access button ("View Resource Booking",
          in English) and the record's name with its UTC hours under it
          brought the client nothing.

        Here and not in `_notify_by_email_prepare_rendering_context`: the
        recipients group (`has_button_access`) is merged over the rendering
        values in this method, and would win."""
        if self._bf_cx_est_demande_d_evaluation(message, msg_vals):
            render_values = dict(render_values or {},
                                 subtype=self.env["mail.message.subtype"])
            recipients_group = dict(recipients_group, has_button_access=False)
        return super()._notify_by_email_render_layout(
            message, recipients_group, msg_vals=msg_vals, render_values=render_values)
