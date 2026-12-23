"""Une série reçue le reste sur chacune de ses occurrences."""

from odoo import models


class CalendarRecurrence(models.Model):
    _inherit = "calendar.recurrence"

    def _apply_recurrence(self, *args, **kwargs):
        """Recopier `x_imip_organizer` de la série sur ses occurrences.

        🔴 Le champ est `copy=False`, et le cœur
        crée les occurrences par `copy_data()` (création, réécriture, scission
        « celle-ci et les suivantes »). Une série acceptée dans un client
        d'agenda (`bf_dav_server`) ou importée avec un ORGANIZER externe
        (`calendar_nextcloud_sync`) ne portait le marqueur que sur sa première
        occurrence : les suivantes passaient pour les nôtres, et la relance de
        consentement aurait écrit aux invités du client.

        Le champ reste `copy=False` : DUPLIQUER à la main la rencontre d'un
        client pour en faire la nôtre ne doit pas en faire une invitation reçue.
        Seules les occurrences d'une même série héritent, et seulement celles
        qui n'ont ni marqueur ni `x_imip_uid` (l'ancre de la voie iMIP n'est
        jamais touchée). Deux adresses dans la même série (aucun chemin connu
        n'en produit) : celle de la base, sinon la plus petite, plutôt que
        rien. Un marqueur quelconque suffit aux gardes ; s'abstenir laissait
        naître des occurrences « à nous ».
        """
        resultat = super()._apply_recurrence(*args, **kwargs)
        Event = self.env["calendar.event"].sudo().with_context(
            active_test=False, no_mail_to_attendees=True, mail_create_nolog=True,
            tracking_disable=True, dont_notify=True)
        for recurrence in self.sudo().with_context(active_test=False).exists():
            evenements = Event.search([("recurrence_id", "=", recurrence.id)])
            marques = sorted(set(evenements.mapped("x_imip_organizer")) - {False, ""})
            if not marques:
                continue
            base = recurrence.base_event_id
            marque = (base.x_imip_organizer if base and base.x_imip_organizer else marques[0])
            sans = evenements.filtered(lambda e: not e.x_imip_organizer and not e.x_imip_uid)
            if sans:
                sans.write({"x_imip_organizer": marque})
        return resultat
