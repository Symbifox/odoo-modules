from odoo import models


class MeetingLinkMixin(models.AbstractModel):
    """La page du rendez-vous sur l'OdJ et le compte rendu.

    bf_meeting déclare le champ `meeting_page_url` et le laisse vide ; ici, il
    prend l'adresse de la page de la rencontre liée, si la page est allumée et
    que la rencontre a une salle (`_bf_landing_url`).

    Qui lit l'OdJ ou le compte rendu est réputé
    invité, et la règle d'accès des deux fiches est la même (membres du projet).
    La page s'affiche donc dans la fiche et part en clair dans les courriels
    d'OdJ et de compte rendu. Les autres courriels gardent la règle du
    2026-12-06 : la salle dans ce qu'Odoo garde, la page dans ce qui part
    (`mail_mail.py`).
    """

    _inherit = "bf.meeting.link.mixin"

    def _bf_meeting_page_url(self):
        self.ensure_one()
        event = self.calendar_event_id.sudo()
        if not event:
            return super()._bf_meeting_page_url()
        return event._bf_landing_url() or False
