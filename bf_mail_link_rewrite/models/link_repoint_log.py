from odoo import fields, models


class BfMailLinkRepointLog(models.Model):
    """Journal of the changes of destination: one line per link changed.

    Created by the wizard only (under sudo). The access rights give read access and
    nothing else, to everyone, administrators included: a journal that its readers
    can edit proves nothing, and the administrators are those who may change every
    link. Readable by the sender recorded on the link and by the administrators.
    """
    _name = "bf.mail.link.repoint.log"
    _description = "Change of destination of a link sent by email"
    _order = "date desc, id desc"
    _rec_name = "short_url"

    date = fields.Datetime(readonly=True, required=True, index=True)
    user_id = fields.Many2one("res.users", string="Changed by", readonly=True, required=True,
                              ondelete="restrict")
    mode = fields.Selection([
        ("one", "This link of this email"),
        ("all", "This address in every sent email"),
    ], readonly=True)
    old_url = fields.Char(string="Former destination", readonly=True, required=True)
    new_url = fields.Char(string="New destination", readonly=True, required=True)
    tracker_id = fields.Many2one("link.tracker", string="Tracked link", readonly=True,
                                 ondelete="set null", index="btree_not_null")
    short_url = fields.Char(string="Short link", readonly=True)
    message_id = fields.Many2one("mail.message", string="Sent message", readonly=True,
                                 ondelete="set null")
    record_name = fields.Char(string="Document", readonly=True)
    sender_user_id = fields.Many2one("res.users", string="Sender", readonly=True,
                                     ondelete="restrict", index="btree_not_null")
