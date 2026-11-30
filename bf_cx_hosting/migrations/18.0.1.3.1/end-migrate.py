"""Retirer la coquille du courriel de feedback après maintenance.

Le gabarit `mail_template_hosting_maintenance_rating` dessinait sa propre coquille (fond,
carte de 600 px, en-tête au logo et au titre, filets, pied au nom de la
société, bandeau du bas), et le rail des évaluations l'enveloppait en plus dans
`mail.mail_notification_light`. Il ne garde plus que son contenu ; la mise en
page commune `bf_onboarding_base.bf_mail_layout` (que bluefox_branding
remplace par la sienne) l'habille à l'envoi. `rating_send_request` du cœur
impose la mise en page légère : bf_cx (18.0.1.14.0 et plus) lui fait suivre
celle du gabarit quand il en nomme une.

En `end-migrate`, et non plus en `post-migrate` comme dans la 18.0.1.3.0 (jamais
publiée, et qui a déjà tout découpé là où elle a tourné) : Odoo joue les `end-` APRÈS
tous les `post-`, module par module dans l'ordre des dépendances (bf_cx avant
ce pont) et par version croissante. La migration 18.0.1.2.0 (bascule du
français à l'anglais dans la source) compare le corps stocké au texte livré EN
`end-` ; un locataire en retard la joue d'abord, sur le corps encore entier,
puis celle-ci le découpe.

Le gabarit est `noupdate` : la mise à jour ne réécrit ni la source, ni les
traductions, ni la mise en page. On découpe chaque langue stockée avec l'outil
qui a découpé la source (`bf_cx.coquille`) ; voir `convertir_gabarits` pour
la règle (tout ou rien, une langue sans coquille reste telle quelle). Rejouée
sur une base déjà découpée, elle ne touche à rien. Ce qu'elle exige est
vérifié par pre-migrate, qui refuse la montée.
"""
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.bf_cx.coquille import convertir_gabarits, exiger_mise_en_page

_logger = logging.getLogger(__name__)

MODULE = "bf_cx_hosting"
GABARITS = ("mail_template_hosting_maintenance_rating",)


def migrate(cr, version):
    if not version:
        return
    exiger_mise_en_page(cr, MODULE, "18.0.1.3.1")
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.flush_all()
    bilan = convertir_gabarits(cr, MODULE, GABARITS, _logger)
    _logger.info("%s 18.0.1.3.1 : %s", MODULE, bilan)
    env.invalidate_all()
