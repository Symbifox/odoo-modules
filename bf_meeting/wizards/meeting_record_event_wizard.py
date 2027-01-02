"""Créer après coup la rencontre d'un compte rendu qui n'en a pas.

Cas d'origine : un appel avait un ordre du jour (daté provisoirement de la
veille) et un compte rendu, mais aucun temps réservé au calendrier. Le
rattachement automatique écarte les appels :
il n'y a pas de rencontre à trouver, il faut la créer.

Les règles :

- sur tout compte rendu sans rencontre ; début et durée repris du compte rendu,
  modifiables ; une rencontre DÉJÀ TENUE : un début à venir est refusé ;
- l'OdJ est facultatif : ceux du même projet, non annulés, sans compte rendu
  (ou avec celui-ci) et sans rencontre vivante, à 7 jours près ;
- les PRÉSENTS du compte rendu sont invités, déjà « acceptés », et RIEN ne
  part : ni invitation, ni courriel. Sans présence notée, personne n'est
  invité (ni les participants, ni l'usager qui clique) ;
- l'OdJ lié se recale sur l'heure réelle (`meeting.agenda.write` le fait dès
  qu'on lui donne sa rencontre) ; une note à son fil garde l'ancienne date.

Trois précautions : l'usager qui clique n'est plus
ajouté d'office (il devenait « accepté par lui-même », donc compté dans les
heures fiables de bf_work_hours sans y avoir été) ; seul l'OdJ déjà lié au
compte rendu est choisi d'avance (un OdJ voisin, futur ou déjà envoyé, se
faisait recaler sur l'appel d'hier en un clic) ; une rencontre existante qui
pourrait être la bonne est signalée, avec de quoi s'y rattacher au lieu d'en
créer une seconde.

Ce qui pourrait écrire aux invités, et pourquoi rien ne part :
- le cœur n'invite que pour une rencontre à venir, et `no_mail_to_attendees`
  coupe `_send_mail_to_attendees` (bf_calendar_invite, bf_meeting_landing,
  bf_email_management et bf_calendar_privacy passent tous par lui) ;
- les notes (CR, OdJ) sont internes : aucun partenaire sans compte interne
  n'est notifié d'un sous-type interne, même abonné ;
- `calendar_nextcloud_sync` écrit chez Nextcloud avec `x-nc-scheduling: false`.
⚠️ À savoir avant d'installer : un agenda Google reçoit les invités
(`sendUpdates="none"` : pas de courriel, mais la rencontre apparaît dans
l'agenda de l'invité). La poussée sans invités n'existe que pour les
réservations (`_bf_odoo_owns_attendees` de calendar_nextcloud_sync).
L'essai `test_creer_rencontre` compte les envois au lieu de le supposer.
"""
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.meeting_record_link import _FILLER_TIMES

# Les OdJ proposés : à ce nombre de jours près de la date du compte rendu. Une
# date d'OdJ « provisoire » (un rappel fixé sans délai) tombe rarement le bon
# jour ; une semaine couvre un rappel en retard sans ramener le mois entier.
_AGENDA_DAYS = 7
# Contexte de création : rien ne part, rien ne se rattache tout seul.
_SILENCE = {
    'no_mail_to_attendees': True,
    'bf_meeting_no_auto_link': True,
    'mail_create_nosubscribe': True,
}


