from odoo import api, fields, models

from .meeting_refine_wizard import MAX_INSTRUCTIONS


class MeetingAgendaRefineWizard(models.TransientModel):
    """Consignes libres avant de relancer le pré-remplissage d'un OdJ.

    Le pendant de `meeting.refine.wizard` des comptes rendus. Lancée d'ici, la
    passe est une RÉVISION : le skill reprend un OdJ déjà rempli au lieu de
    l'abandonner, revoit objectifs, contexte et préparation, et n'ajoute des
    sujets que s'il en manque. Les consignes s'ajoutent à la passe, elles ne la
    réduisent jamais.
    """

    _name = 'meeting.agenda.refine.wizard'
    _description = "Pré-remplir un ordre du jour avec Gen"

    agenda_id = fields.Many2one(
        'meeting.agenda',
        string='Ordre du jour',
        required=True,
        ondelete='cascade',
        readonly=True,
    )
    instructions = fields.Text(
        string='Points à regarder',
        help="Facultatif. Ce que Gen doit revoir, ajouter ou corriger : un "
             "sujet à prévoir, un angle à changer, un document à citer. La "
             "passe complète est faite de toute façon : ce texte s'y ajoute.",
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if 'agenda_id' in fields_list and not res.get('agenda_id') \
                and self.env.context.get('active_model') == 'meeting.agenda':
            res['agenda_id'] = self.env.context.get('active_id')
        return res

    def action_launch(self):
        self.ensure_one()
        instructions = (self.instructions or '').strip()[:MAX_INSTRUCTIONS]
        action = self.agenda_id.action_refine_agenda(instructions=instructions)
        # Même chaînage que l'assistant du compte rendu : sans `next`, la
        # notification part et le dialogue reste ouvert.
        if isinstance(action, dict) and action.get('tag') == 'display_notification':
            action.setdefault('params', {})['next'] = {
                'type': 'ir.actions.act_window_close',
            }
        return action
