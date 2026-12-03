# -*- coding: utf-8 -*-
from . import models


def post_init_hook(env):
    """Les retenues des deux dernières semaines reçoivent leur exposition."""
    env["bf.flux.retenue"]._flux_evaluer_recents(jours=14)
