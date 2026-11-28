"""Poser le bouton « Confirmer ma présence » dans les deux rappels.

Les gabarits sont `noupdate` : une montée ne réécrit NI la source NI les autres
langues stockées. Sans ce script, le bouton n'existerait que sur une
installation neuve, et pas un seul locataire déjà en service ne le verrait —
c'est-à-dire tous ceux qui l'ont demandé.

On insère donc l'appel juste après `bf_extra_cta_html()`, qui est déjà présent
dans les deux corps et sert de repère. Même discipline que 18.0.2.64.0 :

* chaque langue stockée est découpée séparément, en écrivant le JSONB complet.
  Passer par l'ORM sur un champ traduisible écraserait la source;
* **tout ou rien par gabarit** : si une langue ne porte pas le repère exactement
  une fois, le gabarit entier reste tel quel et on le journalise. Un corps refait
  à la main garde sa rédaction, on ne devine pas où mettre un bouton;
* **rejouable** : une langue qui porte déjà l'appel est sautée sans être comptée
  comme un refus, donc un rejeu n'ajoute pas un second bouton.
"""
import json
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

MODULE = "bf_appointment"
VERSION = "18.0.2.69.0"
# Les deux rappels adressés au demandeur. Les rappels de 2 h et 1 h en sont
# écartés volontairement : confirmer sa présence une heure avant n'épargne plus
# le déplacement, qui est la seule raison d'être du bouton.
GABARITS = ("mail_template_reminder_2d", "mail_template_reminder_1d")
ANCRE = '<t t-out="object.bf_extra_cta_html()"/>'
APPEL = '<t t-out="object.bf_attendance_cta_html()"/>'


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.flush_all()
    # ⚠️ Un `default=` ne remplit QUE les enregistrements neufs : sans ceci, les
    # réservations d'avant la montée portent NULL. Les trois filtres de
    # recherche, écrits `= 'pending'`, ne les verraient pas, et une relecture
    # conclurait « aucune réservation sans réponse » sur une base qui n'en a que.
    cr.execute(
        "UPDATE resource_booking SET bf_attendance_state = 'pending' "
        "WHERE bf_attendance_state IS NULL")
    _logger.info("%s %s : %s réservation(s) passée(s) à « sans réponse »",
                 MODULE, VERSION, cr.rowcount)
    for xmlid in GABARITS:
        template = env.ref(f"{MODULE}.{xmlid}", raise_if_not_found=False)
        if not template:
            continue
        cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [template.id])
        valeurs = cr.fetchone()[0] or {}
        nouvelles, refusees = {}, []
        for lang, corps in valeurs.items():
            if not corps or APPEL in corps:
                continue
            if corps.count(ANCRE) != 1:
                refusees.append(lang)
                continue
            nouvelles[lang] = corps.replace(ANCRE, ANCRE + APPEL, 1)
        if refusees:
            _logger.warning(
                "%s %s : %s (%s) sans le repère %s exactement une fois, "
                "gabarit laissé tel quel",
                MODULE, VERSION, xmlid, ", ".join(sorted(refusees)), ANCRE)
            continue
        if not nouvelles:
            _logger.info("%s %s : %s porte déjà le bouton", MODULE, VERSION, xmlid)
            continue
        cr.execute(
            "UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
            [json.dumps(dict(valeurs, **nouvelles)), template.id])
        template.invalidate_recordset(["body_html"])
        _logger.info("%s %s : bouton de présence posé sur %s (%s)",
                     MODULE, VERSION, xmlid, ", ".join(sorted(nouvelles)))
