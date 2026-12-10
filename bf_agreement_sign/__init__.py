from . import models


def uninstall_hook(env):
    """Take back the signature right the bridge gave to agreement users."""
    agreement_user = env.ref("bf_agreement.group_bf_agreement_user", False)
    sign_user = env.ref("bf_sign.group_sign_user", False)
    if agreement_user and sign_user:
        agreement_user.implied_ids = [(3, sign_user.id)]
