import base64
import csv
import io

from odoo import fields

from . import models
from . import wizard

JOURNAL_COLUMNS = ("date", "changed_by", "sender", "document", "short_url", "old_url", "new_url",
                   "mode", "tracker_id", "message_id")


def uninstall_hook(env):
    """Keep the links of sent emails working, out of reach of the core's reuse.

    Once the module is gone, its trackers become ordinary link.tracker records:
    the field that ties them to their message and the rules that hide them from
    other users disappear with it. Deleting them would break every link of every
    email already in a mailbox (/r/<code> would answer 404): they are kept, with
    their last destination and their clicks.

    The core treats (url, campaign, medium, source, label) as unique and reuses an
    existing tracker in search_or_create: a mass mailing or a signature would then
    share, and count the clicks of, the tracker of one email, and a manual tracker
    with the same address and label would be refused. Each tracker of the module
    therefore gets a label that is its own: "<label> [mail link <id>]".

    The journal of the changes of destination (bf.mail.link.repoint.log) is a table of
    this module: Odoo drops it. Its content is kept first in a CSV attachment,
    readable by administrators only (no document, no public access).
    """
    env.cr.execute("""
        UPDATE link_tracker
           SET label = TRIM(COALESCE(label, '') || ' [mail link ' || id || ']')
         WHERE bf_mail_rewritten
    """)
    env["link.tracker"].invalidate_model(["label"])
    _keep_journal(env)


def _keep_journal(env):
    env.cr.execute("""
        SELECT l.date, cu.login, su.login, l.record_name, l.short_url, l.old_url, l.new_url,
               l.mode, l.tracker_id, l.message_id
          FROM bf_mail_link_repoint_log l
          LEFT JOIN res_users cu ON cu.id = l.user_id
          LEFT JOIN res_users su ON su.id = l.sender_user_id
         ORDER BY l.date, l.id
    """)
    rows = env.cr.fetchall()
    if not rows:
        return
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(JOURNAL_COLUMNS)
    # A cell that starts like a formula is read as one by spreadsheets: a document
    # name "=HYPERLINK(...)" written by anyone would run when an administrator opens it.
    writer.writerows([
        ["'" + value if isinstance(value, str) and value and value[0] in "=+-@\t\r" else value
         for value in row] for row in rows])
    env["ir.attachment"].sudo().create({
        "name": f"bf_mail_link_rewrite-journal-{fields.Date.today()}.csv",
        "datas": base64.b64encode(buffer.getvalue().encode()),
        "mimetype": "text/csv",
        "public": False,
    })