class MeetingRecordEventWizard(models.TransientModel):
    _name = 'meeting.record.event.wizard'
    _description = "Créer la rencontre d'un compte rendu au calendrier"

    meeting_id = fields.Many2one(
        'meeting.record', string='Compte rendu',
        required=True, readonly=True, ondelete='cascade')
    name = fields.Char(string='Titre', required=True)
    start = fields.Datetime(string='Début', required=True)
    duration_minutes = fields.Integer(string='Durée (minutes)', required=True)
    agenda_id = fields.Many2one(
        'meeting.agenda', string='Ordre du jour',
        domain="[('id', 'in', agenda_candidate_ids)]",
        help="Facultatif. L'ordre du jour prend la date et la durée de la "
             "rencontre créée, et le compte rendu s'y rattache.")
    agenda_candidate_ids = fields.Many2many(
        'meeting.agenda', compute='_compute_agenda_candidate_ids')
    partner_ids = fields.Many2many(
        'res.partner', string='Invités', compute='_compute_partner_ids',
        help="Les présents du compte rendu. Ils sont ajoutés comme ayant "
             "accepté ; aucune invitation ne part.")
    heure_douteuse = fields.Boolean(compute='_compute_heure_douteuse')
    # Une rencontre du même jour qui pourrait être la bonne : la
    # rattacher vaut mieux qu'en créer une seconde aux mêmes heures.
    existing_candidate_ids = fields.Many2many(
        'calendar.event', compute='_compute_existing_candidate_ids')
    existing_event_id = fields.Many2one(
        'calendar.event', string='Rencontre existante',
        domain="[('id', 'in', existing_candidate_ids)]")

    # ------------------------------------------------------------ valeurs

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        record = self.env['meeting.record'].browse(
            res.get('meeting_id') or self.env.context.get('default_meeting_id')).exists()
        if not record:
            return res
        res['meeting_id'] = record.id
        if 'name' in fields_list:
            res['name'] = record._bf_event_title_from_record()
        if 'start' in fields_list and record.date:
            res['start'] = record.date.replace(second=0, microsecond=0)
        if 'duration_minutes' in fields_list:
            res['duration_minutes'] = record.duration_minutes or 60
        if 'agenda_id' in fields_list:
            # Seul l'OdJ déjà lié à ce compte rendu est choisi d'avance. Un
            # voisin du projet (le brouillon de jeudi prochain, déjà envoyé au
            # client) se ferait recaler sur l'appel d'hier en un clic.
            own = record._bf_event_wizard_agendas().filtered(
                lambda a: a.meeting_record_id == record)
            if own:
                res['agenda_id'] = own[:1].id
        return res

    @api.depends('meeting_id')
    def _compute_agenda_candidate_ids(self):
        for wiz in self:
            wiz.agenda_candidate_ids = wiz.meeting_id._bf_event_wizard_agendas()

    @api.depends('meeting_id')
    def _compute_partner_ids(self):
        for wiz in self:
            wiz.partner_ids = wiz.meeting_id._bf_event_wizard_partners()

    @api.depends('meeting_id', 'start')
    def _compute_heure_douteuse(self):
        for wiz in self:
            date = wiz.meeting_id.date
            wiz.heure_douteuse = bool(
                date and wiz.start and wiz.start == date.replace(second=0, microsecond=0)
                and date.time() in _FILLER_TIMES)

    @api.depends('meeting_id')
    def _compute_existing_candidate_ids(self):
        Event = self.env['calendar.event']
        for wiz in self:
            record = wiz.meeting_id
            if not record:
                wiz.existing_candidate_ids = Event
                continue
            # Les candidats sont lus en sudo par le rattachement : on ne montre que
            # ceux que l'usager peut lire (une rencontre privée d'un autre
            # n'apparaît pas, comme au tableau de bord).
            events = Event.browse([c['event'].id for c in record._bf_event_candidates()])
            wiz.existing_candidate_ids = events._filtered_access('read')

    # ------------------------------------------------------------ créer

    def action_create_event(self):
        self.ensure_one()
        record = self.meeting_id
        record._bf_event_wizard_check()
        if self.duration_minutes <= 0:
            raise UserError(_("La durée doit être d'au moins une minute."))
        if self.start > fields.Datetime.now():
            raise UserError(_(
                "Ce bouton consigne une rencontre déjà tenue : son début ne peut "
                "pas être à venir. Pour une rencontre à venir, créez-la au calendrier."))
        agenda = self.agenda_id
        if agenda:
            # Relu ici : le choix a pu changer depuis l'ouverture (un autre
            # compte rendu l'a pris, une rencontre lui a été donnée), ou venir
            # d'un appel RPC qui n'est pas passé par la liste.
            if agenda not in record._bf_event_wizard_agendas():
                raise UserError(_(
                    "Cet ordre du jour n'est plus libre : il a sa rencontre, "
                    "un autre compte rendu, ou il est annulé."))
            agenda.check_access('write')
        event = self._bf_create_event()
        if agenda:
            old_date = agenda.date
            agenda.with_context(self._bf_silent_context()).write({'calendar_event_id': event.id})
            if agenda.date != old_date:
                agenda.message_post(
                    body=Markup(_(
                        "Recalé sur l'heure réelle de la rencontre, créée après coup "
                        "depuis le compte rendu « %(record)s ». Date d'avant : %(old)s.")) % {
                        'record': record.display_name or '',
                        'old': record._bf_local_stamp(old_date),
                    },
                    message_type='comment',
                    subtype_xmlid='mail.mt_note',
                )
        record.with_context(self._bf_silent_context())._bf_link_event(
            event, auto=False, created=True)
        return {'type': 'ir.actions.act_window_close'}

    def action_link_existing(self):
        """Rattacher le compte rendu à la rencontre existante choisie."""
        self.ensure_one()
        if not self.existing_event_id:
            raise UserError(_("Choisissez la rencontre à laquelle rattacher le compte rendu."))
        if self.existing_event_id not in self.existing_candidate_ids:
            raise UserError(_("Cette rencontre n'est pas une rencontre possible de ce compte rendu."))
        self.meeting_id.action_bf_link_event(self.existing_event_id.id)
        return {'type': 'ir.actions.act_window_close'}

    def _bf_silent_context(self):
        """Un contexte propre : rien ne part, rien ne suit depuis l'écran.

        Le bouton du compte rendu porte `active_model` et `active_id`, que le
        cœur lirait comme le document de la rencontre, et un `default_*` venu
        de l'écran ne doit pas suivre jusqu'à la rencontre ou ses invités.
        """
        ctx = {k: v for k, v in self.env.context.items()
               if not k.startswith('default_') and k not in ('active_model', 'active_id', 'active_ids')}
        ctx.update(_SILENCE)
        return ctx

    def _bf_create_event(self):
        """La rencontre elle-même, sans aucun envoi. Rend l'événement créé.

        Séparé de l'action pour qu'un essai prouve le silence même pour un
        début à venir, que l'action refuse : le cœur invite toute rencontre à
        venir, et c'est `no_mail_to_attendees` qui tient alors.
        """
        self.ensure_one()
        record = self.meeting_id
        organizer = record.organizer_id
        if not organizer or organizer.share or not organizer.active:
            organizer = self.env.user
        # Les présents seulement : ni l'organisateur, ni l'usager qui clique
        # s'ils n'y étaient pas.
        partners = record._bf_event_wizard_partners()
        vals = {
            'name': self.name,
            'start': self.start,
            'stop': self.start + timedelta(minutes=self.duration_minutes),
            'allday': False,
            'user_id': organizer.id,
            'partner_ids': [(6, 0, partners.ids)],
            'description': Markup('<p>%s</p>') % _(
                "Rencontre consignée après coup depuis son compte rendu ; "
                "aucune invitation n'a été envoyée."),
        }
        if record.location and record.meeting_type != 'video':
            vals['location'] = record.location
        if record.videocall_location and record.meeting_type in ('video', 'hybrid'):
            vals['videocall_location'] = record.videocall_location
        ctx = self._bf_silent_context()
        event = self.env['calendar.event'].with_context(ctx).create(vals)
        attendees = event.attendee_ids.filtered(lambda a: a.state != 'accepted')
        if attendees:
            attendees.with_context(ctx).write({'state': 'accepted'})
        return event


