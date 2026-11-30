"""Retirer la coquille des quatre courriels de bf_cx.

L'invitation, le rappel, l'accusé de plainte et l'invitation 360 dessinaient
leur propre coquille (fond, carte de 600 px, en-tête au logo et au titre,
filets, pied au nom de la société, bandeau du bas). Ils ne gardent plus que
leur contenu, et la mise en page commune `bf_onboarding_base.bf_mail_layout`
(que bluefox_branding remplace par la sienne) les habille à l'envoi, par le
champ `email_layout_xmlid` du gabarit : `send_mail()` l'applique en Odoo 18.

En `end-migrate`, et non plus en `post-migrate` comme dans la 18.0.1.14.0 (jamais
publiée, et qui a déjà tout découpé là où elle a tourné) : Odoo joue les `end-` APRÈS
tous les `post-` et par version croissante. La migration 18.0.1.13.2 (bascule
du français à l'anglais dans la source) compare le corps stocké au texte livré
EN `end-` ; un locataire en retard la joue d'abord, sur le corps encore
entier, puis celle-ci le découpe.

Les gabarits sont `noupdate` : la mise à jour ne réécrit ni la source, ni les
traductions, ni la mise en page. On découpe chaque langue stockée avec l'outil
qui a découpé la source (`bf_cx.coquille`) ; voir `convertir_gabarits` pour la
règle (tout ou rien par gabarit, une langue sans coquille reste telle quelle).
Rejouée sur une base déjà découpée (après la 18.0.1.14.0), elle ne trouve
plus de coquille et ne touche à rien. Ce qu'elle exige est vérifié par
pre-migrate, qui refuse la montée.
"""
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.bf_cx.coquille import convertir_gabarits, exiger_mise_en_page

_logger = logging.getLogger(__name__)

MODULE = "bf_cx"
GABARITS = (
    "mail_template_cx_invite",
    "mail_template_cx_reminder",
    "mail_template_complaint_ack",
    "mail_template_cx_360_invite",
)


def migrate(cr, version):
    if not version:
        return
    exiger_mise_en_page(cr, MODULE, "18.0.1.14.1")
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.flush_all()
    bilan = convertir_gabarits(cr, MODULE, GABARITS, _logger)
    _logger.info("%s 18.0.1.14.1 : %s", MODULE, bilan)
    env.invalidate_all()
