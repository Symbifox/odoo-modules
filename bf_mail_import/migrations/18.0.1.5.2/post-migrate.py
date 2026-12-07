"""18.0.1.5.2: delete the .eml the import wizard left behind.

Until 18.0.1.5.2 an uploaded .eml stayed forever as an ir.attachment with
res_model "bf.mail.import.wizard" (res_id 0, or a vacuumed wizard row), and
they piled up with every import. The wizard now deletes its files; this
deletes the
old ones. Only files older than a day: a wizard open during the upgrade keeps
its upload. Through the ORM: the file is marked for the filestore garbage
collector, which frees the disk at its next run.
"""

import logging
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    before = fields.Datetime.now() - timedelta(days=1)
    leftovers = env["ir.attachment"].search(
        env["bf.mail.import.wizard"]._leftover_files_domain(before))
    count = len(leftovers)
    leftovers.unlink()
    _logger.info("bf_mail_import 18.0.1.5.2: %d leftover .eml deleted", count)
