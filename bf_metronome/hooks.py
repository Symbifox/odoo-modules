# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The module's French name, so that "Gestion du temps" finds it in Apps.

``ir.module.module.shortdesc`` is translatable and its source is the manifest's
English name: the French goes in as a TRANSLATION (update_field_translations),
never written in the source, which every other reader would then get.
"""

NAMES = {
    "bf_metronome": "Métronome - Gestion du temps",
    "bf_metronome_dnd": "Métronome - Ne pas déranger",
}


def set_french_names(env, names=None):
    langs = env["res.lang"].search([("active", "=", True), ("code", "=like", "fr\\_%")]).mapped("code")
    if not langs:
        return
    for name, label in (names or NAMES).items():
        module = env["ir.module.module"].search([("name", "=", name)])
        if module:
            module.update_field_translations("shortdesc", {code: label for code in langs})


def post_init_hook(env):
    set_french_names(env, {"bf_metronome": NAMES["bf_metronome"]})
