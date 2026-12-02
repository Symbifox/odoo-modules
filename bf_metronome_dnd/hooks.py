# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
from odoo.addons.bf_metronome.hooks import NAMES, set_french_names


def post_init_hook(env):
    set_french_names(env, {"bf_metronome_dnd": NAMES["bf_metronome_dnd"]})
