from odoo import fields, models


class SurveySurvey(models.Model):
    _inherit = "survey.survey"

    # 🔴 Une adhésion EXPLICITE, et non « tout sondage noté sauf une
    # certification » : un test de formation interne, un sondage préparé pour
    # une séance en direct ou un sondage restreint après coup publieraient
    # sinon leurs bonnes réponses sur un écran public.
    waiting_room_playable = fields.Boolean(
        string="Jouable en salle d'attente",
        help="Permet de faire jouer ce sondage sur l'écran public d'une salle "
             "d'attente. Ses questions et ses bonnes réponses y seront lisibles par "
             "quiconque voit l'écran.",
    )


class SurveyQuestion(models.Model):
    _inherit = "survey.question"

    waiting_hints = fields.Text(
        string="Indices (salle d'attente)",
        translate=True,
        help="Un indice par ligne. Une question qui porte des indices se joue en "
             "devinette sur l'écran d'une salle d'attente : les indices paraissent un "
             "à un, puis la bonne réponse. Sans effet dans un sondage ordinaire.",
    )
