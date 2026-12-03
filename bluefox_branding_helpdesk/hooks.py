import os

from odoo.addons.bluefox_branding.hooks import apply_bridge_overrides


def post_init_hook(env):
    apply_bridge_overrides(env, os.path.dirname(__file__))
