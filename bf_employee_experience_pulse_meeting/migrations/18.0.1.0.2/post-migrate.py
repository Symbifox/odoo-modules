"""18.0.1.0.2 : la phrase d'accueil française du courriel d'avis.

« Vous étiez à <rencontre> » donnait « Vous étiez à Point d'équipe du lundi ».
Le gabarit est en `noupdate` : une montée ne le relit pas, et recharger le
catalogue sans écraser ne change pas une traduction déjà posée. On remplace
donc la SEULE phrase d'origine, dans chaque langue française du gabarit : un
texte qu'un responsable a retouché ne correspond plus au motif et reste tel
quel.
"""
import json
import re

MOTIF = re.compile(
    r"Vous étiez à (<b t-out=\"rencontre\.name or ''\"\s*/>)\.\s+Une rencontre\s+"
    r"était-elle le bon format \?")
NEUF = r"Vous avez participé à la rencontre \1.\n              Était-ce le bon format ?"


def migrate(cr, version):
    cr.execute("""
        SELECT t.id, t.body_html FROM mail_template t
          JOIN ir_model_data d ON d.model = 'mail.template' AND d.res_id = t.id
         WHERE d.module = 'bf_employee_experience_pulse_meeting'
           AND d.name = 'mail_template_pulse_meeting'
    """)
    for tid, corps in cr.fetchall():
        corps = corps or {}
        change = False
        for langue, texte in list(corps.items()):
            if langue.startswith("fr") and texte:
                neuf = MOTIF.sub(NEUF, texte)
                if neuf != texte:
                    corps[langue] = neuf
                    change = True
        if change:
            cr.execute("UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
                       (json.dumps(corps), tid))
