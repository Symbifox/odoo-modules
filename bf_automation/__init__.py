# -*- coding: utf-8 -*-
from . import models
from . import wizard


def post_init_hook(env):
    """Pose le catalogue livré, une fois le module installé.

    ⚠️ Un `post_init_hook` ne rejoue PAS à la mise à jour : la migration de
    version appelle la même méthode, et le chargement est idempotent.
    """
    env["bf.automation.template"].charger_le_catalogue()