class MeetingRecordCreateEvent(models.Model):
    _inherit = 'meeting.record'

    def _bf_event_wizard_check(self):
        """Ce qui interdit de créer la rencontre de cette fiche."""
        self.ensure_one()
        self.check_access('write')
        if self.calendar_event_id:
            raise UserError(_("Ce compte rendu a déjà sa rencontre au calendrier."))
        if self.processing_state or not self.active:
            raise UserError(_("Ce compte rendu n'est pas encore prêt."))
        if self.exchange_source_ref or (
                'federation_is_mirror' in self._fields and self.federation_is_mirror):
            raise UserError(_(
                "Ce compte rendu est la copie d'une rencontre tenue ailleurs : "
                "sa rencontre est au calendrier de l'autre organisation."))
        if not self.date:
            raise UserError(_("Ce compte rendu n'a pas de date."))

    def _bf_event_wizard_agendas(self):
        """Les OdJ qu'on peut lier en créant la rencontre de cette fiche.

        Libres : non annulés, sans rencontre vivante. Si la fiche a DÉJÀ son
        OdJ (même à l'état « fait »), c'est lui et lui seul, quel que
        soit son projet : en proposer un second laisserait le compte rendu
        avec deux OdJ, dont un pas recalé. Sinon, les OdJ sans compte rendu
        du projet de la fiche (de son organisateur à défaut), à
        `_AGENDA_DAYS` jours près. Lus avec les droits de l'usager.
        """
        self.ensure_one()
        Agenda = self.env['meeting.agenda']
        Event = self.env['calendar.event'].with_context(active_test=False)
        free = [
            ('state', '!=', 'cancelled'),
            '|', ('calendar_event_id', '=', False),
            ('calendar_event_id', 'in', Event._search(Agenda._bf_dead_event_domain())),
        ]
        own = Agenda.search(free + [('meeting_record_id', '=', self.id)])
        if own or self.agenda_ids:
            # Un OdJ lié mais pas libre (il a sa rencontre) n'en fait pas
            # proposer un autre : le rattachement passe alors par lui.
            return own
        if not self.date or not (self.project_id or self.organizer_id):
            return Agenda
        domain = free + [('meeting_record_id', '=', False)]
        if self.project_id:
            domain.append(('project_id', '=', self.project_id.id))
        else:
            domain.append(('organizer_id', '=', self.organizer_id.id))
        window = timedelta(days=_AGENDA_DAYS)
        near = Agenda.search(domain + [
            ('date', '>=', self.date - window), ('date', '<=', self.date + window)])
        return near.sorted(lambda a: abs((a.date - self.date).total_seconds()))

    def _bf_event_wizard_partners(self):
        """Les invités de la rencontre créée : les présents notés, et eux seuls.

        Sans présence notée, personne. Les participants
        invités « acceptés » devenaient « présents » au rattachement, et leurs
        heures comptaient comme fiables (bf_work_hours) sans preuve.
        """
        self.ensure_one()
        return self.attendance_ids.filtered(lambda a: a.status == 'present').partner_id

    def _bf_event_title_from_record(self):
        """Le titre de la rencontre : celui du compte rendu, sans sa date de fin."""
        self.ensure_one()
        title = (self.room_name or self.name or '').strip()
        if self.date:
            for day in {self.date.strftime('%Y-%m-%d'),
                        fields.Datetime.context_timestamp(self, self.date).strftime('%Y-%m-%d')}:
                suffix = ' — ' + day
                if title.endswith(suffix):
                    title = title[:-len(suffix)].rstrip()
        return title or _("Rencontre")

    def action_bf_open_create_event(self):
        """Bouton « Créer la rencontre au calendrier » du compte rendu."""
        self.ensure_one()
        self._bf_event_wizard_check()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Créer la rencontre au calendrier"),
            'res_model': 'meeting.record.event.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'default_meeting_id': self.id},
        }
