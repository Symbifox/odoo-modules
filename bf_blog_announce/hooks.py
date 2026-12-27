import logging

_logger = logging.getLogger(__name__)


def post_init_hook(env):
    """Every post already online was announced by whatever ran before this
    module: mark it, so that configuring the module never sends the archive."""
    count = env["blog.post"]._bf_announce_mark_legacy()
    _logger.info("bf_blog_announce: %s published post(s) marked as already announced", count)


def uninstall_hook(env):
    """Give back the automations that ``_bf_announce_activate`` archived."""
    if "base.automation" not in env:
        return
    ids = env["blog.post"]._bf_announce_param_ids("legacy_automation_ids")
    if not ids:
        return
    automations = env["base.automation"].sudo().with_context(active_test=False).browse(ids).exists()
    automations.write({"active": True})
    env["ir.config_parameter"].sudo().set_param("bf_blog_announce.legacy_automation_ids", False)
    _logger.info("bf_blog_announce: automation(s) %s restored", automations.ids)
