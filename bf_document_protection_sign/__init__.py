from . import models


def post_init_hook(env):
    """Draw the module's own secret at installation (see OWNER_SECRET_KEY)."""
    env["bf.document.protection"]._bf_sign_owner_secret(create=True)
