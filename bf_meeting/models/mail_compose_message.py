from odoo import api, models


class MailComposeMessage(models.TransientModel):
    """Laisser passer la copie d'échange jusque dans le composeur.

    `action_send_report` ouvre le composeur avec le gabarit du compte rendu.
    Poser la pièce jointe en `default_attachment_ids` ne tient pas : le calcul
    d'origine dépend de `template_id` et remplace la valeur par les pièces du
    gabarit et le rapport rendu. On rejoue donc APRÈS lui, sur une clé de
    contexte à nous. Hors de ce contexte précis, rien ne change.
    """

    _inherit = 'mail.compose.message'

    @api.depends('composition_mode', 'model', 'res_domain', 'res_ids', 'template_id')
    def _compute_attachment_ids(self):
        super()._compute_attachment_ids()
        attachment_id = self.env.context.get('bf_meeting_exchange_attachment_id')
        if not attachment_id:
            return
        for composer in self:
            if composer.model == 'meeting.record':
                composer.attachment_ids = [(4, attachment_id)]

    def _action_send_mail(self, auto_commit=False):
        """Le compte rendu envoyé par l'assistant devient « envoyé ».

        Avant : l'assistant envoyait le courriel sans toucher ni l'état ni la
        date, et chaque module qui sollicite s'accrochait ici à sa façon. On le
        reconnaît au modèle et au gabarit du compte rendu ; destinataires =
        contacts du composeur et abonnés avisés.
        """
        res = super()._action_send_mail(auto_commit=auto_commit)
        gabarit = self.env.ref('bf_meeting.meeting_report_mail_template',
                               raise_if_not_found=False)
        if not gabarit:
            return res
        for composer in self:
            if composer.model != 'meeting.record' or composer.template_id != gabarit:
                continue
            records = self.env['meeting.record'].browse(
                composer._evaluate_res_ids()).exists()
            for record in records:
                record._bf_report_sent(
                    'composer', composer.partner_ids | record.message_partner_ids)
        return res
