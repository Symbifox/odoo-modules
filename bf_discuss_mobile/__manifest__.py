# -*- coding: utf-8 -*-
{
    "name": "Symbifox — Mobile Discussions",
    "summary": "Colleague conversations (Discuss) in Symbifox Mobile, "
               "with push notifications to the phone",
    "version": "18.0.1.3.0",
    "category": "Productivity/Discuss",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "installable": True,
    # `bf_email_management` porte le jeton d'appareil de Mobile et le relais
    # UnifiedPush (`bf.email.unifiedpush`) : sans lui, ni connexion ni poussée.
    # Le message lui-même vit dans Discuss d'Odoo.
    "depends": ["mail", "bf_email_management"],
    "data": ["security/ir.model.access.csv", "data/ir_cron.xml"],
}
