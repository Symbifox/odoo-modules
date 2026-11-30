# -*- coding: utf-8 -*-
{
    'name': 'Symbifox Onboarding Foundation',
    # 18.0.2.2.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.2.3.0: la copie de secours de la mise en page n'écrit plus ses
    #   textes en dur en français : « Confidentialité », « Conditions »,
    #   « Se désabonner » et deux « Aucun » (valeur suivie absente). La source
    #   passe à l'anglais, fr_CA.po porte le français, et le lien d'arrêt de
    #   suivi est enveloppé dans <span id="mail_unfollow"> pour qu'Odoo puisse
    #   le retirer quand le destinataire n'a rien à ne plus suivre.
    # 18.0.2.3.1: la copie de secours est régénérée depuis bluefox_branding
    #   18.0.3.34.1 : le site n'entre dans un lien que s'il est http(s), les
    #   couleurs dans un style que si elles sont hexadécimales (« # » + 3 ou 6
    #   chiffres), et la forme du cadre suit bluefox_branding quand il est là.
    'version': '18.0.2.3.1',
    'summary': 'Shared helpers for Symbifox per-module onboarding panels.',
    'description': """
Foundation module for Symbifox onboarding wizards.

Each Symbifox custom module that ships an onboarding panel
(`onboarding.onboarding` + `onboarding.onboarding.step` records) declares
this module as a dependency and reuses the helpers provided here.

What this module exposes:
- `bf_open_res_config_settings` — generic step action that opens the
  Settings form. Tier B modules use it without writing any Python.
- `bf_open_action` — generic step action that resolves an action xmlid
  stored on the step description prefix `[action:module.xmlid]`.
- `bf_complete_step` — convenience wrapper around
  `onboarding.onboarding.step.action_validate_step(xmlid)` for modules
  that auto-complete steps from a target model's create hook.

This module does not declare any onboarding records of its own.

It also ships `bf_onboarding_base.bf_mail_layout`, the mail layout every Blue Fox
module points its outgoing emails to. When `bluefox_branding` is installed it
replaces that layout with its own, which is the source of truth; without it, this
module's copy of its last known version applies.
""",
    'category': 'Tools',
    'author': 'Les services de consultation Blue Fox, Inc.',
    'website': 'https://symbifox.com',
    'license': 'LGPL-3',
    'depends': [
        'onboarding',
        # mail : la mise en page des courriels appelle mail.notification_preview.
        'mail',
    ],
    'data': [
        # Mise en page de secours des courriels maison, GÉNÉRÉE depuis
        # bluefox_branding (scripts/symbifox_mail_layout_secours.py) : ne pas éditer.
        'data/mail_layout.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}
