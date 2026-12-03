from odoo import api, models

from odoo.addons.bf_gamification.models import fq_savepoint


class GamificationProfile(models.Model):
    _inherit = 'bf.gamification.profile'

    @api.model
    def _bf_backfill_more(self, cutoff_str, credit, has_txn):
        """Rattrapage des tickets résolus depuis ``cutoff_str``."""
        created = super()._bf_backfill_more(cutoff_str, credit, has_txn)
        ticket_rule = self.env['bf.gamification.xp.rule'].search([
            ('source', '=', 'helpdesk'), ('trigger', '=', 'complete'),
            ('active', '=', True),
        ], limit=1)
        if not ticket_rule:
            return created
        with fq_savepoint.tolerated("rattrapage des tickets"):
            tickets = self.env['helpdesk.ticket'].search([
                ('write_date', '>=', cutoff_str),
                ('stage_id.fold', '=', True),
            ])
            for ticket in tickets:
                user = ticket.user_id or ticket.create_uid
                if not user:
                    continue
                ref = 'helpdesk.ticket,%s' % ticket.id
                if has_txn(ref):
                    continue
                credit(user, ticket_rule.xp_amount, 'helpdesk',
                       'Ticket résolu : %s (rétroactif)' % ticket.name,
                       ref, ticket.write_date)
                created += 1
        return created
